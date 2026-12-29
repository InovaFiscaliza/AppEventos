"""Cadastro e sincronização de fiscais."""

from collections.abc import Collection
from typing import cast

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.fiscais.models import FiscalRolesError

# TB_ROLES.NA_ROLE do administrador: ao menos um fiscal mantém este papel.
_ADMIN_ROLE = "admin"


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

    def list_directory(self) -> tuple[list[DbRow], list[DbRow]]:
        """Lê os fiscais do diretório e os papéis globais ativos de cada um.

        Args:
            None.

        Returns:
            tuple[list[DbRow], list[DbRow]]: Fiscais (ID, nome, e-mail, cargo,
                lotação e local) em ordem alfabética, e pares ID_FISCAL/NA_ROLE
                dos papéis ativos em TB_FISCAL_ROLE.

        Raises:
            psycopg.Error: Se a consulta falhar.
        """
        # Sem a transação, cada leitura abriria e fecharia sua própria conexão.
        with self._unit_of_work():
            fiscais = self._select_batch(
                "TB_FISCAL",
                columns=(
                    "ID_FISCAL",
                    "NO_FISCAL",
                    "NA_FISCAL_EMAIL",
                    "NA_JOB_TITLE",
                    "NA_DEPARTMENT",
                    "NA_LOCATION",
                ),
                order_by=(("NO_FISCAL", "ASC"), ("ID_FISCAL", "ASC")),
            )
            roles = self._select_batch(
                "TB_FISCAL_ROLE",
                {"IS_ACTIVE": True},
                columns={
                    "ID_FISCAL": ("TB_FISCAL_ROLE", "ID_FISCAL"),
                    "NA_ROLE": ("TB_ROLES", "NA_ROLE"),
                },
                join=("TB_ROLES", "FK_ROLE", "ID_ROLE"),
            )
        return fiscais, roles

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

    def update_roles(self, fiscal_id: int, roles: Collection[str]) -> str | None:
        """Deixa ativos em TB_FISCAL_ROLE só os papéis globais pedidos.

        Só grava o que muda: o papel concedido é inserido ou reativado, e o
        retirado fica com IS_ACTIVE falso, preservando o histórico. A linha do
        fiscal fica bloqueada até o fim, para duas edições simultâneas não se
        misturarem.

        Args:
            fiscal_id (int): Identificador do fiscal.
            roles (Collection[str]): Nomes dos papéis (TB_ROLES.NA_ROLE) que
                devem ficar ativos. Vazio retira todos.

        Returns:
            str | None: NO_FISCAL, ou None se o fiscal não existir.

        Raises:
            ValueError: Se um papel pedido não existir em TB_ROLES.
            FiscalRolesError: Se o fiscal for o último administrador e perderia
                o papel.
            psycopg.Error: Se a consulta ou a gravação falhar.
        """
        with self._unit_of_work():
            fiscal = self._select_batch(
                "TB_FISCAL",
                {"ID_FISCAL": fiscal_id},
                columns=("NO_FISCAL",),
                limit=1,
                for_update=True,
            )
            if not fiscal:
                return None
            role_ids = {
                cast(str, row["NA_ROLE"]): cast(int, row["ID_ROLE"])
                for row in self._select_batch("TB_ROLES")
            }
            if unknown := set(roles) - role_ids.keys():
                raise ValueError(f"Papéis inexistentes em TB_ROLES: {sorted(unknown)}")
            active = {
                cast(int, row["FK_ROLE"])
                for row in self._select_batch(
                    "TB_FISCAL_ROLE",
                    {"ID_FISCAL": fiscal_id, "IS_ACTIVE": True},
                    columns=("FK_ROLE",),
                )
            }
            wanted = {role_ids[role] for role in roles}
            admin_id = role_ids[_ADMIN_ROLE]
            if admin_id in active - wanted:
                # O bloqueio impede que dois administradores saiam ao mesmo tempo.
                admins = self._select_batch(
                    "TB_FISCAL_ROLE",
                    {"FK_ROLE": admin_id, "IS_ACTIVE": True},
                    columns=("ID_FISCAL",),
                    order_by=(("ID_FISCAL", "ASC"),),
                    for_update=True,
                )
                if len(admins) == 1:
                    raise FiscalRolesError(
                        "O sistema precisa de ao menos um administrador. Dê o perfil "
                        "a outro fiscal antes de retirar este."
                    )
            for role_id in sorted(wanted - active):
                self._upsert_row(
                    "TB_FISCAL_ROLE",
                    {"ID_FISCAL": fiscal_id, "FK_ROLE": role_id, "IS_ACTIVE": True},
                    conflict_columns=("ID_FISCAL", "FK_ROLE"),
                    touch_field="DT_UPDATED_AT",
                )
            for role_id in sorted(active - wanted):
                self._update_row(
                    "TB_FISCAL_ROLE",
                    {"IS_ACTIVE": False},
                    {"ID_FISCAL": fiscal_id, "FK_ROLE": role_id},
                    touch_field="DT_UPDATED_AT",
                )
        return cast(str, fiscal[0]["NO_FISCAL"])
