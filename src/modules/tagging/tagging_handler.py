"""Consulta e grava testes de etiquetagem e suas tabelas anexas."""

import re
import unicodedata
from typing import cast

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.tagging.models import (
    Entity,
    TaggingFiscal,
    TaggingFrequency,
    TaggingLabel,
    TaggingRecord,
    TaggingTest,
)

# Tabela, coluna de código e coluna de descrição de cada lista do formulário.
_DIMENSIONS = {
    "profiles": ("TB_PERFIL_ENTIDADE", "CO_PERFIL", "DE_PERFIL"),
    "licenses": ("TB_LICENCA", "CO_LICENCA", "DE_LICENCA"),
    "permissions": ("TB_PERMISSAO_ETIQUETA", "CO_PERMISSAO", "DE_PERMISSAO"),
    "equipment_types": (
        "TB_TIPO_EQUIPAMENTO",
        "CO_TIPO_EQUIPAMENTO",
        "DE_TIPO_EQUIPAMENTO",
    ),
    "classifications": (
        "TB_CLASSIFICACAO_TESTE",
        "CO_CLASSIFICACAO",
        "DE_CLASSIFICACAO",
    ),
}
# Tamanho das colunas de código das dimensões que crescem com o uso.
_CODE_LENGTHS = {"equipment_types": 20, "classifications": 30}

# Tabelas anexas, que devem ser apagadas antes do teste no contexto de deletar um teste
_CHILD_TABLES = (TaggingFrequency.TABLE, TaggingLabel.TABLE, TaggingFiscal.TABLE)
_ENTITY_COLUMNS = (
    "ID_ENTIDADE",
    "CO_PERFIL",
    "NO_ENTIDADE",
    "CO_CPF_CNPJ",
    "NO_RESPONSAVEL_CONTATO",
    "CO_TELEFONE",
    "ED_EMAIL",
)
MAX_ENTITY_RESULTS = 10


class TaggingHandler(EventsDb):
    """Lê e grava testes de etiquetagem, entidades e dimensões no SC_EVENTOS.

    Args:
        None.

    Returns:
        TaggingHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Dados de apoio ao formulário ---

    def list_options(self) -> dict[str, list[DbRow]]:
        """Lista os valores já cadastrados de cada dimensão do formulário.

        Args:
            None.

        Returns:
            dict[str, list[DbRow]]: Para cada lista (`profiles`, `licenses`,
                `permissions`, `equipment_types`, `classifications`), linhas
                com `code` e `label` em ordem de descrição. Uma lista pode ser vazia.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            return {
                key: self._select_batch(
                    table,
                    columns={"code": (table, code), "label": (table, label)},
                    order_by=((label, "ASC"),),
                )
                for key, (table, code, label) in _DIMENSIONS.items()
            }

    def list_team(self, event_id: int) -> list[DbRow]:
        """Lista os fiscais da equipe do evento, que podem participar do teste.

        Args:
            event_id (int): Identificador do evento de trabalho.

        Returns:
            list[DbRow]: `ID_FISCAL` e `NO_FISCAL` em ordem alfabética. Vazia
                se o evento não tiver equipe.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            links = self._select_batch(
                "TB_EVENTO_FISCAL", {"ID_EVENTO": event_id}, columns=("ID_FISCAL",)
            )
            ids = [cast(int, row["ID_FISCAL"]) for row in links]
            return self._select_batch(
                "TB_FISCAL",
                {"ID_FISCAL__in": ids},
                columns=("ID_FISCAL", "NO_FISCAL"),
                order_by=(("NO_FISCAL", "ASC"), ("ID_FISCAL", "ASC")),
            )

    # --- Entidades ---

    def find_entities(self, term: str) -> list[DbRow]:
        """Procura entidades pelo nome ou pelo começo do documento.

        Args:
            term (str): Texto digitado. Só dígitos procura também no CPF/CNPJ.

        Returns:
            list[DbRow]: Até MAX_ENTITY_RESULTS entidades em ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        options = {
            "columns": _ENTITY_COLUMNS,
            "order_by": (("NO_ENTIDADE", "ASC"), ("ID_ENTIDADE", "ASC")),
            "limit": MAX_ENTITY_RESULTS,
        }
        pattern = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._unit_of_work():
            found = self._select_batch(
                "TB_ENTIDADE", {"NO_ENTIDADE__ilike": f"%{pattern}%"}, **options
            )
            digits = re.sub(r"\D", "", term)
            if digits:
                by_document = self._select_batch(
                    "TB_ENTIDADE", {"CO_CPF_CNPJ__like": f"{digits}%"}, **options
                )
                known = {row["ID_ENTIDADE"] for row in found}
                found += [row for row in by_document if row["ID_ENTIDADE"] not in known]
        return found[:MAX_ENTITY_RESULTS]

    def get_entity(self, entity_id: int) -> DbRow | None:
        """Lê uma entidade.

        Args:
            entity_id (int): Identificador da entidade.

        Returns:
            DbRow | None: Colunas de contato da entidade, ou None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_ENTIDADE", {"ID_ENTIDADE": entity_id}, columns=_ENTITY_COLUMNS
        )

    def get_entity_by_document(self, document: str) -> DbRow | None:
        """Localiza a entidade que já usa um CPF/CNPJ.

        Args:
            document (str): Documento normalizado.

        Returns:
            DbRow | None: A entidade encontrada, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_ENTIDADE", {"CO_CPF_CNPJ": document}, columns=_ENTITY_COLUMNS
        )

    # --- CRUD do teste ---

    def list_tests(self, event_id: int) -> list[DbRow]:
        """Lista os testes de um evento, do mais recente ao mais antigo.

        Args:
            event_id (int): Evento.

        Returns:
            list[DbRow]: Colunas de TB_TESTE_ETIQUETAGEM com `NO_ENTIDADE`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table = "TB_TESTE_ETIQUETAGEM"
        columns = {
            name: (table, name)
            for name in (
                "ID_TESTE_ETIQUETAGEM",
                "ID_ENTIDADE",
                "CO_TIPO_EQUIPAMENTO",
                "CO_LICENCA",
                "CO_PERMISSAO",
                "DE_LOCAL",
                "QT_EQUIPAMENTO",
                "IC_EQUIPAMENTO_HOMOLOGADO",
                "DH_CRIACAO",
            )
        }
        columns["NO_ENTIDADE"] = ("TB_ENTIDADE", "NO_ENTIDADE")
        return self._select_batch(
            table,
            {"ID_EVENTO": event_id},
            columns=columns,
            join=("TB_ENTIDADE", "ID_ENTIDADE", "ID_ENTIDADE"),
            order_by=(("DH_CRIACAO", "DESC"), ("ID_TESTE_ETIQUETAGEM", "DESC")),
        )

    def get_test(self, test_id: int) -> DbRow | None:
        """Lê um teste com a entidade, as descrições e as tabelas anexas.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            DbRow | None: Colunas do teste, `ENTIDADE` (linha da entidade),
                `DE_TIPO_EQUIPAMENTO`, `FREQUENCIAS` (com `DE_CLASSIFICACAO`),
                `ETIQUETAS` (códigos) e `FISCAIS` (IDs). None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            test = self._select_row(
                "TB_TESTE_ETIQUETAGEM", {"ID_TESTE_ETIQUETAGEM": test_id}
            )
            if test is None:
                return None
            where = {"ID_TESTE_ETIQUETAGEM": test_id}
            kind = self._select_row(
                "TB_TIPO_EQUIPAMENTO",
                {"CO_TIPO_EQUIPAMENTO": test["CO_TIPO_EQUIPAMENTO"]},
                columns=("DE_TIPO_EQUIPAMENTO",),
            )
            frequencies = self._select_batch(
                "TB_TESTE_ETIQUETAGEM_FREQUENCIA",
                where,
                columns={
                    "VR_FREQUENCIA_MHZ": (
                        "TB_TESTE_ETIQUETAGEM_FREQUENCIA",
                        "VR_FREQUENCIA_MHZ",
                    ),
                    "VR_LARGURA_KHZ": (
                        "TB_TESTE_ETIQUETAGEM_FREQUENCIA",
                        "VR_LARGURA_KHZ",
                    ),
                    "CO_CLASSIFICACAO": (
                        "TB_TESTE_ETIQUETAGEM_FREQUENCIA",
                        "CO_CLASSIFICACAO",
                    ),
                    "DE_CLASSIFICACAO": ("TB_CLASSIFICACAO_TESTE", "DE_CLASSIFICACAO"),
                },
                join=("TB_CLASSIFICACAO_TESTE", "CO_CLASSIFICACAO", "CO_CLASSIFICACAO"),
                order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
            )
            labels = self._select_batch(
                "TB_TESTE_ETIQUETAGEM_ETIQUETA",
                where,
                columns=("CO_ETIQUETA",),
                order_by=(("ID_TESTE_ETIQUETAGEM_ETIQUETA", "ASC"),),
            )
            fiscais = self._select_batch(
                "TB_TESTE_ETIQUETAGEM_FISCAL",
                where,
                columns=("ID_FISCAL",),
                order_by=(("ID_FISCAL", "ASC"),),
            )
            return {
                **test,
                "ENTIDADE": self.get_entity(cast(int, test["ID_ENTIDADE"])),
                "DE_TIPO_EQUIPAMENTO": kind["DE_TIPO_EQUIPAMENTO"] if kind else None,
                "FREQUENCIAS": frequencies,
                "ETIQUETAS": [row["CO_ETIQUETA"] for row in labels],
                "FISCAIS": [row["ID_FISCAL"] for row in fiscais],
            }

    def insert_test(self, record: TaggingRecord) -> tuple[int, int]:
        """Grava o teste, a entidade nova, as dimensões novas e as tabelas anexas.

        Tudo ocorre em uma única transação: uma falha não deixa nada gravado.

        Args:
            record (TaggingRecord): Teste validado.

        Returns:
            tuple[int, int]: ID_TESTE_ETIQUETAGEM gravado e ID_ENTIDADE usada,
                que pode ter sido criada agora.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            columns = self._test_columns(record)
            columns["ID_EVENTO"] = record.test.event_id
            if record.test.created_at is not None:
                columns["DH_CRIACAO"] = record.test.created_at
            row = self._insert_row(
                TaggingTest.TABLE, columns, returning=("ID_TESTE_ETIQUETAGEM",)
            )
            if row is None:
                raise RuntimeError(
                    "A inserção do teste não retornou seu identificador."
                )
            test_id = cast(int, row["ID_TESTE_ETIQUETAGEM"])
            self._insert_children(test_id, record)
        return test_id, cast(int, columns["ID_ENTIDADE"])

    def update_test(self, test_id: int, record: TaggingRecord) -> bool:
        """Atualiza o teste e substitui o conteúdo das tabelas anexas.

        O evento e o DH_CRIACAO originais são mantidos.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            record (TaggingRecord): Novos dados validados.

        Returns:
            bool: False se o teste não existir mais.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        with self._unit_of_work():
            where = {"ID_TESTE_ETIQUETAGEM": test_id}
            if not self._update_row(
                TaggingTest.TABLE, self._test_columns(record), where
            ):
                return False
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            self._insert_children(test_id, record)
        return True

    def delete_test(self, test_id: int) -> bool:
        """Exclui o teste e as tabelas anexas. A entidade e as dimensões ficam.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            bool: False se o teste não existir.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão.
        """
        where = {"ID_TESTE_ETIQUETAGEM": test_id}
        with self._unit_of_work():
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            return bool(self._delete_row("TB_TESTE_ETIQUETAGEM", where))

    # --- Códigos de dimensão ---

    @staticmethod
    def make_code(label: str, length: int) -> str:
        """Gera um código de dimensão a partir da descrição.

        Args:
            label (str): Descrição, como "Rádio portátil".
            length (int): Tamanho máximo da coluna de código.

        Returns:
            str: Maiúsculas sem acento, com `_` entre palavras, como "RADIO_PORTATIL".
                "ITEM" quando o texto não tem letras nem números.
        """
        ascii_text = (
            unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
        )
        code = re.sub(r"[^A-Z0-9]+", "_", ascii_text.upper()).strip("_")
        return code[:length].rstrip("_") or "ITEM"

    # --- Auxiliares de gravação ---

    def _test_columns(self, record: TaggingRecord) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM, criando entidade e tipo se preciso.

        Args:
            record (TaggingRecord): Teste validado.

        Returns:
            dict[str, object]: Colunas editáveis do teste.
        """
        return record.test.columns(
            self._resolve_entity(record),
            self._resolve_code("equipment_types", record.test.equipment_type),
        )

    def _resolve_entity(self, record: TaggingRecord) -> int:
        """Devolve a entidade escolhida ou grava a nova.

        Args:
            record (TaggingRecord): Teste com `entity_id` ou `entity`.

        Returns:
            int: ID_ENTIDADE.

        Raises:
            ValueError: Se o registro não trouxer entidade.
            RuntimeError: Se o insert não devolver o identificador.
        """
        if record.entity_id is not None:
            return record.entity_id
        if record.entity is None:
            raise ValueError("O teste precisa de entity_id ou de uma entidade nova.")
        row = self._insert_row(
            Entity.TABLE, record.entity.columns(), returning=("ID_ENTIDADE",)
        )
        if row is None:
            raise RuntimeError("A inserção da entidade não retornou seu identificador.")
        return cast(int, row["ID_ENTIDADE"])

    def _resolve_code(self, dimension: str, label: str) -> str:
        """Devolve o código de uma descrição, criando-a se ainda não existir.

        Descrições iguais sem diferença de maiúsculas reaproveitam o mesmo código.
        O código novo vem do texto ("Rádio portátil" → "RADIO_PORTATIL") e
        ganha sufixo numérico se já estiver em uso.

        Args:
            dimension (str): `equipment_types` ou `classifications`.
            label (str): Descrição validada.

        Returns:
            str: Código existente ou recém-criado.
        """
        table, code_column, label_column = _DIMENSIONS[dimension]
        found = self._select_row(
            table, {f"{label_column}__lower_eq": label}, columns=(code_column,)
        )
        if found is not None:
            return cast(str, found[code_column])
        code = self.make_code(label, _CODE_LENGTHS[dimension])
        candidate, suffix = code, 1
        while (
            self._select_row(table, {code_column: candidate}, columns=(code_column,))
            is not None
        ):
            suffix += 1
            tail = f"_{suffix}"
            candidate = code[: _CODE_LENGTHS[dimension] - len(tail)] + tail
        self._insert_row(table, {code_column: candidate, label_column: label})
        return candidate

    def _insert_children(self, test_id: int, record: TaggingRecord) -> None:
        """Grava frequências, etiquetas e fiscais do teste.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            record (TaggingRecord): Teste validado.

        Returns:
            None.
        """
        frequencies = [
            item.columns(
                test_id, self._resolve_code("classifications", item.classification)
            )
            for item in record.frequencies
        ]
        self._insert_batch(TaggingFrequency.TABLE, frequencies)
        self._insert_batch(
            TaggingLabel.TABLE, [item.columns(test_id) for item in record.labels]
        )
        self._insert_batch(
            TaggingFiscal.TABLE, [item.columns(test_id) for item in record.fiscais]
        )
