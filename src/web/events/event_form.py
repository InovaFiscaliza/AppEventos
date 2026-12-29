"""Dados do formulário de evento, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing
from decimal import Decimal
from posixpath import dirname, relpath

from fastapi import Request
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventFormData
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler

logger = logging.getLogger(__name__)


def event_form_data(*, with_batches: bool = False) -> dict | None:
    """Coleta: lê do banco o que o formulário de evento exibe.

    Não decide o que fazer se o banco falhar: quem chama recebe None e
    escolhe a resposta.

    Args:
        with_batches (bool): Lê também as etiquetas dos grupos que aguardam um
            evento, oferecidas a quem pode escolher as do evento.

    Returns:
        dict | None: `fiscais` (para responsável e equipe), `event_groups`
            (grupos que o evento pode integrar) e `waiting_batches`; None se o
            banco falhar.
    """
    try:
        with (
            closing(FiscalHandler()) as fiscais,
            closing(EventHandler()) as events,
            closing(LabelBatchHandler()) as batches,
        ):
            return {
                "fiscais": fiscais.list_fiscais_for_event(),
                "event_groups": events.list_event_groups(),
                "waiting_batches": (
                    batches.list_waiting_batches() if with_batches else []
                ),
            }
    except Error:
        logger.exception("Falha ao carregar os dados do formulário de evento.")
        return None


def event_form_context(request: Request, form: dict | None) -> dict:
    """Manipulação: prepara para o template os dados de event_form_data.

    Args:
        request (Request): Requisição da rota, para calcular os endereços
            relativos de consulta.
        form (dict | None): Resultado de event_form_data; None exibe o
            formulário sem fiscais.

    Returns:
        dict: `fiscais`, `event_groups`, `waiting_batches`,
            `municipality_lookup_url` e `action_lookup_url`.
    """
    # O navegador resolve o caminho relativo mesmo quando o proxy remove
    # o prefixo público antes de encaminhar a requisição ao FastAPI.
    origin = dirname(request.scope["route"].path)
    url_path_for = request.app.url_path_for
    return {
        "fiscais": form["fiscais"] if form else [],
        "event_groups": form["event_groups"] if form else [],
        "waiting_batches": form["waiting_batches"] if form else [],
        "municipality_lookup_url": relpath(
            url_path_for("lookup_municipality"), start=origin
        ),
        "action_lookup_url": relpath(
            url_path_for("lookup_inspection_action"), start=origin
        ),
    }


def event_form_fields(event: DbRow) -> dict[str, object]:
    """Converte o evento gravado nos valores dos campos do formulário.

    A ação de inspeção e seu comprovante vêm de saved_action.

    Args:
        event (DbRow): Evento lido por EventHandler.get_event.

    Returns:
        dict[str, object]: Valores dos campos. Colunas nulas viram texto vazio.
    """
    return {
        "event_id": event["ID_EVENTO"],
        "name": _as_text(event["NO_EVENTO"]),
        "start_date": _as_text(event["DT_INICIO"]),
        "end_date": _as_text(event["DT_FIM"]),
        "latitude": _as_text(event["VR_LATITUDE"]),
        "longitude": _as_text(event["VR_LONGITUDE"]),
        "municipality": event["MUNICIPIO"],
        "responsible_fiscal_id": _as_text(event["ID_FISCAL_RESPONSAVEL"]),
        "has_labeling_test": _as_text(event["IC_TESTE_ETIQUETAGEM"]),
        "in_group": "0" if event["ID_GRUPO_EVENTO"] is None else "1",
        "event_group_id": _as_text(event["ID_GRUPO_EVENTO"]),
        "notes": _as_text(event["TX_OBSERVACAO"]),
        "fiscal_ids": [str(fiscal) for fiscal in event["EQUIPE"]],
        "inspection_action_code": _as_text(event["CO_ACAO_INSPECAO"]),
    }


def saved_action(event: DbRow, fiscal_id: int) -> dict[str, str]:
    """Apresenta a ação gravada no evento como já verificada.

    Args:
        event (DbRow): Evento gravado.
        fiscal_id (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            evento não tem ação.
    """
    code = event["CO_ACAO_INSPECAO"]
    if code is None:
        return {"action_receipt": "", "action_text": ""}
    text = str(event["TX_ACAO_INSPECAO"] or code)
    return {
        "action_receipt": ActionReceipt().issue(int(code), text, fiscal_id),
        "action_text": text,
    }


def recover_action(data: EventFormData, fiscal_id: int) -> dict[str, str]:
    """Recupera a ação já consultada para reapresentá-la no formulário.

    Args:
        data (EventFormData): Campos enviados pelo formulário.
        fiscal_id (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            comprovante não corresponde ao código.
    """
    code = EventRegistration.parse_action_code(data.inspection_action_code)
    text = ActionReceipt().read(data.action_receipt, code, fiscal_id) if code else None
    return {
        "action_receipt": data.action_receipt if text else "",
        "action_text": text or "",
    }


def _as_text(value: object) -> str:
    """Converte o valor de uma coluna no texto exibido pelo campo.

    Args:
        value (object): Valor lido do banco.

    Returns:
        str: Texto do campo; vazio quando o valor é nulo.
    """
    if value is None:
        return ""
    # str() usa notação científica em decimais pequenos, como 0E-6.
    if isinstance(value, Decimal):
        return f"{value:f}"
    return str(value)
