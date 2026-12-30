"""Telas do teste e etiquetagem."""

from contextlib import closing
from typing import ClassVar

from src.infra.db_handler import DbRow
from src.modules.tagging.models import UTE_LICENSE, TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.modules.utes.ute_handler import UteHandler
from src.web.common.record_form import TIMEZONE, as_number, saved_values
from src.web.common.record_pages import RecordPages
from src.web.utes.ute_views import ute_comparison, ute_frequencies, ute_options


class TaggingPages(RecordPages):
    """Cadastro e consulta de testes de etiquetagem.

    Attributes:
        Os mesmos da classe base.
    """

    registration = TaggingRegistration
    form_data = TaggingFormData
    slug = "teste-e-etiquetagem"
    routes: ClassVar[dict[str, str]] = {
        "form": "registration_tagging",
        "save": "save_tagging",
        "query": "query_tagging",
        "detail": "query_tagging_detail",
        "save_changes": "save_query_tagging",
        "attachment": "query_tagging_attachment",
    }
    id_name = "test_id"
    prefix = "teste"
    new_page = "tagging/tagging_new.html"
    list_page = "tagging/tagging_list.html"
    detail_page = "tagging/tagging_detail.html"
    title = "Testes e etiquetagem"
    singular = "teste"
    plural = "testes"
    gender = "o"
    created_text = "O teste e etiquetagem foi gravado. Preencha o próximo."

    def load_options(
        self, handler: TaggingHandler, event_id: int, data: TaggingFormData
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê as listas próprias do formulário.

        Args:
            handler (TaggingHandler): Handler com a conexão em uso.
            event_id (int): Evento de trabalho.
            data (TaggingFormData): Valores do formulário.

        Returns:
            dict[str, list[DbRow]]: `licenses`, `utes`, `permissions` e
                `equipment_types`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with closing(UteHandler()) as utes:
            event_utes = utes.list_utes(event_id)
        return {
            "licenses": handler.list_licenses(),
            "utes": event_utes,
            "permissions": handler.list_permissions(),
            "equipment_types": handler.list_equipment_types(),
        }

    def load_extras(
        self, handler: TaggingHandler, event_id: int, record_id: int | None
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê os lotes e as frequências dos outros testes do evento.

        Args:
            handler (TaggingHandler): Handler com a conexão em uso.
            event_id (int): Evento de trabalho.
            record_id (int | None): Teste em consulta ou edição, fora da lista
                de frequências.

        Returns:
            dict[str, list[DbRow]]: `label_batches` e `event_frequencies`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return {
            "label_batches": handler.list_label_batches(event_id),
            "event_frequencies": handler.list_event_frequencies(event_id, record_id),
        }

    def form_context(
        self, form: dict | None, data: TaggingFormData, fiscal_id: int | None
    ) -> dict:
        """Manipulação: acrescenta UTEs, etiquetas e emissões do evento ao contexto comum.

        Args:
            form (dict | None): Resultado de load_form.
            data (TaggingFormData): Valores a exibir.
            fiscal_id (int | None): Fiscal da sessão.

        Returns:
            dict: Contexto do template, ou `form_unavailable` se o banco falhou.
        """
        context = super().form_context(form, data, fiscal_id)
        if form is None:
            return context
        utes = form["options"]["utes"]
        return {
            **context,
            "ute_options": ute_options(utes),
            "label_ranges": label_ranges(data.label_codes),
            "permission_batches": permission_batches(form["label_batches"]),
            "event_emissions": event_emissions(form["event_frequencies"]),
            "event_authorizations": ute_frequencies(utes),
        }

    def list_items(self, handler: TaggingHandler, event_id: int) -> list[DbRow]:
        """Coleta: testes do evento com os textos do cartão.

        Args:
            handler (TaggingHandler): Handler com a conexão em uso.
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Linhas de list_records com `id`, `equipment_type`,
                `date` e `is_ute_pending`, a licença UTE sem o ato indicado.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        types = {
            row["CO_TIPO_EQUIPAMENTO"]: row["DE_TIPO_EQUIPAMENTO"]
            for row in handler.list_equipment_types()
        }
        return [
            {
                **row,
                "id": row["ID_TESTE_ETIQUETAGEM"],
                "equipment_type": types.get(
                    row["CO_TIPO_EQUIPAMENTO"], row["CO_TIPO_EQUIPAMENTO"]
                ),
                "date": row["DH_CRIACAO"].astimezone(TIMEZONE),
                "is_ute_pending": row["CO_LICENCA"] == UTE_LICENSE
                and row["ID_UTE"] is None,
            }
            for row in handler.list_records(event_id)
        ]

    def form_values(self, row: DbRow) -> TaggingFormData:
        """Manipulação: converte um teste gravado nos valores do formulário.

        Os responsáveis já vinculados não entram: a tela os desenha a partir de
        `load_form`.

        Args:
            row (DbRow): Registro lido por TaggingHandler.get_record.

        Returns:
            TaggingFormData: Valores no formato que o formulário envia.
        """
        observation = tagging_observation(row)
        return TaggingFormData(
            **saved_values(row),
            location=row["DE_LOCAL"],
            equipment_type_code=row["CO_TIPO_EQUIPAMENTO"],
            equipment_type_other=str(observation.get("tpEquipamento", "")),
            equipment_quantity=str(row["QT_EQUIPAMENTO"]),
            is_equipment_approved=str(row["IC_EQUIPAMENTO_HOMOLOGADO"]),
            license_code=row["CO_LICENCA"],
            ute_id=str(row["ID_UTE"] or ""),
            permission_code=row["CO_PERMISSAO"],
            label_codes=list(row["ETIQUETAS"]),
            approval_number=str(observation.get("codHomologacao", "")),
            notes=str(observation.get("textObservacao", "")),
        )

    def reading_context(self, row: DbRow, form: dict) -> dict:
        """Manipulação: compara as frequências medidas com as autorizadas por UTE.

        Args:
            row (DbRow): Registro gravado.
            form (dict): Resultado de load_form.

        Returns:
            dict: `ute_comparison`, só com a licença UTE.
        """
        if row["CO_LICENCA"] != UTE_LICENSE:
            return {}
        utes, code = form["options"]["utes"], form["event"]["CO_MUNICIPIO_IBGE"]
        return {"ute_comparison": ute_comparison(row, utes, row["DH_CRIACAO"], code)}

    def _next_form_url(self, entity_id: int | None) -> str:
        """Endereço do próximo formulário, já com a mesma entidade.

        Args:
            entity_id (int | None): Entidade do teste gravado.

        Returns:
            str: Endereço relativo ao do envio.
        """
        return f"{self.slug}?entity_id={entity_id}"


def event_emissions(rows: list[DbRow]) -> list[dict[str, object]]:
    """Manipulação: prepara as emissões dos outros testes para a tela.

    A tela calcula a faixa ocupada por cada emissão (frequência central ±
    metade da largura) e avisa quando ela se sobrepõe a outra. O aviso não
    impede o cadastro.

    Args:
        rows (list[DbRow]): Emissões lidas por list_event_frequencies.

    Returns:
        list[dict[str, object]]: `test_id`, `frequency` (MHz) e `bandwidth`
            (kHz), com os números em texto para não perder casas. Ex.:
            {"test_id": 12, "frequency": "2400", "bandwidth": "40000"}.
    """
    return [
        {
            "test_id": row["ID_TESTE_ETIQUETAGEM"],
            "frequency": as_number(row["VR_FREQUENCIA_MHZ"]),
            "bandwidth": as_number(row["VR_BW_KHZ"]),
        }
        for row in rows
    ]


def permission_batches(batches: list[DbRow]) -> dict[str, list[list[int]]]:
    """Manipulação: agrupa a numeração dos lotes do evento por permissão.

    A tela mostra a faixa aceita para a permissão escolhida e confere as
    etiquetas antes de enviar; o servidor confere de novo ao gravar.

    Args:
        batches (list[DbRow]): Lotes lidos por list_label_batches.

    Returns:
        dict[str, list[list[int]]]: Para cada CO_PERMISSAO, os pares
            [NU_INICIAL, NU_FINAL] em ordem. Ex.: {"TODOS": [[17001, 21000]]}.
    """
    ranges: dict[str, list[list[int]]] = {}
    for row in sorted(batches, key=lambda row: row["NU_INICIAL"]):
        ranges.setdefault(str(row["CO_PERMISSAO"]), []).append(
            [int(row["NU_INICIAL"]), int(row["NU_FINAL"])]
        )
    return ranges


def label_ranges(labels: list[str]) -> list[list[str]]:
    """Manipulação: agrupa as etiquetas em sequências, como a tela as mostra.

    A tela cadastra as etiquetas por faixa (primeira + quantidade) e mostra
    cada faixa num item só. Etiquetas seguidas, com o mesmo número de dígitos,
    formam uma faixa: "00009" e "00010" sim, "9" e "00010" não.

    Args:
        labels (list[str]): Etiquetas como impressas; vazias, repetidas ou
            não numéricas são mantidas sozinhas, para o servidor recusar.

    Returns:
        list[list[str]]: Faixas em ordem numérica, cada uma com as etiquetas
            em ordem. Ex.: ["00002", "00001", "00031"] vira
            [["00001", "00002"], ["00031"]].
    """
    numeric = sorted(
        {label for label in labels if label.isdigit()},
        key=lambda label: (int(label), len(label)),
    )
    ranges: list[list[str]] = []
    for label in numeric:
        last = ranges[-1][-1] if ranges else None
        if last and len(last) == len(label) and int(last) + 1 == int(label):
            ranges[-1].append(label)
        else:
            ranges.append([label])
    return ranges + [[label] for label in labels if not label.isdigit()]


def tagging_observation(test: DbRow) -> dict:
    """Manipulação: lê TX_OBSERVACAO, um objeto JSON com as chaves preenchidas.

    Args:
        test (DbRow): Linha de TB_TESTE_ETIQUETAGEM.

    Returns:
        dict: Chaves de TaggingTest.observation; um teste antigo pode ter só uma
            string, que vira `textObservacao`.
    """
    observation = test["TX_OBSERVACAO"] or {}
    if isinstance(observation, str):
        return {"textObservacao": observation}
    return observation
