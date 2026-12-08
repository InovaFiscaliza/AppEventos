"""Dados do formulário de evento, comuns ao cadastro e à consulta."""

from contextlib import closing
from decimal import Decimal
from posixpath import dirname, relpath

from fastapi import Request
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventFormData
from src.modules.fiscais.fiscal_handler import FiscalHandler


def event_form_data(request: Request, *, db_unavailable: bool = False) -> dict:
    """Lê os fiscais e monta os endereços que o formulário de evento consulta.

    Args:
        request (Request): Requisição da rota que exibe o formulário.
        db_unavailable (bool): A resposta já relata falha do banco (503); se a
            lista de fiscais também falhar, segue com a lista vazia.

    Returns:
        dict: `fiscais` (para responsável e equipe), `municipality_lookup_url`
            e `action_lookup_url`.

    Raises:
        psycopg.Error: Se a lista de fiscais falhar sem `db_unavailable`.
    """
    try:
        with closing(FiscalHandler()) as handler:
            fiscais = handler.list_fiscais_for_event()
    except Error:
        if not db_unavailable:
            raise
        fiscais = []

    # O navegador resolve o caminho relativo mesmo quando o proxy remove
    # o prefixo público antes de encaminhar a requisição ao FastAPI.
    origin = dirname(request.scope["route"].path)
    url_path_for = request.app.url_path_for
    return {
        "fiscais": fiscais,
        "municipality_lookup_url": relpath(
            url_path_for("lookup_municipality"), start=origin
        ),
        "action_lookup_url": relpath(
            url_path_for("lookup_inspection_action"), start=origin
        ),
    }


def event_form_fields(event: DbRow, fiscal_id: int) -> dict[str, object]:
    """Converte o evento gravado nos valores dos campos do formulário.

    Args:
        event (DbRow): Evento lido por EventHandler.get_event.
        fiscal_id (int): Fiscal da sessão.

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
        "labeling_test": _as_text(event["IC_TESTE_ETIQUETAGEM"]),
        "notes": _as_text(event["TX_OBSERVACAO"]),
        "fiscal_ids": [str(fiscal) for fiscal in event["EQUIPE"]],
        "action_code": _as_text(event["CO_ACAO_INSPECAO"]),
        **saved_action(event, fiscal_id),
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
    code = EventRegistration.parse_action_code(data.action_code)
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
