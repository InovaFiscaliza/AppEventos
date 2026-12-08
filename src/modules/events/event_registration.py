"""Valida, registra e atualiza um evento com sua equipe e seu município."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import MAX_NAME_LENGTH, EventFormData, RegistrationError
from src.utils import efiscaliza_api, municipalities_api

_MAX_INTEGER = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.

# Restrições violadas quando um fiscal deixa de existir antes da gravação.
_REMOVED_FISCAL_ERRORS = {
    "FK_TB_EVENTO_TB_FISCAL_RESPONSAVEL": (
        "O fiscal selecionado não está mais disponível."
    ),
    "FK_TB_EVENTO_FISCAL_TB_FISCAL": (
        "Um dos fiscais da equipe não está mais disponível."
    ),
}
# Índice único que garante um evento por ação de inspeção.
_UNIQUE_ACTION_INDEX = "IX_TB_EVENTO_03"


class EventRegistration:
    """Aplica as regras de cadastro e edição de eventos e grava o resultado.

    Os campos locais são validados antes das consultas externas. A gravação do
    evento e da equipe ocorre em uma única transação do EventHandler.

    Args:
        None.

    Returns:
        EventRegistration: Fluxo de cadastro, sem estado próprio.
    """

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
        return (
            f'Esta ação já está cadastrada no evento "{event["NO_EVENTO"]}"'
            f" (nº {event['ID_EVENTO']}).",
            event["ID_EVENTO"],
        )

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
        return int(code) if is_digits_only and 1 <= int(code) <= _MAX_INTEGER else None

    def is_action_kept(self, data: EventFormData, current: DbRow) -> bool:
        """Indica se o formulário conserva a ação já gravada, sem nova verificação.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            current (DbRow): Evento gravado.

        Returns:
            bool: True quando o código é o mesmo.
        """
        return self.parse_action_code(data.action_code) == current["CO_ACAO_INSPECAO"]

    # --- Cadastro, edição e exclusão ---

    def register(self, data: EventFormData, fiscal_id: int) -> int:
        """Valida os dados e grava o evento e a equipe em uma transação.

        Args:
            data (EventFormData): Valores recebidos para o cadastro.
            fiscal_id (int): Fiscal da sessão.

        Returns:
            int: Identificador do evento cadastrado.

        Raises:
            RegistrationError: Se os dados forem inválidos ou uma dependência falhar.
            psycopg.Error: Se a leitura do cadastro de municípios falhar.
            RuntimeError: Se a gravação não retornar o ID do evento.
        """
        columns, team, municipality = self._validate(data, fiscal_id, None)
        with self._translate_db_error(municipality), closing(EventHandler()) as handler:
            return handler.insert_event(columns, team)

    def update(self, current: DbRow, data: EventFormData, fiscal_id: int) -> None:
        """Valida os dados e atualiza o evento e a equipe em uma transação.

        A autorização do fiscal deve ser conferida antes.

        Args:
            current (DbRow): Evento lido por EventHandler.get_event.
            data (EventFormData): Valores recebidos do formulário.
            fiscal_id (int): Fiscal da sessão.

        Returns:
            None.

        Raises:
            RegistrationError: Se os dados forem inválidos, o evento não existir
                mais ou uma dependência falhar.
            psycopg.Error: Se a leitura do cadastro de municípios falhar.
        """
        columns, team, municipality = self._validate(data, fiscal_id, current)
        with self._translate_db_error(municipality), closing(EventHandler()) as handler:
            found = handler.update_event(int(current["ID_EVENTO"]), columns, team)
        if not found:
            raise RegistrationError("O evento não existe mais.", municipality)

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
            RegistrationError: Se o evento não existir ou já estiver excluído.
            psycopg.Error: Se a gravação falhar.
        """
        with closing(EventHandler()) as handler:
            found = handler.deactivate_event(event_id)
        if not found:
            raise RegistrationError("O evento não existe mais.")

    # --- Validação ---

    def _validate(
        self, data: EventFormData, fiscal_id: int, current: DbRow | None
    ) -> tuple[DbRow, set[int], str | None]:
        """Aplica as regras comuns ao cadastro e à edição.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            fiscal_id (int): Fiscal da sessão.
            current (DbRow | None): Evento gravado, ou None em um novo cadastro.

        Returns:
            tuple[DbRow, set[int], str | None]: Colunas de TB_EVENTO, IDs da equipe
                e município para exibição.

        Raises:
            RegistrationError: Se os dados forem inválidos ou uma consulta externa
                falhar.
            psycopg.Error: Se a leitura do cadastro de municípios falhar.
        """
        name = self._validate_name(data.name)
        start, end = self._validate_period(data.start_date, data.end_date)
        responsible, team = self._validate_team(
            data.responsible_fiscal_id, data.fiscal_ids
        )
        labeling_test = self._validate_labeling_test(data.labeling_test)

        # As consultas externas só ocorrem depois que os campos locais são válidos.
        location, municipality = self._locate_event(data, current)
        if current and self.is_action_kept(data, current):
            action_code, action_text = (
                current["CO_ACAO_INSPECAO"],
                current["TX_ACAO_INSPECAO"],
            )
        else:
            action_code, action_text = self._validate_action(
                data.action_code,
                data.action_receipt,
                fiscal_id,
                municipality,
                int(current["ID_EVENTO"]) if current else None,
            )

        columns = {
            "NO_EVENTO": name,
            "DT_INICIO": start,
            "DT_FIM": end,
            **location,
            "ID_FISCAL_RESPONSAVEL": responsible,
            "IC_TESTE_ETIQUETAGEM": labeling_test,
            "TX_OBSERVACAO": data.notes or None,
            "CO_ACAO_INSPECAO": action_code,
            "TX_ACAO_INSPECAO": action_text,
        }
        return columns, team, municipality

    @staticmethod
    def _validate_name(name: str) -> str:
        """Valida o nome do evento.

        Args:
            name (str): Nome enviado pelo formulário.

        Returns:
            str: Nome sem espaços nas extremidades.

        Raises:
            RegistrationError: Se o nome estiver vazio ou for longo demais.
        """
        name = name.strip()
        if not name:
            raise RegistrationError("Informe o nome do evento.")
        if len(name) > MAX_NAME_LENGTH:
            raise RegistrationError(
                f"O nome do evento deve ter até {MAX_NAME_LENGTH} caracteres."
            )
        return name

    def _validate_period(self, start: str, end: str) -> tuple[date | None, date | None]:
        """Valida as datas do evento, ambas opcionais.

        Args:
            start (str): Data inicial em formato ISO ou texto vazio.
            end (str): Data final em formato ISO ou texto vazio.

        Returns:
            tuple[date | None, date | None]: Datas de início e fim.

        Raises:
            RegistrationError: Se uma data for inválida ou o fim preceder o início.
        """
        start_date, end_date = self._parse_date(start), self._parse_date(end)
        if start_date and end_date and end_date < start_date:
            raise RegistrationError(
                "A data de fim não pode ser anterior à data de início."
            )
        return start_date, end_date

    @staticmethod
    def _parse_date(value: str) -> date | None:
        """Converte uma data enviada pelo formulário.

        Args:
            value (str): Data em formato ISO ou texto vazio.

        Returns:
            date | None: Data convertida ou None se o campo estiver vazio.

        Raises:
            RegistrationError: Se o valor preenchido não for uma data válida.
        """
        try:
            return date.fromisoformat(value) if value else None
        except ValueError as error:
            raise RegistrationError("Informe datas válidas.") from error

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
            RegistrationError: Se algum identificador for inválido.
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
    def _parse_id(value: str, message: str) -> int:
        """Converte um identificador para o intervalo aceito pelo banco.

        Args:
            value (str): Identificador enviado pelo formulário.
            message (str): Mensagem exibida se o valor for inválido.

        Returns:
            int: Identificador positivo.

        Raises:
            RegistrationError: Se o valor não for inteiro ou estiver fora do intervalo.
        """
        try:
            identifier = int(value)
        except ValueError as error:
            raise RegistrationError(message) from error
        if not 1 <= identifier <= _MAX_INTEGER:
            raise RegistrationError(message)
        return identifier

    @staticmethod
    def _validate_labeling_test(flag: str) -> int:
        """Valida o indicador de teste e etiquetagem.

        Args:
            flag (str): Valor enviado pelo formulário.

        Returns:
            int: 0 ou 1.

        Raises:
            RegistrationError: Se o valor não for "0" nem "1".
        """
        if flag not in ("0", "1"):
            raise RegistrationError("Informe se o evento possui teste de etiquetagem.")
        return int(flag)

    def _locate_event(
        self, data: EventFormData, current: DbRow | None
    ) -> tuple[DbRow, str | None]:
        """Valida as coordenadas e identifica o município correspondente.

        Coordenadas iguais às gravadas conservam o município, sem nova consulta.

        Args:
            data (EventFormData): Valores recebidos do formulário.
            current (DbRow | None): Evento gravado, ou None em um novo cadastro.

        Returns:
            tuple[DbRow, str | None]: Colunas de localização de TB_EVENTO e
                município para exibição. Os valores são None sem coordenadas.

        Raises:
            RegistrationError: Se as coordenadas forem inválidas, se o município não
                for único ou se a consulta geográfica falhar.
            psycopg.Error: Se a leitura do cadastro de municípios falhar.
        """
        if not data.latitude and not data.longitude:
            return {
                "VR_LATITUDE": None,
                "VR_LONGITUDE": None,
                "CO_MUNICIPIO_IBGE": None,
            }, None
        if not data.latitude or not data.longitude:
            raise RegistrationError("Informe a latitude e a longitude.")

        point = {
            "VR_LATITUDE": self._parse_coordinate(data.latitude, 90),
            "VR_LONGITUDE": self._parse_coordinate(data.longitude, 180),
        }
        if (
            current
            and current["MUNICIPIO"]
            and all(current[column] == point[column] for column in point)
        ):
            return {**point, "CO_MUNICIPIO_IBGE": current["CO_MUNICIPIO_IBGE"]}, str(
                current["MUNICIPIO"]
            )

        try:
            municipality = self.identify_municipality(*map(float, point.values()))
        except RuntimeError as error:
            message = "Não foi possível consultar o município. Tente novamente."
            raise RegistrationError(message, unavailable=True) from error
        if municipality is None:
            raise RegistrationError(
                "Não foi possível identificar um município único para esse ponto."
            )
        name = f"{municipality['name']} ({municipality['state']})"
        return {**point, "CO_MUNICIPIO_IBGE": municipality["code"]}, name

    @staticmethod
    def _parse_coordinate(value: str, limit: int) -> Decimal:
        """Converte uma coordenada para a precisão gravada em TB_EVENTO.

        Args:
            value (str): Coordenada em graus decimais.
            limit (int): Maior valor absoluto permitido.

        Returns:
            Decimal: Coordenada com seis casas decimais.

        Raises:
            RegistrationError: Se o valor não for numérico ou exceder o limite.
        """
        try:
            coordinate = Decimal(value)
        except InvalidOperation as error:
            raise RegistrationError("Informe coordenadas válidas.") from error
        if not coordinate.is_finite() or abs(coordinate) > limit:
            raise RegistrationError("Informe coordenadas válidas.")
        return coordinate.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

    def _validate_action(
        self,
        code: str,
        receipt: str,
        fiscal_id: int,
        municipality: str | None,
        event_id: int | None,
    ) -> tuple[int, str]:
        """Confirma no eFiscaliza a ação de inspeção, obrigatória e exclusiva do evento.

        Args:
            code (str): Código numérico da ação.
            receipt (str): Comprovante emitido na consulta da ação.
            fiscal_id (int): Fiscal da sessão.
            municipality (str | None): Município a reapresentar em caso de erro.
            event_id (int | None): Evento em edição, ou None em um novo cadastro.

        Returns:
            tuple[int, str]: Código e identificador textual da ação.

        Raises:
            RegistrationError: Se o código faltar, for inválido, não corresponder à
                ação consultada pelo fiscal, já pertencer a outro evento, a ação não
                existir ou a consulta ao eFiscaliza falhar.
            psycopg.Error: Se a busca por outro evento com a mesma ação falhar.
        """
        if not code.strip():
            raise RegistrationError(
                "Informe o código da ação de inspeção.", municipality
            )
        action_code = self.parse_action_code(code)
        if action_code is None:
            raise RegistrationError("Informe um código de ação válido.", municipality)
        if ActionReceipt().read(receipt, action_code, fiscal_id) is None:
            raise RegistrationError(
                "O código não corresponde à ação consultada. "
                "Verifique a ação novamente.",
                municipality,
            )
        # O banco já responde sem depender do eFiscaliza.
        duplicate, _ = self.describe_registered_action(action_code, event_id)
        if duplicate:
            raise RegistrationError(duplicate, municipality)

        try:
            action = efiscaliza_api.fetch_action(action_code)
        except RuntimeError as error:
            message = "Não foi possível validar a ação no eFiscaliza."
            raise RegistrationError(message, municipality, unavailable=True) from error
        if action is None:
            raise RegistrationError(
                "Nenhuma ação de inspeção encontrada para esse código.", municipality
            )
        return action_code, action.identifier

    @staticmethod
    @contextmanager
    def _translate_db_error(municipality: str | None) -> Iterator[None]:
        """Traduz as falhas de gravação em mensagens para o formulário.

        Args:
            municipality (str | None): Município a reapresentar em caso de erro.

        Returns:
            Iterator[None]: Contexto da gravação.

        Raises:
            RegistrationError: Se um fiscal não existir mais, outro evento gravar a
                mesma ação antes ou a gravação falhar.
        """
        try:
            yield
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
            raise RegistrationError(
                message, municipality, unavailable=fixable is None
            ) from error
