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

    def get_fiscal(self, fiscal_id: int) -> DbRow | None:
        """Lê o nome de um fiscal.

        Args:
            fiscal_id (int): Identificador do fiscal.

        Returns:
            DbRow | None: ID_FISCAL e NO_FISCAL, ou None se o fiscal não existir.

        Raises:
            psycopg.Error: Se a consulta falhar.
        """
        return self._select_row(
            "TB_FISCAL", {"ID_FISCAL": fiscal_id}, columns=("ID_FISCAL", "NO_FISCAL")
        )

    def complete_minimal_fiscal(
        self, fiscal_id: int, email: str | None, department: str | None
    ) -> bool:
        """Completa o e-mail e a lotação de um fiscal que só tem o nome.

        Fiscais com e-mail, cargo, lotação ou local preenchidos ficam como estão.
        Se o e-mail já pertencer a outro fiscal, nada é gravado: provavelmente é a
        mesma pessoa cadastrada com outra grafia do nome.

        Args:
            fiscal_id (int): Identificador do fiscal.
            email (str | None): E-mail a gravar, se houver.
            department (str | None): Sigla da lotação a gravar, se houver.

        Returns:
            bool: True quando o cadastro foi completado.

        Raises:
            psycopg.Error: Se a consulta ou a gravação falhar.
        """
        data = {
            column: value
            for column, value in (
                ("NA_FISCAL_EMAIL", email),
                ("NA_DEPARTMENT", department),
            )
            if value is not None
        }
        if not data:
            return False
        with self._unit_of_work():
            if email is not None and self._select_row(
                "TB_FISCAL",
                {"NA_FISCAL_EMAIL__lower_eq": email},
                columns=("ID_FISCAL",),
            ):
                return False
            # A condição de fiscal mínimo vai no próprio UPDATE.
            updated = self._update_row(
                "TB_FISCAL",
                data,
                {
                    "ID_FISCAL": fiscal_id,
                    "NA_FISCAL_EMAIL": None,
                    "NA_JOB_TITLE": None,
                    "NA_DEPARTMENT": None,
                    "NA_LOCATION": None,
                },
                touch_field="DT_UPDATED_AT",
            )
        return updated == 1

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
