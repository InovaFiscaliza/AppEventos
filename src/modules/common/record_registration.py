"""Base do cadastro e da edição de teste, emissão suspeita e incidente."""

from abc import abstractmethod
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from typing import ClassVar, cast

from src.infra.db_handler import DbRow
from src.modules.common.attachment_files import AttachmentFiles
from src.modules.common.frequency_registration import FrequencyRegistration
from src.modules.common.models import (
    MAX_LOCATION_LENGTH,
    AttachmentUpload,
    EmittedFrequency,
    PlacedRecordFormData,
    Record,
    RecordFormData,
)
from src.modules.common.record_handler import RecordHandler
from src.modules.common.registration import Registration


class RecordRegistration(Registration):
    """Valida um registro do evento e o grava com os anexos.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota. Cada módulo define uma subclasse com o seu handler, os seus anexos e
    a validação dos campos.

    Attributes:
        handler (type[RecordHandler]): Handler do módulo.
        attachments (type[AttachmentFiles]): Regras e pasta dos anexos.
        missing_message (str): Erro da edição de um registro já excluído.
    """

    handler: ClassVar[type[RecordHandler]]
    attachments: ClassVar[type[AttachmentFiles]]
    missing_message: ClassVar[str]

    def register(
        self,
        data: RecordFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
        *,
        author_id: int,
    ) -> tuple[int, int | None]:
        """Valida e grava um registro novo.

        Args:
            data (RecordFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário.
            uploads (Sequence[AttachmentUpload]): Arquivos enviados.
            author_id (int): Fiscal que cadastra.

        Returns:
            tuple[int, int | None]: Identificador gravado e ID_ENTIDADE usada.

        Raises:
            RegistrationError: Se os dados forem inválidos ou o banco falhar.
        """
        with self._translate_db_error(), closing(self.handler()) as handler:
            record = self._validate(data, event_id, team, options, handler, None)
            with self.attachments().stored(uploads, kept=0) as stored:
                return handler.insert_record(
                    replace(record, attachments=stored), author_id
                )

    def update(
        self,
        record_id: int,
        data: RecordFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> None:
        """Valida e atualiza um registro, substituindo as tabelas filhas.

        Os anexos gravados ficam, exceto os marcados para exclusão, cujos
        arquivos só são apagados depois que o banco confirma; os novos se somam.

        Args:
            record_id (int): Identificador do registro.
            data (RecordFormData): Valores recebidos do formulário.
            event_id (int): Evento do registro.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário.
            uploads (Sequence[AttachmentUpload]): Arquivos novos.

        Returns:
            None.

        Raises:
            RegistrationError: Se os dados forem inválidos, o registro não
                existir mais ou o banco falhar.
        """
        files = self.attachments()
        with self._translate_db_error(), closing(self.handler()) as handler:
            record = self._validate(data, event_id, team, options, handler, record_id)
            saved = {
                cast(int, row[handler.attachment.ID_COLUMN]): cast(
                    str, row["TX_REFERENCIA_ARQUIVO"]
                )
                for row in handler.list_attachments(record_id)
            }
            removed = files.parse_removed(data.removed_attachment_ids, saved)
            with files.stored(uploads, kept=len(saved) - len(removed)) as stored:
                if not handler.update_record(
                    replace(record, attachments=stored), removed
                ):
                    raise self.error(self.missing_message)
        files.discard(saved[item] for item in removed)

    @abstractmethod
    def _validate(
        self,
        data: RecordFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: RecordHandler,
        record_id: int | None,
    ) -> Record:
        """Confere todos os campos, na ordem da tela, e monta o registro.

        Args:
            data (RecordFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (RecordHandler): Handler para conferir entidades,
                responsáveis e o que mais o módulo precisar.
            record_id (int | None): Registro em edição, ou None na inclusão.

        Returns:
            Record: Registro validado, com os filhos; com `id` na edição.

        Raises:
            RegistrationError: Na primeira regra violada.
        """

    def _validate_place(
        self,
        data: PlacedRecordFormData,
        options: Mapping[str, list[DbRow]],
        handler: RecordHandler,
        owner: str,
    ) -> dict[str, object]:
        """Confere o município, o local e as coordenadas de um registro com ponto.

        Args:
            data (PlacedRecordFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Listas do formulário.
            handler (RecordHandler): Handler para ler um município de outro estado.
            owner (str): Dono do ponto nas mensagens, como "da emissão".

        Returns:
            dict[str, object]: Campos do ponto em PlacedRecord.

        Raises:
            RegistrationError: Se algum deles for inválido.
        """
        return {
            "municipality_ibge_code": self._validate_municipality(
                data.municipality_ibge_code,
                options["municipalities"],
                handler,
                f"Escolha o município {owner}.",
            ),
            "location": self._required(
                data.location,
                f"Informe o local ou a referência {owner}.",
                MAX_LOCATION_LENGTH,
            ),
            "latitude": self._parse_coordinate(data.latitude, 90),
            "longitude": self._parse_coordinate(data.longitude, 180),
        }

    def _validate_frequencies(
        self, data: RecordFormData, options: Mapping[str, list[DbRow]]
    ) -> tuple[EmittedFrequency, ...]:
        """Confere as frequências pelas regras de FrequencyRegistration.

        Args:
            data (RecordFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Listas do formulário.

        Returns:
            tuple[EmittedFrequency, ...]: Frequências na ordem informada.

        Raises:
            RegistrationError: Se uma linha for inválida.
        """
        return FrequencyRegistration(self.error).validate(
            data.frequencies_mhz,
            data.bandwidths_khz,
            data.application_type_ids,
            options["application_types"],
        )
