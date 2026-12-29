"""Consulta e grava testes de etiquetagem e suas tabelas anexas."""

from typing import cast

from src.infra.db_handler import DbRow
from src.modules.arts.label_art_reader import LabelArtReader
from src.modules.common.frequency_handler import FrequencyHandler
from src.modules.common.models import EmittedFrequency
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.tagging.models import (
    OTHER_EQUIPMENT_TYPE,
    SINGLE_PLACE,
    TaggingAttachment,
    TaggingFiscal,
    TaggingLabel,
    TaggingTest,
)

# Tabelas anexas, que devem ser apagadas antes do teste no contexto de deletar um teste.
# Os anexos ficam fora: a edição apaga só os marcados, não substitui a lista.
_CHILD_TABLES = (EmittedFrequency.TABLE, TaggingLabel.TABLE, TaggingFiscal.TABLE)
_ATTACHMENT_COLUMNS = (
    "ID_TESTE_ETIQUETAGEM_ANEXO",
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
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


class TaggingHandler(ResponsibleHandler, FrequencyHandler, LabelArtReader):
    """Lê e grava testes de etiquetagem e as listas próprias do formulário.

    Herda os handlers da entidade, do responsável e da frequência emitida:
    o teste, a entidade nova, os responsáveis e as frequências são gravados
    na mesma conexão e transação.

    Args:
        None.

    Returns:
        TaggingHandler: Handler configurado para abrir a sessão sob demanda.
    """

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
        return self._select_batch(
            "TB_LICENCA",
            columns=("CO_LICENCA", "DE_LICENCA"),
            order_by=(("DE_LICENCA", "ASC"),),
        )

    def list_permissions(self) -> list[DbRow]:
        """Lista as permissões de uso indicadas na etiqueta.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_PERMISSAO` e `DE_PERMISSAO` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_PERMISSAO_ETIQUETA",
            columns=("CO_PERMISSAO", "DE_PERMISSAO"),
            order_by=(("DE_PERMISSAO", "ASC"),),
        )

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
        rows = self._select_batch(
            "TB_TIPO_EQUIPAMENTO",
            columns=("CO_TIPO_EQUIPAMENTO", "DE_TIPO_EQUIPAMENTO"),
            order_by=(("DE_TIPO_EQUIPAMENTO", "ASC"),),
        )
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
                "ID_UTE",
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
                `RESPONSAVEIS` (da entidade no evento), `DE_TIPO_EQUIPAMENTO`,
                `FREQUENCIAS` (`VR_FREQUENCIA_MHZ`, `VR_BW_KHZ` e `ID_TIPO_APLICACAO`),
                `ETIQUETAS` (códigos), `FISCAIS` (IDs) e `ANEXOS` (linhas de
                TB_TESTE_ETIQUETAGEM_ANEXO, da mais antiga à mais recente).
                None se não existir.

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
                EmittedFrequency.TABLE,
                where,
                columns=("VR_FREQUENCIA_MHZ", "VR_BW_KHZ", "ID_TIPO_APLICACAO"),
                order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
            )
            labels = self._select_batch(
                "TB_ETIQUETA",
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
            entity_id = cast(int, test["ID_ENTIDADE"])
            return {
                **test,
                "ENTIDADE": self.get_entity(entity_id),
                "RESPONSAVEIS": self.list_responsibles(
                    cast(int, test["ID_EVENTO"]), entity_id
                ),
                "DE_TIPO_EQUIPAMENTO": kind["DE_TIPO_EQUIPAMENTO"] if kind else None,
                "FREQUENCIAS": frequencies,
                "ETIQUETAS": [row["CO_ETIQUETA"] for row in labels],
                "FISCAIS": [row["ID_FISCAL"] for row in fiscais],
                "ANEXOS": self.list_attachments(test_id),
            }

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

    def list_attachments(self, test_id: int) -> list[DbRow]:
        """Lista os anexos de um teste, do mais antigo ao mais recente.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            list[DbRow]: ID, nome, tipo, tamanho, referência e DH_CRIACAO.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            TaggingAttachment.TABLE,
            {"ID_TESTE_ETIQUETAGEM": test_id},
            columns=_ATTACHMENT_COLUMNS,
            order_by=(("DH_CRIACAO", "ASC"), ("ID_TESTE_ETIQUETAGEM_ANEXO", "ASC")),
        )

    def get_attachment(self, test_id: int, attachment_id: int) -> DbRow | None:
        """Lê um anexo com o evento do teste, para conferir o acesso.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM do endereço.
            attachment_id (int): ID_TESTE_ETIQUETAGEM_ANEXO.

        Returns:
            DbRow | None: Colunas do anexo e `ID_EVENTO`; None se o anexo não
                existir ou for de outro teste.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table = TaggingAttachment.TABLE
        columns = {name: (table, name) for name in _ATTACHMENT_COLUMNS}
        columns["ID_EVENTO"] = (TaggingTest.TABLE, "ID_EVENTO")
        rows = self._select_batch(
            table,
            {
                "ID_TESTE_ETIQUETAGEM_ANEXO": attachment_id,
                "ID_TESTE_ETIQUETAGEM": test_id,
            },
            columns=columns,
            join=(TaggingTest.TABLE, "ID_TESTE_ETIQUETAGEM", "ID_TESTE_ETIQUETAGEM"),
            limit=1,
        )
        return rows[0] if rows else None

    def insert_test(self, test: TaggingTest) -> tuple[int, int]:
        """Grava o teste, a entidade nova, os responsáveis e as tabelas filhas.

        Tudo ocorre em uma única transação: uma falha não deixa nada gravado.

        Args:
            test (TaggingTest): Teste validado.

        Returns:
            tuple[int, int]: ID_TESTE_ETIQUETAGEM gravado e ID_ENTIDADE usada,
                que pode ter sido criada agora.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            entity_id = self.save_entity(test.entity)
            columns = test.columns(entity_id)
            columns["ID_EVENTO"] = test.event_id
            if test.created_at is not None:
                columns["DH_CRIACAO"] = test.created_at
            row = self._insert_row(
                TaggingTest.TABLE, columns, returning=("ID_TESTE_ETIQUETAGEM",)
            )
            if row is None:
                raise RuntimeError(
                    "A inserção do teste não retornou seu identificador."
                )
            test_id = cast(int, row["ID_TESTE_ETIQUETAGEM"])
            self.link_responsibles(test.event_id, entity_id, test.responsibles)
            self._insert_children(test_id, test)
        return test_id, entity_id

    def update_test(
        self, test: TaggingTest, removed_attachment_ids: tuple[int, ...] = ()
    ) -> bool:
        """Atualiza o teste e substitui o conteúdo das tabelas filhas.

        O evento e o DH_CRIACAO originais são mantidos. Responsáveis novos são
        vinculados; os vínculos existentes ficam, porque valem para os outros
        testes da entidade no evento. Os anexos gravados ficam, menos os
        marcados; os novos se somam.

        Args:
            test (TaggingTest): Novos dados validados, com o `id` do teste.
            removed_attachment_ids (tuple[int, ...]): Anexos gravados a apagar.

        Returns:
            bool: False se o teste não existir mais.

        Raises:
            ValueError: Se o teste não trouxer `id`.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        if test.id is None:
            raise ValueError("A edição precisa do ID do teste.")
        where = {"ID_TESTE_ETIQUETAGEM": test.id}
        with self._unit_of_work():
            entity_id = self.save_entity(test.entity)
            if not self._update_row(TaggingTest.TABLE, test.columns(entity_id), where):
                return False
            self.link_responsibles(test.event_id, entity_id, test.responsibles)
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            if removed_attachment_ids:
                self._delete_batch(
                    TaggingAttachment.TABLE,
                    {
                        **where,
                        "ID_TESTE_ETIQUETAGEM_ANEXO__in": list(removed_attachment_ids),
                    },
                )
            self._insert_children(test.id, test)
        return True

    def delete_test(self, test_id: int) -> bool:
        """Exclui o teste e as tabelas anexas.

        A entidade, os responsáveis e seus vínculos com o evento e as dimensões
        ficam: pertencem à entidade no evento, não ao teste. Os arquivos dos
        anexos são apagados por quem chama, depois da exclusão.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            bool: False se o teste não existir.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão.
        """
        where = {"ID_TESTE_ETIQUETAGEM": test_id}
        with self._unit_of_work():
            for table in (*_CHILD_TABLES, TaggingAttachment.TABLE):
                self._delete_batch(table, where)
            return bool(self._delete_row(TaggingTest.TABLE, where))

    # --- Auxiliares de gravação ---

    def _insert_children(self, test_id: int, test: TaggingTest) -> None:
        """Grava frequências, etiquetas, fiscais e anexos novos do teste.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            test (TaggingTest): Teste validado.

        Returns:
            None.
        """
        self.insert_frequencies(
            test.frequencies, test.event_id, tagging_test_id=test_id
        )
        self._insert_batch(
            TaggingLabel.TABLE, [item.columns(test_id) for item in test.labels]
        )
        self._insert_batch(
            TaggingFiscal.TABLE, [item.columns(test_id) for item in test.fiscais]
        )
        self._insert_batch(
            TaggingAttachment.TABLE,
            [item.columns(test_id) for item in test.attachments],
        )
