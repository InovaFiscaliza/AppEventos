"""Valida, registra, atualiza e exclui emissões suspeitas."""

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.frequency_registration import FrequencyRegistration
from src.modules.common.models import AttachmentUpload
from src.modules.common.registration import Registration
from src.modules.emissions.emission_attachments import EmissionAttachments
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import (
    MAX_LOCATION_LENGTH,
    MAX_UTE_LENGTH,
    Emission,
    EmissionError,
    EmissionFiscal,
    EmissionFormData,
)

# O campo datetime-local não tem fuso: a hora digitada é a de Brasília.
_LOCAL_TIMEZONE = ZoneInfo("America/Sao_Paulo")
# Folga para relógios um pouco adiantados ao registrar "agora".
_CLOCK_TOLERANCE = timedelta(minutes=5)


class EmissionRegistration(Registration):
    """Aplica as regras da emissão suspeita e grava pelo EmissionHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade é opcional: uma emissão
    clandestina pode não ter dono identificável. Quando informada, segue as
    regras comuns de EntityRegistration.

    Args:
        None.

    Returns:
        EmissionRegistration: Fluxo de cadastro, sem estado próprio.
    """

    error = EmissionError

    def register(
        self,
        data: EmissionFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> tuple[int, int | None]:
        """Valida e grava uma emissão nova com frequências, fiscais e entidade.

        Os anexos são gravados na pasta antes do banco; se o banco falhar, os
        arquivos são apagados.

        Args:
            data (EmissionFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo EmissionHandler.
            uploads (Sequence[AttachmentUpload]): Fotos, vídeos e documentos.

        Returns:
            tuple[int, int | None]: ID_EMISSAO_SUSPEITA gravado e ID_ENTIDADE
                usada; None sem entidade.

        Raises:
            EmissionError: Se os dados forem inválidos ou o banco falhar.
        """
        attachments = EmissionAttachments()
        with self._translate_db_error(), closing(EmissionHandler()) as handler:
            emission = self._validate(data, event_id, team, options, handler, None)
            files = attachments.validate(uploads, kept=0)
            stored = attachments.store_files(files)
            try:
                return handler.insert_emission(
                    replace(emission, attachments=tuple(stored))
                )
            except BaseException:
                attachments.discard(stored)
                raise

    def update(
        self,
        emission_id: int,
        data: EmissionFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> None:
        """Valida e atualiza uma emissão, substituindo as tabelas filhas.

        Os anexos gravados ficam, exceto os marcados para exclusão, cujos
        arquivos só são apagados depois que o banco confirma; os novos se somam.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.
            data (EmissionFormData): Valores recebidos do formulário.
            event_id (int): Evento da emissão.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário.
            uploads (Sequence[AttachmentUpload]): Anexos novos.

        Returns:
            None.

        Raises:
            EmissionError: Se os dados forem inválidos, a emissão não existir
                mais ou o banco falhar.
        """
        attachments = EmissionAttachments()
        with self._translate_db_error(), closing(EmissionHandler()) as handler:
            emission = self._validate(
                data, event_id, team, options, handler, emission_id
            )
            saved = {
                cast(int, row["ID_EMISSAO_SUSPEITA_ANEXO"]): cast(
                    str, row["TX_REFERENCIA_ARQUIVO"]
                )
                for row in handler.list_attachments(emission_id)
            }
            removed = attachments.parse_removed(data.removed_attachment_ids, saved)
            files = attachments.validate(uploads, kept=len(saved) - len(removed))
            stored = attachments.store_files(files)
            try:
                found = handler.update_emission(
                    replace(emission, attachments=tuple(stored)), removed
                )
            except BaseException:
                attachments.discard(stored)
                raise
        if not found:
            attachments.discard(stored)
            raise EmissionError("A emissão não existe mais.")
        attachments.discard(saved[item] for item in removed)

    def delete(self, emission_id: int) -> None:
        """Exclui a emissão, suas tabelas anexas e os arquivos dos anexos.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            None.

        Raises:
            EmissionError: Se a emissão não existir mais, estiver num ticket ou
                o banco falhar.
        """
        with self._translate_db_error(), closing(EmissionHandler()) as handler:
            references = [
                cast(str, row["TX_REFERENCIA_ARQUIVO"])
                for row in handler.list_attachments(emission_id)
            ]
            found = handler.delete_emission(emission_id)
        if not found:
            raise EmissionError("A emissão não existe mais.")
        EmissionAttachments().discard(references)

    # --- Validação ---

    def _validate(
        self,
        data: EmissionFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: EmissionHandler,
        emission_id: int | None,
    ) -> Emission:
        """Confere todos os campos e monta a emissão a gravar, com os filhos.

        A ordem das conferências segue a da tela: identificação, local,
        fiscais, detalhes, entidade e frequências.

        Args:
            data (EmissionFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (EmissionHandler): Handler para conferir entidades e
                responsáveis.
            emission_id (int | None): Emissão em edição, ou None na inclusão.

        Returns:
            Emission: Emissão validada; com `id` na edição.

        Raises:
            EmissionError: Na primeira regra violada.
        """
        emitted_at = self._parse_emitted_at(data.emitted_at)
        municipality_code = self._validate_municipality(
            data.municipality_ibge_code, options["municipalities"], handler
        )
        location = self._required(
            data.location,
            "Informe o local ou a referência da emissão.",
            MAX_LOCATION_LENGTH,
        )
        latitude = self._parse_coordinate(data.latitude, 90)
        longitude = self._parse_coordinate(data.longitude, 180)
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        identification = self._choice(
            data.identification_code,
            self._values(options["identifications"], "CO_IDENTIFICACAO"),
            "Escolha a identificação da emissão.",
        )
        interferer = self._choice(
            data.is_interferer, {"0", "1"}, "Informe se a emissão é interferente."
        )
        ute_code = self._optional(data.ute_code, "O código da UTE", MAX_UTE_LENGTH)
        status = self._choice(
            data.status_code,
            self._values(options["statuses"], "CO_SITUACAO"),
            "Escolha a situação da emissão.",
        )
        entity, responsibles = EntityRegistration(EmissionError).validate_optional(
            data, event_id, options["profiles"], handler
        )
        frequencies = FrequencyRegistration(EmissionError).validate(
            data.frequencies_mhz,
            data.bandwidths_khz,
            data.application_type_ids,
            options["application_types"],
        )
        if not frequencies:
            raise EmissionError("Informe ao menos uma frequência da emissão.")
        return Emission(
            event_id=event_id,
            emitted_at=emitted_at,
            municipality_ibge_code=municipality_code,
            location=location,
            latitude=latitude,
            longitude=longitude,
            identification_code=identification,
            is_interferer=interferer == "1",
            status_code=status,
            entity=entity,
            ute_code=ute_code,
            notes=data.notes.strip() or None,
            created_at=self._parse_opened_at(data.opened_at),
            id=emission_id,
            responsibles=responsibles,
            frequencies=frequencies,
            fiscais=tuple(EmissionFiscal(fiscal) for fiscal in fiscal_ids),
        )

    @staticmethod
    def _validate_municipality(
        value: str, municipalities: list[DbRow], handler: EmissionHandler
    ) -> int:
        """Exige um município da UF do evento ou o identificado pelo ponto.

        A lista do formulário traz a UF do evento; o ponto marcado perto da
        divisa pode acrescentar um município de outra UF, que só precisa estar
        cadastrado.

        Args:
            value (str): CO_MUNICIPIO_IBGE recebido.
            municipalities (list[DbRow]): Municípios da UF do evento.
            handler (EmissionHandler): Handler para ler um município de outra UF.

        Returns:
            int: CO_MUNICIPIO_IBGE.

        Raises:
            EmissionError: Se faltar ou não estiver cadastrado.
        """
        message = "Escolha o município da emissão."
        if not value.isdigit() or len(value) > 7:
            raise EmissionError(message)
        code = int(value)
        listed = {row["CO_MUNICIPIO_IBGE"] for row in municipalities}
        if code not in listed and handler.get_municipality(code) is None:
            raise EmissionError(message)
        return code

    @staticmethod
    def _parse_emitted_at(value: str) -> datetime:
        """Lê quando a emissão foi observada, no horário de Brasília.

        Args:
            value (str): Valor do campo datetime-local, como "2027-06-01T14:30".

        Returns:
            datetime: Data e hora com o fuso de Brasília.

        Raises:
            EmissionError: Se faltar, for inválida ou estiver no futuro.
        """
        if not value.strip():
            raise EmissionError("Informe a data e a hora da emissão.")
        try:
            emitted_at = datetime.fromisoformat(value.strip())
        except ValueError as error:
            raise EmissionError("Informe uma data e hora válidas.") from error
        if emitted_at.tzinfo is None:
            emitted_at = emitted_at.replace(tzinfo=_LOCAL_TIMEZONE)
        if emitted_at > datetime.now(_LOCAL_TIMEZONE) + _CLOCK_TOLERANCE:
            raise EmissionError("A data e a hora da emissão não podem estar no futuro.")
        return emitted_at

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
        """Traduz falhas do banco em mensagens para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            EmissionError: Se o banco rejeitar a gravação.
        """
        try:
            yield
        except UniqueViolation as error:
            raise EmissionError(
                "Um documento acabou de ser gravado em outro cadastro. "
                "Confira os dados e tente novamente."
            ) from error
        except ForeignKeyViolation as error:
            raise EmissionError(
                "Um dos valores escolhidos não existe mais, ou a emissão está "
                "ligada a um ticket. Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise EmissionError(
                "Não foi possível gravar a emissão no banco de dados.",
                unavailable=True,
            ) from error
