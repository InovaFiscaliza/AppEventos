"""Consulta e grava testes de etiquetagem e suas tabelas anexas."""

from typing import ClassVar, cast

from src.infra.db_handler import DbRow
from src.modules.arts.label_art_reader import LabelArtReader
from src.modules.common.models import EmittedFrequency, Record
from src.modules.common.record_handler import RecordHandler
from src.modules.tagging.models import (
    OTHER_EQUIPMENT_TYPE,
    SINGLE_PLACE,
    TaggingAttachment,
    TaggingFiscal,
    TaggingLabel,
    TaggingTest,
)

_BATCH_COLUMNS = (
    "ID_LOTE_ETIQUETA",
    "ID_GRUPO_EVENTO",
    "ID_EVENTO",
    "CO_PERMISSAO",
    "NU_INICIAL",
    "NU_FINAL",
    "SG_LOTE",
    "CO_COR",
    "ID_ARTE_ETIQUETA",
)


class TaggingHandler(RecordHandler, LabelArtReader):
    """Lê e grava testes de etiquetagem e as listas próprias do formulário.

    Attributes:
        Os mesmos de RecordHandler.
    """

    record = TaggingTest
    fiscal = TaggingFiscal
    attachment = TaggingAttachment
    child_tables = (TaggingLabel.TABLE,)
    list_columns: ClassVar[tuple[str, ...]] = (
        "CO_TIPO_EQUIPAMENTO",
        "CO_LICENCA",
        "ID_UTE",
        "CO_PERMISSAO",
        "DE_LOCAL",
        "QT_EQUIPAMENTO",
        "IC_EQUIPAMENTO_HOMOLOGADO",
    )

    # --- Listas do formulário ---

    def list_licenses(self) -> list[DbRow]:
        """Lista as situações de licença do equipamento.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_LICENCA` e `DE_LICENCA` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._list_domain("TB_LICENCA", "LICENCA")

    def list_permissions(self) -> list[DbRow]:
        """Lista as permissões de uso indicadas na etiqueta.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_PERMISSAO` e `DE_PERMISSAO` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._list_domain("TB_PERMISSAO_ETIQUETA", "PERMISSAO")

    def list_equipment_types(self) -> list[DbRow]:
        """Lista os tipos de equipamento oferecidos no formulário.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_TIPO_EQUIPAMENTO` e `DE_TIPO_EQUIPAMENTO` em ordem
                de descrição, com "Outros" por último.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._list_domain("TB_TIPO_EQUIPAMENTO", "TIPO_EQUIPAMENTO")
        # sorted é estável: só "Outros" muda de lugar.
        return sorted(
            rows, key=lambda row: row["CO_TIPO_EQUIPAMENTO"] == OTHER_EQUIPMENT_TYPE
        )

    # --- Lotes de etiqueta ---

    def list_label_batches(self, event_id: int) -> list[DbRow]:
        """Lista os lotes cujas etiquetas podem ser usadas no evento.

        Valem os lotes do próprio evento (de sede ou de evento isolado) e, se
        o evento estiver em um grupo, os lotes do grupo inteiro (ex.: ALL). O
        lote de sede que ainda aguarda o evento não vale em nenhum.

        Args:
            event_id (int): Evento do teste.

        Returns:
            list[DbRow]: Colunas de TB_ETIQUETA_LOTE em ordem de numeração, e
                `ARTE` (LabelArt, ou None sem arte própria). Vazia se o evento não existir ou não tiver lotes.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table, order = "TB_ETIQUETA_LOTE", (("NU_INICIAL", "ASC"),)
        with self._unit_of_work():
            event = self._select_row(
                "TB_EVENTO", {"ID_EVENTO": event_id}, columns=("ID_GRUPO_EVENTO",)
            )
            if event is None:
                return []
            batches = self._select_batch(
                table, {"ID_EVENTO": event_id}, columns=_BATCH_COLUMNS, order_by=order
            )
            group_id = event["ID_GRUPO_EVENTO"]
            if group_id is not None:
                batches += self._select_batch(
                    table,
                    {
                        "ID_GRUPO_EVENTO": group_id,
                        "ID_EVENTO": None,
                        "CO_PERMISSAO__ne": SINGLE_PLACE,
                    },
                    columns=_BATCH_COLUMNS,
                    order_by=order,
                )
            arts = self._read_label_arts(row["ID_ARTE_ETIQUETA"] for row in batches)
        batches = [
            {**row, "ARTE": arts.get(row["ID_ARTE_ETIQUETA"])} for row in batches
        ]
        return sorted(batches, key=lambda row: cast(int, row["NU_INICIAL"]))

    def list_used_labels(
        self, batch_ids: list[int], exclude_test_id: int | None
    ) -> list[DbRow]:
        """Lista as etiquetas já gravadas nos lotes, em qualquer teste.

        Serve para recusar etiquetas repetidas antes que o índice único do
        banco recuse a gravação. Lê todas as etiquetas dos lotes, e não só as
        informadas, porque a comparação é pelo número: "015" e "15" são a mesma
        etiqueta, mas o índice único compara o texto.

        Args:
            batch_ids (list[int]): Lotes em que as etiquetas informadas caem.
            exclude_test_id (int | None): Teste em edição, cujas etiquetas não
                contam como repetidas; None na inclusão.

        Returns:
            list[DbRow]: `ID_LOTE_ETIQUETA`, `CO_ETIQUETA` e
                `ID_TESTE_ETIQUETAGEM` de cada etiqueta já usada.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        if not batch_ids:
            return []
        where: dict[str, object] = {"ID_LOTE_ETIQUETA__in": batch_ids}
        if exclude_test_id is not None:
            where["ID_TESTE_ETIQUETAGEM__ne"] = exclude_test_id
        return self._select_batch(
            TaggingLabel.TABLE,
            where,
            columns=("ID_LOTE_ETIQUETA", "CO_ETIQUETA", "ID_TESTE_ETIQUETAGEM"),
        )

    def list_labeled_tests(self, test_ids: list[int]) -> list[DbRow]:
        """Lista o equipamento de cada teste, de qualquer evento.

        Args:
            test_ids (list[int]): Testes das etiquetas de list_used_labels.

        Returns:
            list[DbRow]: `ID_TESTE_ETIQUETAGEM`, `ID_EVENTO`, `ID_ENTIDADE`,
                `CO_TIPO_EQUIPAMENTO`, `DE_LOCAL`, `TX_OBSERVACAO`,
                `NO_ENTIDADE` e `DE_TIPO_EQUIPAMENTO`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        if not test_ids:
            return []
        with self._unit_of_work():
            tests = self._select_batch(
                TaggingTest.TABLE,
                {f"{TaggingTest.ID_COLUMN}__in": test_ids},
                columns=(
                    TaggingTest.ID_COLUMN,
                    "ID_EVENTO",
                    "ID_ENTIDADE",
                    "CO_TIPO_EQUIPAMENTO",
                    "DE_LOCAL",
                    "TX_OBSERVACAO",
                ),
            )
            tests = self._add_entity_names(tests)
            types = {
                row["CO_TIPO_EQUIPAMENTO"]: row["DE_TIPO_EQUIPAMENTO"]
                for row in self.list_equipment_types()
            }
        return [
            {**test, "DE_TIPO_EQUIPAMENTO": types.get(test["CO_TIPO_EQUIPAMENTO"])}
            for test in tests
        ]

    def list_event_frequencies(
        self, event_id: int, exclude_test_id: int | None
    ) -> list[DbRow]:
        """Lista as emissões de RF já gravadas nos testes do evento.

        A tela compara as faixas ocupadas (frequência central ± metade da
        largura) com as do teste em edição e avisa das sobreposições.

        Args:
            event_id (int): Evento dos testes.
            exclude_test_id (int | None): Teste em edição, cujas emissões já
                estão na tabela da tela; None na inclusão.

        Returns:
            list[DbRow]: `ID_TESTE_ETIQUETAGEM`, `VR_FREQUENCIA_MHZ` e
                `VR_BW_KHZ`, em ordem de frequência.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table = EmittedFrequency.TABLE
        where: dict[str, object] = {}
        if exclude_test_id is not None:
            where["ID_TESTE_ETIQUETAGEM__ne"] = exclude_test_id
        return self._select_batch(
            table,
            where,
            columns={
                name: (table, name)
                for name in ("ID_TESTE_ETIQUETAGEM", "VR_FREQUENCIA_MHZ", "VR_BW_KHZ")
            },
            join=(
                "TB_TESTE_ETIQUETAGEM",
                "ID_TESTE_ETIQUETAGEM",
                "ID_TESTE_ETIQUETAGEM",
            ),
            joined_where={"ID_EVENTO": event_id},
            order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
        )

    # --- CRUD do teste ---

    def list_fiscal_names(self, fiscal_ids: list[int]) -> list[str]:
        """Lista os nomes dos fiscais de um teste.

        Args:
            fiscal_ids (list[int]): `FISCAIS` de get_test.

        Returns:
            list[str]: Nomes em ordem alfabética.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        if not fiscal_ids:
            return []
        rows = self._select_batch(
            "TB_FISCAL",
            {"ID_FISCAL__in": fiscal_ids},
            columns=("NO_FISCAL",),
            order_by=(("NO_FISCAL", "ASC"),),
        )
        return [str(row["NO_FISCAL"]) for row in rows]

    # --- Auxiliares de gravação ---

    def _read_children(self, row: DbRow) -> DbRow:
        """Lê as tabelas anexas do teste, com as etiquetas e os nomes que ele exibe.

        Args:
            row (DbRow): Colunas de TB_TESTE_ETIQUETAGEM.

        Returns:
            DbRow: O de RecordHandler, `ETIQUETAS` (CO_ETIQUETA), `ENTIDADE`
                (get_entity) e `DE_TIPO_EQUIPAMENTO`.
        """
        kind = self._select_row(
            "TB_TIPO_EQUIPAMENTO",
            {"CO_TIPO_EQUIPAMENTO": row["CO_TIPO_EQUIPAMENTO"]},
            columns=("DE_TIPO_EQUIPAMENTO",),
        )
        labels = self._select_batch(
            TaggingLabel.TABLE,
            {TaggingTest.ID_COLUMN: row[TaggingTest.ID_COLUMN]},
            columns=("CO_ETIQUETA",),
            order_by=(("ID_TESTE_ETIQUETAGEM_ETIQUETA", "ASC"),),
        )
        return {
            **super()._read_children(row),
            "ETIQUETAS": [label["CO_ETIQUETA"] for label in labels],
            "ENTIDADE": self.get_entity(cast(int, row["ID_ENTIDADE"])),
            "DE_TIPO_EQUIPAMENTO": kind["DE_TIPO_EQUIPAMENTO"] if kind else None,
        }

    def _insert_children(self, record_id: int, record: Record) -> None:
        """Grava as tabelas filhas comuns e as etiquetas.

        Args:
            record_id (int): ID_TESTE_ETIQUETAGEM.
            record (Record): Teste validado.

        Returns:
            None.
        """
        super()._insert_children(record_id, record)
        labels = cast(TaggingTest, record).labels
        self._insert_batch(
            TaggingLabel.TABLE, [item.columns(record_id) for item in labels]
        )
