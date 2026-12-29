"""Valida, registra, atualiza e exclui emissões suspeitas."""

from collections.abc import Collection, Mapping
from contextlib import closing
from datetime import datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.record_registration import RecordRegistration
from src.modules.emissions.emission_attachments import EmissionAttachments
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import (
    Emission,
    EmissionError,
    EmissionFiscal,
    EmissionFormData,
)

# O campo datetime-local não tem fuso: a hora digitada é a de Brasília.
_LOCAL_TIMEZONE = ZoneInfo("America/Sao_Paulo")
# Folga para relógios um pouco adiantados ao registrar "agora".
_CLOCK_TOLERANCE = timedelta(minutes=5)


class EmissionRegistration(RecordRegistration):
    """Aplica as regras da emissão suspeita e grava pelo EmissionHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade é opcional: uma emissão
    clandestina pode não ter dono identificável. Quando informada, segue as
    regras comuns de EntityRegistration.

    Attributes:
        Os mesmos de RecordRegistration.
    """

    error = EmissionError
    handler = EmissionHandler
    attachments = EmissionAttachments
    missing_message = "A emissão não existe mais."
    stale_message = (
        "Um dos valores escolhidos não existe mais, ou a emissão está ligada a um "
        "ticket em tratamento. Recarregue a página e tente novamente."
    )
    failure_message = "Não foi possível gravar a emissão no banco de dados."

    def delete(self, emission_id: int) -> None:
        """Exclui a emissão, suas tabelas anexas e os arquivos dos anexos.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            None.

        Raises:
            EmissionError: Se a emissão não existir mais, estiver num ticket já
                tratado ou o banco falhar.
        """
        with self._translate_db_error(), closing(EmissionHandler()) as handler:
            references = [
                cast(str, row["TX_REFERENCIA_ARQUIVO"])
                for row in handler.list_attachments(emission_id)
            ]
            found = handler.delete_emission(emission_id)
        if not found:
            raise EmissionError(self.missing_message)
        EmissionAttachments().discard(references)

    # --- Validação ---

    def _validate(
        self,
        data: EmissionFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: EmissionHandler,
        record_id: int | None,
    ) -> Emission:
        """Confere os campos na ordem da tela e monta o registro.

        Args:
            data (EmissionFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (EmissionHandler): Handler com a conexão em uso.
            record_id (int | None): Registro em edição, ou None na inclusão.

        Returns:
            Emission: Registro validado, com os filhos.

        Raises:
            EmissionError: Na primeira regra violada.
        """
        emitted_at = self._parse_emitted_at(data.emitted_at)
        place = self._validate_place(data, options, handler, "da emissão")
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        identification = self._choice(
            data.identification_code,
            self._values(options["identifications"], "CO_IDENTIFICACAO"),
            "Escolha a identificação da emissão.",
        )
        interferer = self._choice(
            data.is_interferer, {"0", "1"}, "Informe se a emissão é interferente."
        )
        ute_id = self._validate_ute(data.ute_id, options["utes"])
        status = self._choice(
            data.status_code,
            self._values(options["statuses"], "CO_SITUACAO"),
            "Escolha a situação da emissão.",
        )
        entity, responsibles = EntityRegistration(EmissionError).validate_optional(
            data, event_id, options["profiles"], handler
        )
        frequencies = self._validate_frequencies(data, options)
        if not frequencies:
            raise EmissionError("Informe ao menos uma frequência da emissão.")
        return Emission(
            event_id=event_id,
            emitted_at=emitted_at,
            identification_code=identification,
            is_interferer=interferer == "1",
            status_code=status,
            entity=entity,
            ute_id=ute_id,
            notes=data.notes.strip() or None,
            created_at=self._parse_opened_at(data.opened_at),
            id=record_id,
            responsibles=responsibles,
            frequencies=frequencies,
            fiscais=tuple(EmissionFiscal(fiscal) for fiscal in fiscal_ids),
            **place,
        )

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
