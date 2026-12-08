"""Cadastro e sincronização de fiscais."""

from typing import cast

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb


class FiscalHandler(EventsDb):
    """Operações de cadastro de fiscais no esquema de eventos."""

    def list_fiscais_for_event(self) -> list[DbRow]:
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

    def sync_fiscal(self, profile: dict) -> int:
        """Insere ou atualiza o fiscal identificado pelo nome do perfil.

        Args:
            profile (dict): Nome e e-mail validados e dados opcionais de cargo,
                departamento, local e avatar.

        Returns:
            int: Identificador do fiscal cadastrado ou já existente.

        Raises:
            psycopg.Error: Se a sincronização no banco falhar.
        """
        fiscal = self._upsert_lower(
            "TB_FISCAL",
            {
                "NA_FISCAL_EMAIL": profile["email"],
                "NO_FISCAL": profile["name"],
                "NA_DEPARTMENT": profile["department"],
                "NA_JOB_TITLE": profile["job_title"],
                "NA_LOCATION": profile["location"],
                "NA_URL_PROFILE_IMG": profile.get("avatar_url"),
            },
            conflict_column="NO_FISCAL",
            returning=("ID_FISCAL",),
            touch_field="DT_UPDATED_AT",
        )
        return cast(int, fiscal["ID_FISCAL"])

    def insert_minimal_fiscal(self, names: list[str]) -> list[int]:
        """Insere um fiscal com informações mínimas.

        Args:
            names (list[str]): Nomes dos fiscais.

        Returns:
            list[int]: Identificadores dos fiscais cadastrados.

        Raises:
            psycopg.Error: Se a inserção no banco falhar.
        """
        output = []
        for name in names:
            if not name:
                raise ValueError("O nome do fiscal não pode ser vazio.")
            fiscal = self._upsert_lower(
                "TB_FISCAL",
                {
                    "NO_FISCAL": name,
                },
                conflict_column="NO_FISCAL",
                returning=("ID_FISCAL",),
            )
            output.append(cast(int, fiscal["ID_FISCAL"]))
        return output
