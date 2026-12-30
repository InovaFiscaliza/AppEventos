"""Valida, registra e atualiza um evento com sua equipe e seu município."""

import logging
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.models import MAX_INTEGER
from src.modules.common.registration import Registration
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    MAX_NAME_LENGTH,
    Event,
    EventError,
    EventFormData,
)
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_builder import LabelBatchBuilder
from src.modules.tagging.models import BatchOverlapError, LabelBatch, TaggingError
from src.utils import efiscaliza_api, municipalities_api
from src.utils.efiscaliza_api import InspectionAction

logger = logging.getLogger(__name__)


# Restrições violadas quando um fiscal deixa de existir antes da gravação.
_REMOVED_FISCAL_ERRORS = {
    "FK_TB_EVENTO_TB_FISCAL_RESPONSAVEL": (
        "O fiscal selecionado não está mais disponível."
    ),
    "FK_TB_EVENTO_FISCAL_TB_FISCAL": (
        "Um dos fiscais da equipe não está mais disponível."
    ),
    "FK_TB_EVENTO_TB_GRUPO_EVENTO": (
        "O grupo de eventos escolhido não está mais disponível."
    ),
    # Um lote de etiquetas de sede amarra o evento ao grupo do lote.
    "FK_TB_ETIQUETA_LOTE_TB_EVENTO_GRUPO": (
        "O evento já tem lote de etiquetas do grupo atual e não pode trocar de grupo."
    ),
}
# Índice único que garante um evento por ação de inspeção.
_UNIQUE_ACTION_INDEX = "IX_TB_EVENTO_03"


class EventRegistration(Registration):
    """Aplica as regras de cadastro e edição de eventos e grava o resultado.

    Os campos locais são validados antes das consultas externas. Os fiscais novos
    da ação são gravados em TB_FISCAL logo antes do evento; o evento e a equipe
    são gravados em uma única transação do EventHandler.

    Args:
        None.

    Returns:
        EventRegistration: Fluxo de cadastro, sem estado próprio.
    """

    error = EventError

    # --- Consultas ---

    def identify_municipality(
        self, latitude: float, longitude: float
    ) -> dict[str, int | str] | None:
        """Identifica o município cadastrado que contém as coordenadas.

        O Ibama fornece os códigos IBGE dos polígonos que intersectam o ponto, e
        TB_MUNICIPIO confirma qual deles está cadastrado no AppEventos.

        Args:
            latitude (float): Latitude em graus decimais.
            longitude (float): Longitude em graus decimais.

        Returns:
            dict[str, int | str] | None: `code` (IBGE), `name` e `state` (UF) se
                a correspondência for única. None se o ponto estiver fora da
                malha ou for ambíguo.

        Raises:
            ValueError: Se uma coordenada estiver fora do intervalo válido.
            RuntimeError: Se a consulta ao Ibama falhar.
            psycopg.Error: Se a consulta ao cadastro falhar.
        """
        codes = municipalities_api.find_ibge_codes(latitude, longitude)
        # Um ponto fora da malha não tem códigos e dispensa a consulta ao banco.
        if not codes:
            return None
        with closing(EventHandler()) as handler:
            return handler.find_municipality(codes)

    def find_registered_action(
        self, code: int, event_id: int | None = None
    ) -> DbRow | None:
        """Procura outro evento ativo que já use a ação de inspeção.

        Args:
            code (int): Código numérico da ação de inspeção.
            event_id (int | None): Evento em edição, que pode manter a própria ação.

        Returns:
            DbRow | None: `ID_EVENTO` e `NO_EVENTO` do evento que usa a ação, ou
                None se a ação estiver livre ou for a do próprio evento.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with closing(EventHandler()) as handler:
            event = handler.get_event_by_action(code)
        if event is None or event["ID_EVENTO"] == event_id:
            return None
        return event

    def describe_registered_action(
        self, code: int, event_id: int | None = None
    ) -> tuple[str | None, int | None]:
        """Indica se a ação de inspeção já pertence a outro evento.

        Args:
            code (int): Código numérico da ação de inspeção.
            event_id (int | None): Evento em edição, que pode manter a própria ação.

        Returns:
            tuple[str | None, int | None]: Mensagem que identifica o evento que
                usa a ação e o ID desse evento, ou (None, None) se a ação estiver
                livre ou for a do próprio evento.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        event = self.find_registered_action(code, event_id)
        if event is None:
            return None, None
        message = (
            f'Esta ação já está cadastrada no evento "{event["NO_EVENTO"]}"'
            f" (nº {event['ID_EVENTO']})."
        )
        return message, event["ID_EVENTO"]

    @staticmethod
    def parse_action_code(code: str) -> int | None:
        """Converte o código da ação enviado pelo formulário.

        Args:
            code (str): Código numérico.

        Returns:
            int | None: Código ou None quando não for um número aceito pelo banco.
        """
        code = code.strip()
        # int() também aceita sinais, separadores e algarismos de outros alfabetos.
        is_digits_only = code.isascii() and code.isdecimal() and len(code) <= 10
        return int(code) if is_digits_only and 1 <= int(code) <= MAX_INTEGER else None

    def is_action_kept(self, data: EventFormData, current: DbRow) -> bool:
        """Indica se o formulário conserva a ação já gravada, sem nova verificação.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            current (DbRow): Evento gravado.

        Returns:
            bool: True quando o código é o mesmo, ou continua vazio no evento
                sem ação.
        """
        if current["CO_ACAO_INSPECAO"] is None:
            # Um código inválido não é "sem ação": segue para a validação.
            return not data.inspection_action_code.strip()
        return (
            self.parse_action_code(data.inspection_action_code)
            == current["CO_ACAO_INSPECAO"]
        )

    # --- Cadastro, edição e exclusão ---

    def register(
        self, data: EventFormData, fiscal_id: int, images: Mapping[str, bytes]
    ) -> int:
        """Valida os dados e grava o evento e a equipe em uma transação.

        Args:
            data (EventFormData): Valores recebidos para o cadastro.
            fiscal_id (int): Fiscal da sessão.
            images (Mapping[str, bytes]): Arquivos das etiquetas, pelo campo.

        Returns:
            int: Identificador do evento cadastrado.

        Raises:
            EventError: Se os dados forem inválidos ou uma dependência falhar.
            psycopg.Error: Se a leitura do grupo ou dos municípios falhar.
            RuntimeError: Se a gravação não retornar o ID do evento.
        """
        event, team, new_team, municipality, action = self._validate(
            data, fiscal_id, None
        )
        batches = self._validate_label_batches(data, images, event, municipality)
        linked_ids, _ = self._validate_linked_batches(data, event, municipality)
        with self._translate_event_error(municipality):
            event = self._insert_new_fiscais(event, team, new_team)
            with closing(EventHandler()) as handler:
                event_id = handler.insert_event(event, team, batches, linked_ids)
        self._complete_responsible(event.responsible_fiscal_id, action)
        return event_id

    def update(
        self,
        current: DbRow,
        data: EventFormData,
        fiscal_id: int,
        images: Mapping[str, bytes],
        *,
        can_manage_labels: bool,
    ) -> None:
        """Valida os dados e atualiza o evento, a equipe e as etiquetas.

        Tudo é gravado em uma transação. A autorização do fiscal deve ser
        conferida antes.

        Args:
            current (DbRow): Evento lido por EventHandler.get_event.
            data (EventFormData): Valores recebidos do formulário.
            fiscal_id (int): Fiscal da sessão.
            images (Mapping[str, bytes]): Arquivos das etiquetas, pelo campo.
            can_manage_labels (bool): Se o usuário pode mudar as etiquetas. Sem
                isso, as que vierem no formulário são ignoradas.

        Returns:
            None.

        Raises:
            EventError: Se os dados forem inválidos, o evento não existir
                mais ou uma dependência falhar.
            psycopg.Error: Se a leitura do grupo ou dos municípios falhar.
        """
        event, team, new_team, municipality, action = self._validate(
            data, fiscal_id, current
        )
        if event.event_group_id != current["ID_GRUPO_EVENTO"]:
            # A numeração das etiquetas é única no grupo: trocar de grupo poderia
            # repetir números ou deixar etiquetas usadas sem lote válido.
            with closing(EventHandler()) as handler:
                has_labels = handler.has_labels(int(current["ID_EVENTO"]))
            if has_labels:
                raise EventError(
                    "O evento já tem lote ou etiquetas e não pode mudar de grupo.",
                    municipality,
                )
        batches, linked_ids, unlinked_ids = [], [], []
        if can_manage_labels:
            batches = self._validate_label_batches(data, images, event, municipality)
            linked_ids, unlinked_ids = self._validate_linked_batches(
                data, event, municipality
            )
        with self._translate_event_error(municipality):
            event = self._insert_new_fiscais(event, team, new_team)
            with closing(EventHandler()) as handler:
                found = handler.update_event(
                    event, team, batches, linked_ids, unlinked_ids
                )
        if not found:
            raise EventError("O evento não existe mais.", municipality)
        self._complete_responsible(event.responsible_fiscal_id, action)

    def deactivate(self, event_id: int) -> None:
        """Exclui o evento sem apagá-lo: grava IC_ATIVO = 0.

        O evento some das consultas e do seletor de evento de trabalho, deixa de
        aceitar registros e libera a ação de inspeção para um novo cadastro. A
        autorização (modo Administrador ou Desenvolvedor) deve ser conferida antes.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            None.

        Raises:
            EventError: Se o evento não existir ou já estiver excluído.
            psycopg.Error: Se a gravação falhar.
        """
        with closing(EventHandler()) as handler:
            found = handler.deactivate_event(event_id)
        if not found:
            raise EventError("O evento não existe mais.")

    def reactivate(self, event: DbRow) -> None:
        """Reativa um evento desativado, se a ação de inspeção estiver livre.

        Enquanto o evento esteve desativado, outro evento pode ter sido
        cadastrado com a mesma ação; nesse caso a reativação é recusada. A
        autorização (modo Administrador ou Desenvolvedor) deve ser conferida antes.

        Args:
            event (DbRow): Evento lido por `EventHandler.get_event`.

        Returns:
            None.

        Raises:
            EventError: Se outro evento ativo usar a mesma ação ou se o
                evento não existir mais ou já tiver sido reativado.
            psycopg.Error: Se a consulta ou a gravação falhar.
        """
        # Vários eventos podem estar sem ação ao mesmo tempo.
        if event["CO_ACAO_INSPECAO"] is not None:
            message, _ = self.describe_registered_action(
                event["CO_ACAO_INSPECAO"], event["ID_EVENTO"]
            )
            if message:
                raise EventError(f"{message} Desative-o antes de reativar este.")
        with self._translate_event_error(None), closing(EventHandler()) as handler:
            found = handler.reactivate_event(event["ID_EVENTO"])
        if not found:
            raise EventError("O evento não existe mais ou já foi reativado.")

    # --- Validação ---

    def _validate(
        self, data: EventFormData, fiscal_id: int, current: DbRow | None
    ) -> tuple[
        Event,
        set[int],
        tuple[str | None, list[str]],
        str | None,
        InspectionAction | None,
    ]:
        """Aplica as regras comuns ao cadastro e à edição e monta o evento.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            fiscal_id (int): Fiscal da sessão.
            current (DbRow | None): Evento gravado, ou None em um novo cadastro.

        Returns:
            tuple[Event, set[int], tuple[str | None, list[str]], str | None,
                InspectionAction | None]: Evento (com `id` na edição), IDs da
                equipe cadastrada, nomes do responsável e dos demais fiscais
                novos, município para exibição e ação consultada agora no
                eFiscaliza (None sem ação ou quando a edição conserva a gravada).

        Raises:
            EventError: Se os dados forem inválidos ou uma consulta externa
                falhar.
            psycopg.Error: Se a leitura do grupo ou dos municípios falhar.
        """
        name = self._validate_name(data.name)
        start, end = self._validate_period(data.start_date, data.end_date)
        responsible, team = self._validate_team(
            data.responsible_fiscal_id, data.fiscal_ids
        )
        new_team = self._validate_new_team(
            data.new_responsible_name, data.new_fiscal_names, responsible
        )
        if responsible is None and new_team[0] is None:
            raise EventError("Selecione o fiscal responsável.")
        labeling_test = self._validate_labeling_test(data.has_labeling_test)
        group_id = self._validate_group(data.in_group, data.event_group_id)
        if labeling_test == 1 and group_id is not None:
            self._check_group_test(group_id)

        # As consultas externas só ocorrem depois que os campos locais são válidos.
        latitude, longitude, municipality_code, state, municipality = (
            self._locate_event(data, current)
        )
        action = None
        if current and self.is_action_kept(data, current):
            inspection_action_code, action_text = (
                current["CO_ACAO_INSPECAO"],
                current["TX_ACAO_INSPECAO"],
            )
        elif current is None and not data.inspection_action_code.strip():
            # O evento pode ser preparado antes de existir a ação no eFiscaliza.
            inspection_action_code, action_text = None, None
        else:
            inspection_action_code, action = self._validate_action(
                data.inspection_action_code,
                data.action_receipt,
                fiscal_id,
                municipality,
                int(current["ID_EVENTO"]) if current else None,
            )
            action_text = action.identifier
        self._check_new_team(new_team, action, municipality)

        event = Event(
            name=name,
            start_date=start,
            end_date=end,
            latitude=latitude,
            longitude=longitude,
            municipality_ibge_code=municipality_code,
            state=state,
            responsible_fiscal_id=responsible,
            has_labeling_test=labeling_test == 1,
            notes=data.notes or None,
            inspection_action_code=inspection_action_code,
            inspection_action=action_text,
            event_group_id=group_id,
            id=int(current["ID_EVENTO"]) if current else None,
        )
        return event, team, new_team, municipality, action

    @staticmethod
    def _validate_name(name: str) -> str:
        """Valida o nome do evento.

        Args:
            name (str): Nome enviado pelo formulário.

        Returns:
            str: Nome sem espaços nas extremidades.

        Raises:
            EventError: Se o nome estiver vazio ou for longo demais.
        """
        name = name.strip()
        if not name:
            raise EventError("Informe o nome do evento.")
        if len(name) > MAX_NAME_LENGTH:
            raise EventError(
                f"O nome do evento deve ter até {MAX_NAME_LENGTH} caracteres."
            )
        return name

    def _validate_period(self, start: str, end: str) -> tuple[date, date]:
        """Valida as datas do evento, ambas obrigatórias.

        Args:
            start (str): Data inicial em formato ISO.
            end (str): Data final em formato ISO.

        Returns:
            tuple[date, date]: Datas de início e fim.

        Raises:
            EventError: Se faltar uma data, se uma for inválida ou se o fim
                preceder o início.
        """
        start_date, end_date = self._parse_date(start), self._parse_date(end)
        if start_date is None or end_date is None:
            raise EventError("Informe as datas de início e de fim.")
        if end_date < start_date:
            raise EventError("A data de fim não pode ser anterior à data de início.")
        return start_date, end_date

    @staticmethod
    def _parse_date(value: str) -> date | None:
        """Converte uma data enviada pelo formulário.

        Args:
            value (str): Data em formato ISO ou texto vazio.

        Returns:
            date | None: Data convertida ou None se o campo estiver vazio.

        Raises:
            EventError: Se o valor preenchido não for uma data válida.
        """
        try:
            return date.fromisoformat(value) if value else None
        except ValueError as error:
            raise EventError("Informe datas válidas.") from error

    def _validate_team(
        self, responsible: str, fiscais: list[str]
    ) -> tuple[int | None, set[int]]:
        """Valida o responsável e os fiscais do evento.

        Args:
            responsible (str): ID do responsável ou texto vazio.
            fiscais (list[str]): IDs dos fiscais selecionados.

        Returns:
            tuple[int | None, set[int]]: Responsável, se houver, e equipe completa,
                que o inclui.

        Raises:
            EventError: Se algum identificador for inválido.
        """
        responsible_id = None
        if responsible:
            responsible_id = self._parse_id(
                responsible, "Selecione um fiscal responsável válido."
            )
        team = {
            self._parse_id(fiscal, "Selecione fiscais válidos para a equipe.")
            for fiscal in fiscais
        }
        if responsible_id is not None:
            team.add(responsible_id)
        return responsible_id, team

    @staticmethod
    def _validate_new_team(
        responsible: str, fiscais: list[str], responsible_id: int | None
    ) -> tuple[str | None, list[str]]:
        """Limpa os nomes dos fiscais novos e confere o responsável.

        Args:
            responsible (str): Nome do responsável novo ou texto vazio.
            fiscais (list[str]): Nomes dos demais fiscais novos.
            responsible_id (int | None): Responsável já cadastrado, se houver.

        Returns:
            tuple[str | None, list[str]]: Responsável novo e demais nomes, sem
                espaços extras, vazios ou repetições, nem o responsável.

        Raises:
            EventError: Se houver um responsável cadastrado e um novo.
        """
        responsible_name = " ".join(responsible.split()) or None
        if responsible_name and responsible_id is not None:
            raise EventError("Selecione um só fiscal responsável.")
        names: dict[str, str] = {}
        for fiscal in fiscais:
            name = " ".join(fiscal.split())
            if name:
                names.setdefault(name.casefold(), name)
        if responsible_name:
            names.pop(responsible_name.casefold(), None)
        return responsible_name, list(names.values())

    @staticmethod
    def _parse_id(value: str, message: str) -> int:
        """Converte um identificador para o intervalo aceito pelo banco.

        Args:
            value (str): Identificador enviado pelo formulário.
            message (str): Mensagem exibida se o valor for inválido.

        Returns:
            int: Identificador positivo.

        Raises:
            EventError: Se o valor não for inteiro ou estiver fora do intervalo.
        """
        try:
            identifier = int(value)
        except ValueError as error:
            raise EventError(message) from error
        if not 1 <= identifier <= MAX_INTEGER:
            raise EventError(message)
        return identifier

    @staticmethod
    def _validate_labeling_test(flag: str) -> int:
        """Valida o indicador de teste e etiquetagem.

        Args:
            flag (str): Valor enviado pelo formulário.

        Returns:
            int: 0 ou 1.

        Raises:
            EventError: Se o valor não for "0" nem "1".
        """
        if flag not in ("0", "1"):
            raise EventError("Informe se o evento possui teste de etiquetagem.")
        return int(flag)

    @staticmethod
    def _validate_label_batches(
        data: EventFormData,
        images: Mapping[str, bytes],
        event: Event,
        municipality: str | None,
    ) -> list[LabelBatch]:
        """Monta os lotes das faixas digitadas no formulário do evento.

        A numeração é opcional: o evento de um grupo pode usar só as etiquetas
        gerais, e a faixa pode ser definida depois, na edição do evento. Num
        grupo, as etiquetas proibidas são do grupo inteiro.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            images (Mapping[str, bytes]): Arquivos das etiquetas, pelo campo.
            event (Event): Evento já validado.
            municipality (str | None): Município a reapresentar em caso de erro.

        Returns:
            list[LabelBatch]: Um lote por faixa, ainda sem o evento.
                Vazia se o evento não tiver teste de etiquetagem.

        Raises:
            EventError: Se uma faixa ou a aparência for inválida.
        """
        if not event.has_labeling_test:
            return []
        group_id = event.event_group_id
        scopes = ("event", "forbidden") if group_id is None else ("event",)
        try:
            return LabelBatchBuilder.build_with_art(data, images, group_id, scopes)
        except TaggingError as error:
            raise EventError(str(error), municipality) from error

    @staticmethod
    def _validate_linked_batches(
        data: EventFormData, event: Event, municipality: str | None
    ) -> tuple[list[int], list[int]]:
        """Compara os lotes marcados com os que já eram do evento.

        A gravação confere se os novos são do grupo e ainda aguardam um evento, e
        se os desmarcados ainda são deste.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            event (Event): Evento já validado.
            municipality (str | None): Município a reapresentar em caso de erro.

        Returns:
            tuple[list[int], list[int]]: ID_LOTE_ETIQUETA dos lotes a ligar e dos
                a desligar, sem repetição. Vazias fora de um grupo ou sem teste de
                etiquetagem.

        Raises:
            EventError: Se um identificador for inválido.
        """
        if not event.has_labeling_test or event.event_group_id is None:
            return [], []
        try:
            chosen = dict.fromkeys(int(text) for text in data.linked_batch_ids)
            own = dict.fromkeys(int(text) for text in data.own_batch_ids)
        except ValueError as error:
            raise EventError(
                "Escolha etiquetas válidas do grupo.", municipality
            ) from error
        linked_ids = [batch_id for batch_id in chosen if batch_id not in own]
        unlinked_ids = [batch_id for batch_id in own if batch_id not in chosen]
        return linked_ids, unlinked_ids

    @staticmethod
    def _check_group_test(group_id: int) -> None:
        """Recusa o teste de etiquetagem no evento de um grupo que não o tem.

        Args:
            group_id (int): Grupo do evento.

        Returns:
            None.

        Raises:
            EventError: Se o grupo não existir mais ou não tiver o teste.
            psycopg.Error: Se a consulta falhar.
        """
        with closing(EventHandler()) as handler:
            group = handler.get_event_group(group_id)
        if group is None:
            raise EventError("O grupo de eventos escolhido não está mais disponível.")
        if not group.has_labeling_test:
            raise EventError(
                f'O grupo "{group.name}" não tem teste de etiquetagem, por isso os '
                "eventos dele também não têm."
            )

    def _validate_group(self, in_group: str, group_id: str) -> int | None:
        """Valida se o evento faz parte de um grupo de eventos, e de qual.

        Um grupo removido nesse meio tempo é recusado pela chave estrangeira
        na gravação.

        Args:
            in_group (str): "1" se o evento faz parte de um grupo, "0" se não.
            group_id (str): ID_GRUPO_EVENTO escolhido; ignorado com "0".

        Returns:
            int | None: ID_GRUPO_EVENTO, ou None para evento isolado.

        Raises:
            EventError: Se a resposta for inválida ou faltar o grupo.
        """
        if in_group not in ("0", "1"):
            raise EventError("Informe se o evento faz parte de um grupo.")
        if in_group == "0":
            return None
        if not group_id.strip():
            raise EventError("Selecione o grupo de eventos.")
        return self._parse_id(group_id, "Selecione um grupo de eventos válido.")

    def _locate_event(
        self, data: EventFormData, current: DbRow | None
    ) -> tuple[Decimal, Decimal, int, str, str]:
        """Valida as coordenadas e identifica o município correspondente.

        Coordenadas iguais às gravadas conservam o município e a UF, sem nova
        consulta.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            current (DbRow | None): Evento gravado, ou None em um novo cadastro.

        Returns:
            tuple[Decimal, Decimal, int, str, str]: Latitude, longitude,
                CO_MUNICIPIO_IBGE, SG_UF e município para exibição.

        Raises:
            EventError: Se faltar uma coordenada, se elas forem inválidas, se
                o município não for único ou se a consulta geográfica falhar.
            psycopg.Error: Se a leitura do grupo ou dos municípios falhar.
        """
        if not data.latitude or not data.longitude:
            raise EventError("Informe a latitude e a longitude.")

        latitude = self._parse_coordinate(data.latitude, 90)
        longitude = self._parse_coordinate(data.longitude, 180)
        if (
            current
            and current["MUNICIPIO"]
            and current.get("SG_UF")
            and (current["VR_LATITUDE"], current["VR_LONGITUDE"])
            == (latitude, longitude)
        ):
            return (
                latitude,
                longitude,
                current["CO_MUNICIPIO_IBGE"],
                str(current["SG_UF"]),
                str(current["MUNICIPIO"]),
            )

        try:
            municipality = self.identify_municipality(float(latitude), float(longitude))
        except RuntimeError as error:
            message = "Não foi possível consultar o município. Tente novamente."
            raise EventError(message, unavailable=True) from error
        if municipality is None:
            raise EventError(
                "Não foi possível identificar um município único para esse ponto."
            )
        state = str(municipality["state"])
        name = f"{municipality['name']} ({state})"
        return latitude, longitude, int(municipality["code"]), state, name

    def _validate_action(
        self,
        code: str,
        receipt: str,
        fiscal_id: int,
        municipality: str | None,
        event_id: int | None,
    ) -> tuple[int, InspectionAction]:
        """Confirma no eFiscaliza a ação de inspeção, exclusiva do evento.

        Só é chamada com um código a conferir ou quando se tenta tirar a ação de
        um evento que já tem uma, o que não é permitido.

        Args:
            code (str): Código numérico da ação.
            receipt (str): Comprovante emitido na consulta da ação.
            fiscal_id (int): Fiscal da sessão.
            municipality (str | None): Município a reapresentar em caso de erro.
            event_id (int | None): Evento em edição, ou None em um novo cadastro.

        Returns:
            tuple[int, InspectionAction]: Código e ação lida no eFiscaliza.

        Raises:
            EventError: Se o código faltar, for inválido, não corresponder à
                ação consultada pelo fiscal, já pertencer a outro evento, a ação não
                existir ou a consulta ao eFiscaliza falhar.
            psycopg.Error: Se a busca por outro evento com a mesma ação falhar.
        """
        if not code.strip():
            raise EventError(
                "O evento já tem ação de inspeção: ela pode ser trocada, não retirada.",
                municipality,
            )
        inspection_action_code = self.parse_action_code(code)
        if inspection_action_code is None:
            raise EventError("Informe um código de ação válido.", municipality)
        if ActionReceipt().read(receipt, inspection_action_code, fiscal_id) is None:
            raise EventError(
                "O código não corresponde à ação consultada. "
                "Verifique a ação novamente.",
                municipality,
            )
        # O banco já responde sem depender do eFiscaliza.
        duplicate, _ = self.describe_registered_action(inspection_action_code, event_id)
        if duplicate:
            raise EventError(duplicate, municipality)

        try:
            action = efiscaliza_api.fetch_action(inspection_action_code)
        except RuntimeError as error:
            message = "Não foi possível validar a ação no eFiscaliza."
            raise EventError(message, municipality, unavailable=True) from error
        if action is None:
            raise EventError(
                "Nenhuma ação de inspeção encontrada para esse código.", municipality
            )
        return inspection_action_code, action

    @staticmethod
    def _check_new_team(
        new_team: tuple[str | None, list[str]],
        action: InspectionAction | None,
        municipality: str | None,
    ) -> None:
        """Confere se os fiscais novos vêm da ação consultada agora no eFiscaliza.

        Só nomes da ação viram fiscais em TB_FISCAL; o formulário não cria outros.

        Args:
            new_team (tuple[str | None, list[str]]): Responsável e demais fiscais
                novos.
            action (InspectionAction | None): Ação lida no eFiscaliza, ou None
                sem ação ou quando a edição conserva a gravada sem nova consulta.
            municipality (str | None): Município a reapresentar em caso de erro.

        Returns:
            None.

        Raises:
            EventError: Se houver fiscais novos sem ação consultada ou fora
                da equipe da ação.
        """
        responsible, fiscais = new_team
        names = [*([responsible] if responsible else []), *fiscais]
        if not names:
            return
        if action is None:
            raise EventError(
                "Verifique a ação de inspeção para incluir fiscais ainda não "
                "cadastrados.",
                municipality,
            )
        if not TeamSuggestion().is_from_action(action, names):
            raise EventError(
                "Os fiscais ainda não cadastrados devem pertencer à equipe da ação.",
                municipality,
            )

    # --- Gravação ---

    @staticmethod
    def _insert_new_fiscais(
        event: Event, team: set[int], new_team: tuple[str | None, list[str]]
    ) -> Event:
        """Grava os fiscais novos e os inclui no evento e na equipe.

        Cada fiscal é gravado em sua própria transação, antes do evento. Se a
        gravação do evento falhar, eles continuam cadastrados: são pessoas da ação
        e serão reconhecidos na próxima consulta.

        Args:
            event (Event): Evento validado.
            team (set[int]): IDs da equipe; recebe os IDs dos fiscais novos.
            new_team (tuple[str | None, list[str]]): Responsável e demais fiscais
                novos.

        Returns:
            Event: O mesmo evento, com o ID do responsável novo se houver.

        Raises:
            psycopg.Error: Se a gravação de um fiscal falhar.
        """
        responsible, fiscais = new_team
        names = [*([responsible] if responsible else []), *fiscais]
        if not names:
            return event
        with closing(FiscalHandler()) as handler:
            ids = handler.insert_minimal_fiscal(names)
        team.update(ids)
        if responsible:
            return replace(event, responsible_fiscal_id=ids[0])
        return event

    @staticmethod
    def _complete_responsible(
        fiscal_id: int | None, action: InspectionAction | None
    ) -> None:
        """Completa o cadastro mínimo do responsável com os dados do eFiscaliza.

        Só age quando o responsável do evento é o da ação e ainda tem apenas o
        nome em TB_FISCAL. O evento já está gravado: uma falha aqui é registrada
        no log e não desfaz o cadastro.

        Args:
            fiscal_id (int | None): Responsável gravado no evento.
            action (InspectionAction | None): Ação consultada agora, ou None.

        Returns:
            None.
        """
        profile = action.responsible_profile if action else None
        if fiscal_id is None or action is None or profile is None:
            return
        try:
            with closing(FiscalHandler()) as handler:
                fiscal = handler.get_fiscal(fiscal_id)
                if fiscal and TeamSuggestion().is_responsible(
                    action, str(fiscal["NO_FISCAL"])
                ):
                    handler.complete_minimal_fiscal(
                        fiscal_id, profile.email, profile.department
                    )
        except Error:
            logger.exception("Falha ao completar o cadastro do fiscal responsável.")

    @staticmethod
    @contextmanager
    def _translate_event_error(municipality: str | None) -> Iterator[None]:
        """Traduz as falhas de gravação em mensagens para o formulário.

        Args:
            municipality (str | None): Município a reapresentar em caso de erro.

        Returns:
            Iterator[None]: Contexto da gravação.

        Raises:
            EventError: Se um fiscal não existir mais, outro evento gravar a
                mesma ação antes, as etiquetas forem recusadas ou a gravação
                falhar.
        """
        try:
            yield
        except BatchOverlapError as error:
            hint = (
                " Ela já está no grupo, sem evento: marque-a na lista em vez de "
                "digitá-la."
                if error.existing.is_waiting
                else ""
            )
            raise EventError(f"{error}{hint}", municipality) from error
        except TaggingError as error:
            raise EventError(str(error), municipality) from error
        except Error as error:
            fixable = None
            if isinstance(error, ForeignKeyViolation):
                fixable = _REMOVED_FISCAL_ERRORS.get(error.diag.constraint_name)
            elif (
                isinstance(error, UniqueViolation)
                and error.diag.constraint_name == _UNIQUE_ACTION_INDEX
            ):
                # Dois cadastros simultâneos da mesma ação passam pela verificação
                # prévia.
                fixable = "Esta ação já foi cadastrada em outro evento."
            message = fixable or "Não foi possível gravar o evento no banco de dados."
            raise EventError(
                message, municipality, unavailable=fixable is None
            ) from error
