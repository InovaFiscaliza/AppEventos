"""Telas do incidente."""

from typing import ClassVar

from src.infra.db_handler import DbRow
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.issue_registration import IssueRegistration
from src.modules.issues.models import IssueFormData
from src.web.common.record_form import saved_values
from src.web.common.record_pages import PlacedRecordPages


class IssuePages(PlacedRecordPages):
    """Cadastro e consulta de incidentes.

    Attributes:
        Os mesmos da classe base.
    """

    registration = IssueRegistration
    form_data = IssueFormData
    slug = "incidente"
    routes: ClassVar[dict[str, str]] = {
        "form": "registration_issue",
        "save": "save_issue",
        "query": "query_issue",
        "detail": "query_issue_detail",
        "save_changes": "save_query_issue",
        "attachment": "query_issue_attachment",
    }
    id_name = "issue_id"
    prefix = "incidente"
    new_page = "issues/issue_new.html"
    list_page = "issues/issue_list.html"
    detail_page = "issues/issue_detail.html"
    kind_column = "CO_TIPO_INCIDENTE"
    location_column = "DE_LOCAL"
    title = "Incidentes"
    singular = "incidente"
    plural = "incidentes"
    gender = "o"
    created_text = "O incidente foi gravado e abriu um ticket. Preencha o próximo."

    def load_options(
        self, handler: IssueHandler, event_id: int, data: IssueFormData
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê as listas próprias do formulário.

        Args:
            handler (IssueHandler): Handler com a conexão em uso.
            event_id (int): Evento de trabalho.
            data (IssueFormData): Valores do formulário.

        Returns:
            dict[str, list[DbRow]]: `types`, `statuses` e `municipalities`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return {
            "types": handler.list_types(),
            **super().load_options(handler, event_id, data),
        }

    def list_kinds(self, handler: IssueHandler) -> dict[str, str]:
        """Coleta: descrição de cada tipo de incidente.

        Args:
            handler (IssueHandler): Handler com a conexão em uso.

        Returns:
            dict[str, str]: Descrição por código.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return {
            row["CO_TIPO_INCIDENTE"]: row["DE_TIPO_INCIDENTE"]
            for row in handler.list_types()
        }

    def form_values(self, row: DbRow) -> IssueFormData:
        """Manipulação: converte um incidente gravado nos valores do formulário.

        Os responsáveis já vinculados não entram: a tela os desenha a partir de
        `load_form`.

        Args:
            row (DbRow): Registro lido por IssueHandler.get_record.

        Returns:
            IssueFormData: Valores no formato que o formulário envia.
        """
        return IssueFormData(
            **saved_values(row),
            **self._place_values(row),
            notes=row["TX_OBSERVACAO"],
            type_code=row["CO_TIPO_INCIDENTE"],
        )
