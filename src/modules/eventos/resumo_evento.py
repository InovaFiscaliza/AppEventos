"""Resume eventos para a lista de consulta."""

from collections.abc import Iterable
from contextlib import closing
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.infra.db_handler import DbRow
from src.modules.eventos.evento_handler import EventoHandler

_FUSO = ZoneInfo("America/Sao_Paulo")


def formatar_periodo(inicio: date | None, fim: date | None) -> str:
    """Descreve o período do evento.

    Args:
        inicio (date | None): Data de início.
        fim (date | None): Data de fim.

    Returns:
        str: Uma data, um intervalo ou "Período não informado".
    """
    datas = [f"{data:%d/%m/%Y}" for data in (inicio, fim) if data]
    # dict.fromkeys evita repetir a data de um evento de um dia.
    return " a ".join(dict.fromkeys(datas)) or "Período não informado"


def identificar_situacao(inicio: date | None, fim: date | None, hoje: date) -> str:
    """Situa o evento em relação à data atual.

    Args:
        inicio (date | None): Data de início.
        fim (date | None): Data de fim.
        hoje (date): Data de referência.

    Returns:
        str: "previsto", "andamento", "encerrado" ou vazio quando faltam datas.
    """
    if inicio and hoje < inicio:
        return "previsto"
    if fim and hoje > fim:
        return "encerrado"
    return "andamento" if inicio and fim else ""


def resumir_eventos(ids: Iterable[int]) -> list[DbRow]:
    """Lê os dados dos eventos exibidos na lista de consulta.

    Args:
        ids (Iterable[int]): Eventos que o fiscal pode consultar.

    Returns:
        list[DbRow]: ID, nome, local, período e situação, por ordem de nome.

    Raises:
        psycopg.Error: Se a consulta ao PostgreSQL falhar.
    """
    ids = list(ids)
    if not ids:
        return []
    with closing(EventoHandler()) as handler:
        eventos = handler.listar_resumos(ids)

    hoje = datetime.now(_FUSO).date()
    return [
        {
            "ID_EVENTO": evento["ID_EVENTO"],
            "NO_EVENTO": evento["NO_EVENTO"],
            "local": evento["MUNICIPIO"] or "Local não informado",
            "periodo": formatar_periodo(evento["DT_INICIO"], evento["DT_FIM"]),
            "situacao": identificar_situacao(evento["DT_INICIO"], evento["DT_FIM"], hoje),
        }
        for evento in eventos
    ]
