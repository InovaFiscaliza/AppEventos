"""Consulta e grava testes de etiquetagem e suas tabelas anexas."""

import re
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.arts.label_art_reader import LabelArtReader
from src.modules.tagging.models import (
    OTHER_EQUIPMENT_TYPE,
    SINGLE_PLACE,
    Entity,
    Responsible,
    TaggingAttachment,
    TaggingFiscal,
    TaggingFrequency,
    TaggingLabel,
    TaggingRecord,
    TaggingTest,
)

# Tabelas anexas, que devem ser apagadas antes do teste no contexto de deletar um teste.
# Os anexos ficam fora: a edição apaga só os marcados, não substitui a lista.
_CHILD_TABLES = (TaggingFrequency.TABLE, TaggingLabel.TABLE, TaggingFiscal.TABLE)
_ATTACHMENT_COLUMNS = (
    "ID_TESTE_ETIQUETAGEM_ANEXO",
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
)
_ENTITY_COLUMNS = ("ID_ENTIDADE", "CO_PERFIL", "NO_ENTIDADE", "CO_DOCUMENTO")
_RESPONSIBLE_COLUMNS = (
    "ID_RESPONSAVEL",
    "NO_RESPONSAVEL",
    "CO_DOCUMENTO",
    "IC_ESTRANGEIRO",
    "CO_TELEFONE",
    "ED_EMAIL",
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
MAX_ENTITY_RESULTS = 10
MAX_RESPONSIBLE_RESULTS = 10


class TaggingHandler(LabelArtReader):
    """Lê e grava testes de etiquetagem, entidades e dimensões no SC_EVENTOS.

    Args:
        None.

    Returns:
        TaggingHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

    def list_profiles(self) -> list[DbRow]:
        """Lista os perfis de entidade (pessoa física, jurídica, estrangeira...).

        Args:
            None.

        Returns:
            list[DbRow]: `CO_PERFIL` e `DE_PERFIL` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_PERFIL_ENTIDADE",
            columns=("CO_PERFIL", "DE_PERFIL"),
            order_by=(("DE_PERFIL", "ASC"),),
        )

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

    def list_application_types(self) -> list[DbRow]:
        """Lista os tipos de aplicação de uma emissão, com a faixa quando houver.

        Args:
            None.

        Returns:
            list[DbRow]: `ID_TIPO_APLICACAO`, `DE_TIPO_APLICACAO`,
                `VR_FREQ_INICIAL_MHZ` e `VR_FREQ_FINAL_MHZ` (ambas None sem
                faixa) em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_TIPO_APLICACAO",
            columns=(
                "ID_TIPO_APLICACAO",
                "DE_TIPO_APLICACAO",
                "VR_FREQ_INICIAL_MHZ",
                "VR_FREQ_FINAL_MHZ",
            ),
            order_by=(("DE_TIPO_APLICACAO", "ASC"),),
        )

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
            term (str): Texto digitado. Com algum dígito, procura também pelo
                começo do documento, ignorando pontos, traços, barras e espaços.

        Returns:
            list[DbRow]: Até MAX_ENTITY_RESULTS entidades em ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._find_by_name_or_document(
            "TB_ENTIDADE",
            ("ID_ENTIDADE", "NO_ENTIDADE"),
            _ENTITY_COLUMNS,
            term,
            MAX_ENTITY_RESULTS,
        )

    def get_entity(self, entity_id: int) -> DbRow | None:
        """Lê uma entidade.

        Args:
            entity_id (int): Identificador da entidade.

        Returns:
            DbRow | None: Perfil, nome e documento da entidade, ou None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_ENTIDADE", {"ID_ENTIDADE": entity_id}, columns=_ENTITY_COLUMNS
        )

    def get_entity_by_document(self, profile: str, document: str) -> DbRow | None:
        """Localiza a entidade do mesmo perfil que já usa um documento.

        Args:
            profile (str): CO_PERFIL da entidade nova.
            document (str): Documento normalizado.

        Returns:
            DbRow | None: A entidade encontrada, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_ENTIDADE",
            {"CO_PERFIL": profile, "CO_DOCUMENTO": document},
            columns=_ENTITY_COLUMNS,
        )

    # --- Responsáveis ---

    def list_responsibles(self, event_id: int, entity_id: int) -> list[DbRow]:
        """Lista quem representa a entidade no evento.

        Args:
            event_id (int): Evento.
            entity_id (int): Entidade.

        Returns:
            list[DbRow]: Colunas de TB_RESPONSAVEL em ordem de nome. Vazia se a
                entidade ainda não tiver responsável no evento.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            links = self._select_batch(
                Responsible.LINK_TABLE,
                {"ID_EVENTO": event_id, "ID_ENTIDADE": entity_id},
                columns=("ID_RESPONSAVEL",),
            )
            ids = [cast(int, row["ID_RESPONSAVEL"]) for row in links]
            return self._select_batch(
                Responsible.TABLE,
                {"ID_RESPONSAVEL__in": ids},
                columns=_RESPONSIBLE_COLUMNS,
                order_by=(("NO_RESPONSAVEL", "ASC"), ("ID_RESPONSAVEL", "ASC")),
            )

    def find_responsibles(self, term: str) -> list[DbRow]:
        """Procura pessoas pelo nome ou pelo começo do documento.

        Args:
            term (str): Texto digitado. Com algum dígito, procura também pelo
                começo do CPF ou passaporte, ignorando pontos, traços e espaços.

        Returns:
            list[DbRow]: Até MAX_RESPONSIBLE_RESULTS pessoas em ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._find_by_name_or_document(
            Responsible.TABLE,
            ("ID_RESPONSAVEL", "NO_RESPONSAVEL"),
            _RESPONSIBLE_COLUMNS,
            term,
            MAX_RESPONSIBLE_RESULTS,
        )

    def _find_by_name_or_document(
        self,
        table: str,
        keys: tuple[str, str],
        columns: tuple[str, ...],
        term: str,
        limit: int,
    ) -> list[DbRow]:
        """Procura pelo nome ou pelo começo de CO_DOCUMENTO.

        Primeiro os nomes que contêm o texto; depois, se ele tiver algum
        dígito, os documentos que começam por ele, ignorando pontos, traços,
        barras e espaços.

        Args:
            table (str): TB_ENTIDADE ou TB_RESPONSAVEL.
            keys (tuple[str, str]): Colunas do ID e do nome.
            columns (tuple[str, ...]): Colunas lidas.
            term (str): Texto digitado.
            limit (int): Máximo de linhas devolvidas.

        Returns:
            list[DbRow]: Linhas em ordem de nome, sem repetição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        id_column, name_column = keys
        options = {
            "columns": columns,
            "order_by": ((name_column, "ASC"), (id_column, "ASC")),
            "limit": limit,
        }
        pattern = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._unit_of_work():
            found = self._select_batch(
                table, {f"{name_column}__ilike": f"%{pattern}%"}, **options
            )
            document = re.sub(r"[.\-/\s]", "", pattern)
            if re.search(r"\d", document):
                by_document = self._select_batch(
                    table, {"CO_DOCUMENTO__ilike": f"{document}%"}, **options
                )
                known = {row[id_column] for row in found}
                found += [row for row in by_document if row[id_column] not in known]
        return found[:limit]

    def get_responsible(self, responsible_id: int) -> DbRow | None:
        """Lê um responsável.

        Args:
            responsible_id (int): Identificador do responsável.

        Returns:
            DbRow | None: Colunas de TB_RESPONSAVEL, ou None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Responsible.TABLE,
            {"ID_RESPONSAVEL": responsible_id},
            columns=_RESPONSIBLE_COLUMNS,
        )

    def get_responsible_by_document(self, document: str) -> DbRow | None:
        """Localiza a pessoa que já usa um CPF.

        Documento estrangeiro não é procurado: não tem formato garantido.

        Args:
            document (str): CPF só com dígitos.

        Returns:
            DbRow | None: O responsável encontrado, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Responsible.TABLE,
            {"CO_DOCUMENTO": document, "IC_ESTRANGEIRO": 0},
            columns=_RESPONSIBLE_COLUMNS,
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
        table = TaggingFrequency.TABLE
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
                TaggingFrequency.TABLE,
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

    def insert_test(self, record: TaggingRecord) -> tuple[int, int]:
        """Grava o teste, a entidade nova, os responsáveis e as tabelas anexas.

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
            entity_id = cast(int, columns["ID_ENTIDADE"])
            self._link_responsibles(record.test.event_id, entity_id, record)
            self._insert_children(test_id, record)
        return test_id, entity_id

    def update_test(self, test_id: int, record: TaggingRecord) -> bool:
        """Atualiza o teste e substitui o conteúdo das tabelas anexas.

        O evento e o DH_CRIACAO originais são mantidos. Responsáveis novos são
        vinculados; os vínculos existentes ficam, porque valem para os outros
        testes da entidade no evento.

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
            columns = self._test_columns(record)
            if not self._update_row(TaggingTest.TABLE, columns, where):
                return False
            self._link_responsibles(
                record.test.event_id, cast(int, columns["ID_ENTIDADE"]), record
            )
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            if record.removed_attachment_ids:
                self._delete_batch(
                    TaggingAttachment.TABLE,
                    {
                        **where,
                        "ID_TESTE_ETIQUETAGEM_ANEXO__in": list(
                            record.removed_attachment_ids
                        ),
                    },
                )
            self._insert_children(test_id, record)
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

    def _test_columns(self, record: TaggingRecord) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM, criando a entidade se preciso.

        Args:
            record (TaggingRecord): Teste validado.

        Returns:
            dict[str, object]: Colunas editáveis do teste.
        """
        return record.test.columns(self._resolve_entity(record))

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

    def _link_responsibles(
        self, event_id: int, entity_id: int, record: TaggingRecord
    ) -> None:
        """Grava os responsáveis e vincula todos à entidade no evento.

        Vínculos que já existem não são repetidos.

        Args:
            event_id (int): Evento do teste.
            entity_id (int): Entidade do teste.
            record (TaggingRecord): Teste com `responsibles`.

        Returns:
            None.

        Raises:
            RuntimeError: Se o insert de um responsável não devolver o identificador.
        """
        ids = [self._save_responsible(person) for person in record.responsibles]

        where = {"ID_EVENTO": event_id, "ID_ENTIDADE": entity_id}
        linked = {
            row["ID_RESPONSAVEL"]
            for row in self._select_batch(
                Responsible.LINK_TABLE, where, columns=("ID_RESPONSAVEL",)
            )
        }
        new_ids = list(dict.fromkeys(item for item in ids if item not in linked))
        self._insert_batch(
            Responsible.LINK_TABLE,
            [{**where, "ID_RESPONSAVEL": item} for item in new_ids],
        )

    def _save_responsible(self, person: Responsible) -> int:
        """Atualiza a pessoa já cadastrada ou grava a nova.

        A pessoa sem `id` cujo CPF já está cadastrado é a mesma pessoa: não é
        duplicada. Em ambos os casos, nome, telefone e e-mail recebidos
        substituem os gravados (campo vazio apaga o valor); o documento não
        muda.

        Args:
            person (Responsible): Responsável validado.

        Returns:
            int: ID_RESPONSAVEL da pessoa.

        Raises:
            RuntimeError: Se o insert não devolver o identificador.
        """
        person_id = person.id
        if person_id is None and person.document and not person.foreign:
            found = self.get_responsible_by_document(person.document)
            person_id = cast(int, found["ID_RESPONSAVEL"]) if found else None
        if person_id is not None:
            self._update_row(
                Responsible.TABLE,
                {
                    "NO_RESPONSAVEL": person.name,
                    "CO_TELEFONE": person.phone,
                    "ED_EMAIL": person.email,
                },
                {"ID_RESPONSAVEL": person_id},
            )
            return person_id
        row = self._insert_row(
            Responsible.TABLE, person.columns(), returning=("ID_RESPONSAVEL",)
        )
        if row is None:
            raise RuntimeError(
                "A inserção do responsável não retornou seu identificador."
            )
        return cast(int, row["ID_RESPONSAVEL"])

    def _insert_children(self, test_id: int, record: TaggingRecord) -> None:
        """Grava frequências, etiquetas, fiscais e anexos novos do teste.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            record (TaggingRecord): Teste validado.

        Returns:
            None.
        """
        self._insert_batch(
            TaggingFrequency.TABLE,
            [
                item.columns(test_id, record.test.event_id)
                for item in record.frequencies
            ],
        )
        self._insert_batch(
            TaggingLabel.TABLE, [item.columns(test_id) for item in record.labels]
        )
        self._insert_batch(
            TaggingFiscal.TABLE, [item.columns(test_id) for item in record.fiscais]
        )
        self._insert_batch(
            TaggingAttachment.TABLE,
            [item.columns(test_id) for item in record.attachments],
        )
