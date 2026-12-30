"""Telas da emissão suspeita."""

from contextlib import closing
from typing import ClassVar

from src.infra.db_handler import DbRow
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.emission_registration import EmissionRegistration
from src.modules.emissions.models import EmissionFormData
from src.modules.utes.ute_handler import UteHandler
from src.web.common.record_form import TIMEZONE, saved_values
from src.web.common.record_pages import PlacedRecordPages
from src.web.utes.ute_views import ute_comparison, ute_options


class EmissionPages(PlacedRecordPages):
    """Cadastro e consulta de emissões suspeitas.

    Attributes:
        Os mesmos da classe base.
    """

    registration = EmissionRegistration
    form_data = EmissionFormData
    slug = "emissao-suspeita"
    routes: ClassVar[dict[str, str]] = {
        "form": "registration_suspicious_emission",
        "save": "save_suspicious_emission",
        "query": "query_suspicious_emission",
        "detail": "query_suspicious_emission_detail",
        "save_changes": "save_query_suspicious_emission",
        "attachment": "query_suspicious_emission_attachment",
    }
    id_name = "emission_id"
    prefix = "emissao"
    new_page = "emissions/emission_new.html"
    list_page = "emissions/emission_list.html"
    detail_page = "emissions/emission_detail.html"
    kind_column = "CO_IDENTIFICACAO"
    location_column = "DE_LOCAL_REGIAO"
    title = "Emissões suspeitas"
    singular = "emissão"
    plural = "emissões"
    gender = "a"
    created_text = "A emissão foi gravada e abriu um ticket. Preencha a próxima."

    def load_options(
        self, handler: EmissionHandler, event_id: int, data: EmissionFormData
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê as listas próprias do formulário.

        Args:
            handler (EmissionHandler): Handler com a conexão em uso.
            event_id (int): Evento de trabalho.
            data (EmissionFormData): Valores do formulário.

        Returns:
            dict[str, list[DbRow]]: `identifications`, `utes`, `statuses` e
                `municipalities`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with closing(UteHandler()) as utes:
            event_utes = utes.list_utes(event_id)
        return {
            "identifications": handler.list_identifications(),
            "utes": event_utes,
            **super().load_options(handler, event_id, data),
        }

    def form_context(
        self, form: dict | None, data: EmissionFormData, fiscal_id: int | None
    ) -> dict:
        """Manipulação: acrescenta as opções de UTE ao contexto comum.

        Args:
            form (dict | None): Resultado de load_form.
            data (EmissionFormData): Valores a exibir.
            fiscal_id (int | None): Fiscal da sessão.

        Returns:
            dict: Contexto do template, ou `form_unavailable` se o banco falhou.
        """
        context = super().form_context(form, data, fiscal_id)
        if form is None:
            return context
        return {**context, "ute_options": ute_options(form["options"]["utes"])}

    def list_kinds(self, handler: EmissionHandler) -> dict[str, str]:
        """Coleta: descrição de cada identificação.

        Args:
            handler (EmissionHandler): Handler com a conexão em uso.

        Returns:
            dict[str, str]: Descrição por código.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return {
            row["CO_IDENTIFICACAO"]: row["DE_IDENTIFICACAO"]
            for row in handler.list_identifications()
        }

    def form_values(self, row: DbRow) -> EmissionFormData:
        """Manipulação: converte uma emissão gravada nos valores do formulário.

        Os responsáveis já vinculados não entram: a tela os desenha a partir de
        `load_form`.

        Args:
            row (DbRow): Registro lido por EmissionHandler.get_record.

        Returns:
            EmissionFormData: Valores no formato que o formulário envia.
        """
        emitted_at = row["DH_EMISSAO"].astimezone(TIMEZONE)
        return EmissionFormData(
            **saved_values(row),
            **self._place_values(row),
            emitted_at=emitted_at.strftime("%Y-%m-%dT%H:%M"),
            notes=row["TX_OBSERVACAO"] or "",
            identification_code=row["CO_IDENTIFICACAO"],
            is_interferer=str(row["IC_INTERFERENTE"]),
            ute_id=str(row["ID_UTE"] or ""),
        )

    def reading_context(self, row: DbRow, form: dict) -> dict:
        """Manipulação: compara as frequências medidas com as autorizadas por UTE.

        Args:
            row (DbRow): Registro gravado.
            form (dict): Resultado de load_form.

        Returns:
            dict: `ute_comparison`.
        """
        utes, code = form["options"]["utes"], row["CO_MUNICIPIO_IBGE"]
        return {"ute_comparison": ute_comparison(row, utes, row["DH_EMISSAO"], code)}
