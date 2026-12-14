"""Valida e cadastra grupos de eventos."""

import logging
from collections.abc import Mapping
from contextlib import closing

from psycopg import Error
from psycopg.errors import UniqueViolation

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    MAX_GROUP_NAME_LENGTH,
    EventGroup,
    EventGroupFormData,
    RegistrationError,
)
from src.modules.tagging.label_batch_builder import LabelBatchBuilder
from src.modules.tagging.models import TaggingError

logger = logging.getLogger(__name__)


class EventGroupRegistration:
    """Aplica as regras de cadastro de um grupo de eventos e o grava.

    Args:
        None.

    Returns:
        EventGroupRegistration: Fluxo de cadastro, sem estado próprio.
    """

    def register(
        self, data: EventGroupFormData, images: Mapping[str, bytes]
    ) -> EventGroup:
        """Cadastra um grupo de eventos com nome inédito.

        Maiúsculas e minúsculas não diferenciam dois nomes. A autorização (modo
        Administrador ou Desenvolvedor) deve ser conferida antes.

        Args:
            data (EventGroupFormData): Valores recebidos do formulário.
            images (Mapping[str, bytes]): Arquivos das etiquetas, pelo campo.

        Returns:
            EventGroup: Grupo gravado.

        Raises:
            RegistrationError: Se um campo for inválido ou o nome já existir,
                ou se o banco falhar (`unavailable`).
        """
        name = self._validate_name(data.name)
        if data.labeling_test not in ("0", "1"):
            raise RegistrationError("Informe se o grupo possui teste de etiquetagem.")
        has_labeling_test = data.labeling_test == "1"
        try:
            batches = (
                LabelBatchBuilder.build(data, images, None, "all")
                if has_labeling_test
                else []
            )
        except TaggingError as error:
            raise RegistrationError(str(error)) from error
        try:
            with closing(EventHandler()) as handler:
                existing = handler.find_event_group(name)
                if existing is None:
                    return handler.insert_event_group(name, has_labeling_test, batches)
        except UniqueViolation as error:
            # Dois cadastros simultâneos do mesmo nome passam pela busca prévia.
            raise RegistrationError(self._describe_duplicate(name)) from error
        except Error as error:
            logger.exception("Falha ao cadastrar o grupo de eventos.")
            raise RegistrationError(
                "Não foi possível gravar o grupo no banco de dados.", unavailable=True
            ) from error
        raise RegistrationError(self._describe_duplicate(existing.name))

    @staticmethod
    def _validate_name(name: str) -> str:
        """Valida o nome do grupo.

        Args:
            name (str): Nome enviado pelo formulário.

        Returns:
            str: Nome sem espaços nas extremidades nem repetidos no meio.

        Raises:
            RegistrationError: Se o nome estiver vazio ou for longo demais.
        """
        name = " ".join(name.split())
        if not name:
            raise RegistrationError("Informe o nome do grupo.")
        if len(name) > MAX_GROUP_NAME_LENGTH:
            raise RegistrationError(
                f"O nome do grupo deve ter até {MAX_GROUP_NAME_LENGTH} caracteres."
            )
        return name

    @staticmethod
    def _describe_duplicate(name: str) -> str:
        """Descreve a recusa de um nome já cadastrado.

        Args:
            name (str): Nome do grupo existente.

        Returns:
            str: Mensagem exibida no formulário.
        """
        return f'Já existe o grupo "{name}".'
