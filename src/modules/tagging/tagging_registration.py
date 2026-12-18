"""Valida, registra, atualiza e exclui testes de etiquetagem."""

import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import cast

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.models import MAX_INTEGER, AttachmentUpload, EmittedFrequency
from src.modules.common.registration import Registration
from src.modules.tagging.models import (
    MAX_APPROVAL_NUMBER_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_LOCATION_LENGTH,
    MAX_OTHER_EQUIPMENT_LENGTH,
    OTHER_EQUIPMENT_TYPE,
    TaggingError,
    TaggingFiscal,
    TaggingFormData,
    TaggingLabel,
    TaggingTest,
)
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler

# Abertura do formulário aceita como DH_CRIACAO; fora disso vale o momento da gravação.
_MAX_FORM_AGE = timedelta(hours=12)
_LABEL = re.compile(r"[0-9]+")


class TaggingRegistration(Registration):
    """Aplica as regras do teste e etiquetagem e grava pelo TaggingHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade e os responsáveis seguem as
    regras comuns de EntityRegistration.

    Args:
        None.

    Returns:
        TaggingRegistration: Fluxo de cadastro, sem estado próprio.
    """

    error = TaggingError

    def register(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> tuple[int, int]:
        """Valida e grava um teste novo com entidade, etiquetas, emissões e fiscais.

        Os anexos são gravados na pasta antes do banco; se o banco falhar, os
        arquivos são apagados.

        Args:
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.
            uploads (Sequence[AttachmentUpload]): Documentos e evidências enviados.

        Returns:
            tuple[int, int]: ID_TESTE_ETIQUETAGEM gravado e ID_ENTIDADE usada.

        Raises:
            TaggingError: Se os dados forem inválidos ou o banco falhar.
        """
        attachments = TaggingAttachments()
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            test = self._validate(data, event_id, team, options, handler, None)
            files = attachments.validate(uploads, kept=0)
            stored = attachments.store_files(files)
            try:
                return handler.insert_test(replace(test, attachments=tuple(stored)))
            except BaseException:
                attachments.discard(stored)
                raise

    def update(
        self,
        test_id: int,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> None:
        """Valida e atualiza um teste, substituindo as tabelas filhas.

        Os anexos gravados ficam, exceto os marcados para exclusão, cujos
        arquivos só são apagados depois que o banco confirma; os novos se somam.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento do teste.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.
            uploads (Sequence[AttachmentUpload]): Documentos e evidências novos.

        Returns:
            None.

        Raises:
            TaggingError: Se os dados forem inválidos, o teste não existir mais
                ou o banco falhar.
        """
        attachments = TaggingAttachments()
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            test = self._validate(data, event_id, team, options, handler, test_id)
            saved = {
                cast(int, row["ID_TESTE_ETIQUETAGEM_ANEXO"]): cast(
                    str, row["TX_REFERENCIA_ARQUIVO"]
                )
                for row in handler.list_attachments(test_id)
            }
            removed = attachments.parse_removed(data.removed_attachment_ids, saved)
            files = attachments.validate(uploads, kept=len(saved) - len(removed))
            stored = attachments.store_files(files)
            try:
                found = handler.update_test(
                    replace(test, attachments=tuple(stored)), removed
                )
            except BaseException:
                attachments.discard(stored)
                raise
        if not found:
            attachments.discard(stored)
            raise TaggingError("O teste não existe mais.")
        attachments.discard(saved[item] for item in removed)

    def delete(self, test_id: int) -> None:
        """Exclui o teste, suas tabelas anexas e os arquivos dos anexos.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            None.

        Raises:
            TaggingError: Se o teste não existir mais ou o banco falhar.
        """
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            references = [
                cast(str, row["TX_REFERENCIA_ARQUIVO"])
                for row in handler.list_attachments(test_id)
            ]
            found = handler.delete_test(test_id)
        if not found:
            raise TaggingError("O teste não existe mais.")
        TaggingAttachments().discard(references)

    # --- Validação ---

    def _validate(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> TaggingTest:
        """Confere todos os campos e monta o teste a gravar, com os filhos.

        Args:
            data (TaggingFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (TaggingHandler): Handler para conferir entidades,
                responsáveis e lotes.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            TaggingTest: Teste validado; com `id` na edição.

        Raises:
            TaggingError: Na primeira regra violada.
        """
        location = self._required(
            data.location, "Informe o local do teste.", MAX_LOCATION_LENGTH
        )
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        entity, responsibles = EntityRegistration(TaggingError).validate(
            data, event_id, options["profiles"], handler
        )
        approved = self._choice(
            data.is_equipment_approved,
            {"0", "1"},
            "Informe se o equipamento é homologado.",
        )
        approval_number = None
        if approved == "1":
            approval_number = self._required(
                data.approval_number,
                "Informe o número de homologação do equipamento.",
                MAX_APPROVAL_NUMBER_LENGTH,
            )
        equipment_type = self._choice(
            data.equipment_type_code,
            self._values(options["equipment_types"], "CO_TIPO_EQUIPAMENTO"),
            "Escolha o tipo de equipamento.",
        )
        equipment_type_other = None
        if equipment_type == OTHER_EQUIPMENT_TYPE:
            equipment_type_other = self._required(
                data.equipment_type_other,
                "Informe qual é o tipo de equipamento.",
                MAX_OTHER_EQUIPMENT_LENGTH,
            )
        quantity = self._validate_quantity(data.equipment_quantity)
        license_code = self._choice(
            data.license_code,
            self._values(options["licenses"], "CO_LICENCA"),
            "Escolha a licença.",
        )
        permission = self._choice(
            data.permission_code,
            self._values(options["permissions"], "CO_PERMISSAO"),
            "Escolha a permissão das etiquetas.",
        )
        codes = self._parse_labels(data.label_codes)
        if len(codes) != quantity:
            plural = "etiqueta" if quantity == 1 else "etiquetas"
            raise TaggingError(
                f"Informe {quantity} {plural}, uma por equipamento. "
                f"Foram informadas {len(codes)}."
            )
        labels = self._validate_labels(
            codes, event_id, permission, options, handler, test_id
        )
        return TaggingTest(
            event_id=event_id,
            entity=entity,
            location=location,
            equipment_type_code=equipment_type,
            equipment_quantity=quantity,
            is_equipment_approved=approved == "1",
            license_code=license_code,
            permission_code=permission,
            notes=data.notes.strip() or None,
            approval_number=approval_number,
            equipment_type_other=equipment_type_other,
            created_at=self._parse_opened_at(data.opened_at),
            id=test_id,
            responsibles=responsibles,
            frequencies=self._validate_frequencies(data, options),
            labels=labels,
            fiscais=tuple(TaggingFiscal(fiscal) for fiscal in fiscal_ids),
        )

    @staticmethod
    def _validate_fiscais(values: list[str], team: Collection[int]) -> tuple[int, ...]:
        """Exige ao menos um fiscal, todos da equipe do evento.

        Args:
            values (list[str]): IDs recebidos.
            team (Collection[int]): IDs da equipe do evento.

        Returns:
            tuple[int, ...]: IDs únicos em ordem crescente.

        Raises:
            TaggingError: Se não houver fiscal ou algum não for da equipe.
        """
        try:
            ids = {int(value) for value in values}
        except ValueError as error:
            raise TaggingError("Um dos fiscais informados é inválido.") from error
        if not ids:
            raise TaggingError("Informe ao menos um fiscal envolvido no teste.")
        if not ids <= set(team):
            raise TaggingError(
                "Só fiscais da equipe do evento podem participar do teste."
            )
        return tuple(sorted(ids))

    @staticmethod
    def _validate_quantity(value: str) -> int:
        """Exige uma quantidade inteira positiva.

        Args:
            value (str): Quantidade recebida.

        Returns:
            int: Quantidade.

        Raises:
            TaggingError: Se não for um inteiro entre 1 e o limite do banco.
        """
        try:
            quantity = int(value)
        except ValueError as error:
            raise TaggingError("Informe a quantidade de equipamentos.") from error
        if not 0 < quantity <= MAX_INTEGER:
            raise TaggingError("A quantidade de equipamentos deve ser maior que zero.")
        return quantity

    @staticmethod
    def _parse_labels(values: list[str]) -> tuple[str, ...]:
        """Lê as etiquetas afixadas, sem vazias nem repetidas.

        A etiqueta é gravada como impressa no rolo, com os zeros à esquerda
        (ex.: "00015"), por isso só dígitos são aceitos.

        Args:
            values (list[str]): Números recebidos.

        Returns:
            tuple[str, ...]: Etiquetas na ordem recebida.

        Raises:
            TaggingError: Se alguma etiqueta for longa demais ou não for numérica.
        """
        labels: list[str] = []
        for value in values:
            label = value.strip()
            if len(label) > MAX_LABEL_LENGTH:
                raise TaggingError(
                    f"A etiqueta {label[:MAX_LABEL_LENGTH]}… passa de "
                    f"{MAX_LABEL_LENGTH} caracteres."
                )
            if label and not _LABEL.fullmatch(label):
                raise TaggingError(
                    f"A etiqueta {label} deve ter só números, como impressa no rolo."
                )
            if label and label not in labels:
                labels.append(label)
        return tuple(labels)

    @staticmethod
    def _validate_labels(
        codes: tuple[str, ...],
        event_id: int,
        permission: str,
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> tuple[TaggingLabel, ...]:
        """Liga cada etiqueta ao lote da permissão escolhida em que ela cai.

        Valem os lotes do evento e, se ele estiver em um grupo, os do grupo
        inteiro, mas só os da permissão do teste: é ela que define a faixa de
        números aceita. Nenhuma etiqueta pode estar em outro teste.

        Args:
            codes (tuple[str, ...]): Etiquetas lidas por `_parse_labels`.
            event_id (int): Evento do teste.
            permission (str): CO_PERMISSAO escolhida no formulário.
            options (Mapping[str, list[DbRow]]): Permissões, para as mensagens.
            handler (TaggingHandler): Handler para ler lotes e etiquetas usadas.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            tuple[TaggingLabel, ...]: Etiquetas com o lote de cada uma.

        Raises:
            TaggingError: Se o evento não tiver lotes da permissão, uma
                etiqueta cair fora deles ou já estiver em uso.
        """
        names = {
            str(row["CO_PERMISSAO"]): str(row["DE_PERMISSAO"])
            for row in options["permissions"]
        }
        all_batches = handler.list_label_batches(event_id)
        if not all_batches:
            raise TaggingError(
                "O evento não tem lote de etiquetas cadastrado. "
                "Peça a um administrador para cadastrá-lo."
            )
        batches = [row for row in all_batches if row["CO_PERMISSAO"] == permission]
        if not batches:
            raise TaggingError(
                "O evento não tem lote de etiquetas com a permissão "
                f"{names.get(permission, permission)}."
            )
        labels: list[TaggingLabel] = []
        for code in codes:
            batch = TaggingRegistration._find_batch(batches, int(code))
            if batch is None:
                other = TaggingRegistration._find_batch(all_batches, int(code))
                if other is None:
                    raise TaggingError(
                        f"A etiqueta {code} não pertence a nenhum lote deste evento."
                    )
                found = str(other["CO_PERMISSAO"])
                raise TaggingError(
                    f"A etiqueta {code} é de um lote {names.get(found, found)}, "
                    f"e o teste está como {names.get(permission, permission)}."
                )
            labels.append(TaggingLabel(code, cast(int, batch["ID_LOTE_ETIQUETA"])))

        used = TaggingRegistration.find_used_labels(
            [int(label.code) for label in labels], all_batches, handler, test_id
        )
        if used:
            listed = ", ".join(
                f"{row['CO_ETIQUETA']} (teste {row['ID_TESTE_ETIQUETAGEM']})"
                for row in used[:5]
            )
            raise TaggingError(
                f"A etiqueta {used[0]['CO_ETIQUETA']} já foi usada no teste "
                f"{used[0]['ID_TESTE_ETIQUETAGEM']}."
                if len(used) == 1
                else f"Etiquetas já usadas em outros testes: {listed}"
                + ("…" if len(used) > 5 else ".")
            )
        return tuple(labels)

    @staticmethod
    def find_used_labels(
        numbers: list[int],
        batches: list[DbRow],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> list[DbRow]:
        """Procura, pelo número, etiquetas já gravadas em outros testes.

        A comparação é numérica: "015" e "15" são a mesma etiqueta. Valem
        todos os lotes que servem ao evento, de qualquer permissão: entre eles
        o número não se repete.

        Args:
            numbers (list[int]): Números das etiquetas informadas.
            batches (list[DbRow]): Lotes lidos por list_label_batches.
            handler (TaggingHandler): Handler para ler as etiquetas gravadas.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            list[DbRow]: `ID_LOTE_ETIQUETA`, `CO_ETIQUETA` e
                `ID_TESTE_ETIQUETAGEM` das etiquetas repetidas, em ordem
                numérica.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        wanted = set(numbers)
        batch_ids = {
            cast(int, batch["ID_LOTE_ETIQUETA"])
            for number in wanted
            if (batch := TaggingRegistration._find_batch(batches, number))
        }
        rows = handler.list_used_labels(sorted(batch_ids), test_id)
        used = [
            row
            for row in rows
            if str(row["CO_ETIQUETA"]).isdigit()
            and int(str(row["CO_ETIQUETA"])) in wanted
        ]
        return sorted(used, key=lambda row: int(str(row["CO_ETIQUETA"])))

    @staticmethod
    def _find_batch(batches: list[DbRow], number: int) -> DbRow | None:
        """Procura o lote cuja numeração contém o número.

        Args:
            batches (list[DbRow]): Lotes com NU_INICIAL e NU_FINAL.
            number (int): Número da etiqueta.

        Returns:
            DbRow | None: O lote, ou None se o número não cair em nenhum.
        """
        return next(
            (
                row
                for row in batches
                if cast(int, row["NU_INICIAL"]) <= number <= cast(int, row["NU_FINAL"])
            ),
            None,
        )

    def _validate_frequencies(
        self, data: TaggingFormData, options: Mapping[str, list[DbRow]]
    ) -> tuple[EmittedFrequency, ...]:
        """Confere as emissões de RF, montadas a partir das três listas.

        Args:
            data (TaggingFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Tipos de aplicação.

        Returns:
            tuple[EmittedFrequency, ...]: Emissões sem repetição de frequência e
                largura.

        Raises:
            TaggingError: Se as listas não andarem juntas ou um valor for inválido.
        """
        rows = (data.frequencies_mhz, data.bandwidths_khz, data.application_type_ids)
        if len({len(values) for values in rows}) != 1:
            raise TaggingError(
                "As emissões de RF chegaram incompletas. Adicione-as novamente."
            )
        application_types = self._values(
            options["application_types"], "ID_TIPO_APLICACAO"
        )
        frequencies: list[EmittedFrequency] = []
        for frequency, bandwidth, application_type_id in zip(*rows):
            emission = EmittedFrequency(
                frequency_mhz=self._parse_measure(
                    frequency,
                    "Informe a frequência em MHz, maior que zero.",
                ),
                bandwidth_khz=self._parse_measure(
                    bandwidth,
                    "Informe a largura de banda em kHz, maior que zero.",
                ),
                application_type_id=int(
                    self._choice(
                        application_type_id,
                        application_types,
                        "Escolha o tipo de aplicação de cada emissão.",
                    )
                ),
            )
            if any(
                (item.frequency_mhz, item.bandwidth_khz)
                == (emission.frequency_mhz, emission.bandwidth_khz)
                for item in frequencies
            ):
                raise TaggingError(
                    f"A emissão de {emission.frequency_mhz} MHz foi informada "
                    "duas vezes."
                )
            frequencies.append(emission)
        return tuple(frequencies)

    @staticmethod
    def _parse_measure(value: str, message: str) -> Decimal:
        """Converte uma medida positiva, sem limite de casas decimais.

        Vale para a frequência (MHz) e a largura de banda (kHz), ambas NUMERIC.

        Args:
            value (str): Valor recebido, com ponto ou vírgula decimal.
            message (str): Mensagem para valor inválido.

        Returns:
            Decimal: Valor maior que zero.

        Raises:
            TaggingError: Se o valor for inválido.
        """
        try:
            number = Decimal(value.strip().replace(",", "."))
        except InvalidOperation as error:
            raise TaggingError(message) from error
        if not number.is_finite() or number <= 0:
            raise TaggingError(message)
        return number

    @staticmethod
    def _parse_opened_at(value: str) -> datetime | None:
        """Usa o momento de abertura do formulário como DH_CRIACAO, se plausível.

        Args:
            value (str): Data e hora ISO 8601 com fuso, enviada pela página.

        Returns:
            datetime | None: O momento recebido, ou None (padrão do banco) se
                ausente, sem fuso, no futuro ou antigo demais.
        """
        try:
            opened = datetime.fromisoformat(value)
        except ValueError:
            return None
        if opened.tzinfo is None:
            return None
        now = datetime.now(opened.tzinfo)
        if not now - _MAX_FORM_AGE <= opened <= now + timedelta(minutes=1):
            return None
        return opened

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
        """Traduz falhas do banco em mensagens para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            TaggingError: Se o banco rejeitar a gravação.
        """
        try:
            yield
        except UniqueViolation as error:
            raise TaggingError(
                "Uma etiqueta ou um documento acabou de ser gravado em outro "
                "cadastro. Confira os dados e tente novamente."
            ) from error
        except ForeignKeyViolation as error:
            raise TaggingError(
                "Um dos valores escolhidos não existe mais. "
                "Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise TaggingError(
                "Não foi possível gravar o teste no banco de dados.", unavailable=True
            ) from error
