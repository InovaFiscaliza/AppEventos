"""Cadastro e sincronização de fiscais."""

from typing import cast

from src.infra.db_eventos import DbEventos
from src.infra.db_handler import DbRow


class FiscalHandler(DbEventos):
    """Operações de cadastro no esquema de eventos."""

    def listar_fiscais_para_evento(self) -> list[DbRow]:
        """Lista os fiscais disponíveis no seletor de responsável.

        Args:
            None.

        Returns:
            list[DbRow]: Identificadores e nomes em ordem alfabética.
        """
        return self._select_batch(
            "TB_FISCAL",
            columns=("ID_FISCAL", "NO_FISCAL"),
            order_by=(("NO_FISCAL", "ASC"), ("ID_FISCAL", "ASC")),
        )

    def sincronizar_fiscal(self, perfil: dict) -> int:
        """Insere ou atualiza o fiscal identificado pelo e-mail do perfil.

        Args:
            perfil (dict): Nome e e-mail validados e dados opcionais de cargo,
                departamento, local e avatar.

        Returns:
            int: Identificador do fiscal cadastrado ou já existente.

        Raises:
            psycopg.Error: Se a sincronização no banco falhar.
        """
        fiscal = self._upsert_lower(
            "TB_FISCAL",
            {
                "NA_FISCAL_EMAIL": perfil["email"],
                "NO_FISCAL": perfil["nome"],
                "NA_DEPARTMENT": perfil["departamento"],
                "NA_JOB_TITLE": perfil["cargo"],
                "NA_LOCATION": perfil["local"],
                "NA_URL_PROFILE_IMG": perfil.get("avatar_url"),
            },
            conflict_column="NA_FISCAL_EMAIL",
            returning=("ID_FISCAL",),
            touch_field="DT_UPDATED_AT",
        )
        return cast(int, fiscal["ID_FISCAL"])
