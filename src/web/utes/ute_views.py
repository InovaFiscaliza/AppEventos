"""Dados das telas de UTE: formulário, consulta e comparação com emissões."""

import logging
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.utes.act_reader import ActReading
from src.modules.utes.models import EVENT_SCOPE, GROUP_SCOPE, UteFormData
from src.modules.utes.ute_handler import UteHandler
from src.modules.utes.ute_matching import AuthorizedFrequency, find_authorized
from src.web.common.record_form import TIMEZONE, as_number, entity_json

logger = logging.getLogger(__name__)

# --- Coleta ---


def ute_form_data(event_id: int, entity_id: int | None = None) -> dict | None:
    """Coleta: lê do banco o que o formulário de UTE exibe.

    Args:
        event_id (int): Evento de trabalho.
        entity_id (int | None): Entidade já escolhida no formulário.

    Returns:
        dict | None: `event` (linha do evento), `group_name` (nome do grupo de
            eventos, ou None), `options` (`profiles`, os perfis de entidade) e
            `entity` (linha de TB_ENTIDADE, ou None); None se o banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
            group_id = event["ID_GRUPO_EVENTO"] if event else None
            group = events.get_event_group(group_id) if group_id else None
        if event is None:
            return None
        with closing(UteHandler()) as utes:
            return {
                "event": event,
                "group_name": group.name if group else None,
                "options": {"profiles": utes.list_profiles()},
                "entity": utes.get_entity(entity_id) if entity_id else None,
            }
    except Error:
        logger.exception("Falha ao carregar o formulário de UTE.")
        return None


def event_utes(event_id: int) -> list[DbRow] | None:
    """Coleta: lê as UTEs que valem no evento, inclusive as do grupo dele.

    Args:
        event_id (int): Evento de trabalho.

    Returns:
        list[DbRow] | None: Linhas de UteHandler.list_utes; None se o banco falhar.
    """
    try:
        with closing(UteHandler()) as handler:
            return handler.list_utes(event_id)
    except Error:
        logger.exception("Falha ao listar as UTEs.")
        return None


def ute_records(ute_id: int, event_id: int) -> dict[str, object] | None:
    """Coleta: lê os registros que indicam uma UTE.

    Args:
        ute_id (int): ID_UTE.
        event_id (int): Evento de trabalho, o único cujos registros são abertos.

    Returns:
        dict[str, object] | None: `tests` e `emissions` (IDs, do evento), `others`
            (quantos há em outros eventos do grupo) e `total`; None se o banco
            falhar.
    """
    try:
        with closing(UteHandler()) as handler:
            tests, emissions = handler.list_ute_records(ute_id)
    except Error:
        logger.exception("Falha ao ler os registros da UTE.")
        return None
    own_tests = [
        row["ID_TESTE_ETIQUETAGEM"] for row in tests if row["ID_EVENTO"] == event_id
    ]
    own_emissions = [
        row["ID_EMISSAO_SUSPEITA"] for row in emissions if row["ID_EVENTO"] == event_id
    ]
    total = len(tests) + len(emissions)
    return {
        "tests": own_tests,
        "emissions": own_emissions,
        "others": total - len(own_tests) - len(own_emissions),
        "total": total,
    }


# --- Formulário ---


def ute_options(utes: list[DbRow]) -> list[dict[str, str]]:
    """Manipulação: prepara a escolha da UTE no teste e na emissão suspeita.

    Args:
        utes (list[DbRow]): UTEs do evento (UteHandler.list_utes).

    Returns:
        list[dict[str, str]]: `id`; `label`, como "Ato 665/2026 · Vtx Digital"; e
            `detail`, como "Vtx Digital · 28/01/2026 a 25/02/2026".
    """
    return [
        {
            "id": str(row["ID_UTE"]),
            "label": f"{ute_code(row)} · {row['NO_ENTIDADE']}",
            "detail": f"{row['NO_ENTIDADE']} · "
            f"{row['DT_INICIO']:%d/%m/%Y} a {row['DT_FIM']:%d/%m/%Y}",
        }
        for row in utes
    ]


def ute_form_values(ute: DbRow) -> UteFormData:
    """Converte a UTE gravada nos valores do formulário.

    Args:
        ute (DbRow): Linha de UteHandler.list_utes.

    Returns:
        UteFormData: Valores no formato que o formulário envia.
    """
    stations = ute["ESTACOES"]
    return UteFormData(
        act_url=ute["ED_ATO"] or "",
        act_number=str(ute["NU_ATO"] or ""),
        act_date=ute["DT_ATO"].isoformat() if ute["DT_ATO"] else "",
        process_code=ute["CO_PROCESSO"] or "",
        sei_document_code=ute["CO_DOCUMENTO_SEI"] or "",
        start_date=ute["DT_INICIO"].isoformat(),
        end_date=ute["DT_FIM"].isoformat(),
        notes=ute["TX_OBSERVACAO"] or "",
        scope=EVENT_SCOPE if ute["ID_GRUPO_EVENTO"] is None else GROUP_SCOPE,
        entity_id=str(ute["ID_ENTIDADE"]),
        station_numbers=[str(row["NU_ESTACAO"]) for row in stations],
        station_locations=[row["DE_LOCAL"] or "" for row in stations],
        station_municipalities=[row["MUNICIPIO"] or "" for row in stations],
        station_latitudes=[_point_text(row["VR_LATITUDE"]) for row in stations],
        station_longitudes=[_point_text(row["VR_LONGITUDE"]) for row in stations],
        station_frequencies=[
            "\n".join(
                f"{number_text(item['VR_FREQUENCIA_MHZ'])} / "
                f"{number_text(item['VR_BW_KHZ'])}"
                for item in row["FREQUENCIAS"]
            )
            for row in stations
        ],
    )


def _point_text(value: Decimal | None) -> str:
    """Escreve uma coordenada opcional para o campo numérico.

    Args:
        value (Decimal | None): Coordenada gravada.

    Returns:
        str: Número com ponto decimal, ou vazio.
    """
    return "" if value is None else as_number(value)


def new_ute_values() -> UteFormData:
    """Manipulação: formulário vazio, com a primeira estação aberta.

    Args:
        None.

    Returns:
        UteFormData: Uma estação de número 1, sem dados.
    """
    return UteFormData(
        station_numbers=["1"],
        station_locations=[""],
        station_municipalities=[""],
        station_latitudes=[""],
        station_longitudes=[""],
        station_frequencies=[""],
    )


def ute_form_context(
    form: dict | None,
    data: UteFormData,
    can_use_group: bool,
    reading: ActReading | None = None,
) -> dict:
    """Manipulação: prepara o formulário de UTE para o template.

    Args:
        form (dict | None): Resultado de ute_form_data.
        data (UteFormData): Valores a exibir.
        can_use_group (bool): Se o usuário pode cadastrar para o grupo.
        reading (ActReading | None): Leitura do ato, quando os valores vieram dele.

    Returns:
        dict: Chaves de ute_form_data, com `entity` no formato de entity_json,
            `form`, `stations` (uma linha por estação, com `frequencies` em
            pares de textos MHz e kHz), `can_use_group` e `reading`; só
            `form_unavailable` se o banco tiver falhado.
    """
    if form is None:
        return {"form_unavailable": True}
    names = ("number", "location", "municipality", "latitude", "longitude")
    rows = zip(
        data.station_numbers,
        data.station_locations,
        data.station_municipalities,
        data.station_latitudes,
        data.station_longitudes,
        data.station_frequencies,
    )
    return {
        **form,
        "entity": entity_json(form["entity"]) if form["entity"] else None,
        "form": data,
        "stations": [
            {**dict(zip(names, row)), "frequencies": frequency_pairs(row[-1])}
            for row in rows
        ],
        "can_use_group": can_use_group and form["group_name"] is not None,
        "reading": reading,
    }


def frequency_pairs(lines: str) -> list[tuple[str, str]]:
    """Manipulação: separa as frequências de uma estação para a tabela.

    Args:
        lines (str): Campo `station_frequencies`: "467,15 / 12,5" por linha.

    Returns:
        list[tuple[str, str]]: MHz e kHz de cada linha, como foram enviados.
    """
    pairs = (line.partition("/") for line in lines.splitlines() if line.strip())
    return [(mhz.strip(), khz.strip()) for mhz, _, khz in pairs]


# --- Consulta ---


def ute_items(rows: list[DbRow], today: date | None = None) -> list[dict[str, object]]:
    """Manipulação: prepara as UTEs para os cartões e para o detalhe.

    Args:
        rows (list[DbRow]): Linhas de UteHandler.list_utes.
        today (date | None): Dia de referência da situação; hoje, em Brasília.

    Returns:
        list[dict[str, object]]: Cada UTE com `title` (ver ute_code), `status`,
            `status_class`, `is_group` (vale para o grupo), `frequency_count`,
            `created_at`, `stations` (ver _station_item) e `place`, o local comum
            a todas as estações, ou vazio se ele mudar entre elas.
    """
    today = today or datetime.now(TIMEZONE).date()
    return [_ute_item(row, today) for row in rows]


def _ute_item(row: DbRow, today: date) -> dict[str, object]:
    """Prepara uma UTE para o cartão e para o detalhe.

    Args:
        row (DbRow): Linha de UteHandler.list_utes.
        today (date): Dia de referência da situação.

    Returns:
        dict[str, object]: A UTE com as chaves descritas em ute_items.
    """
    stations = [_station_item(station) for station in row["ESTACOES"]]
    places = {station["place"] for station in stations}
    return {
        **row,
        "title": ute_code(row),
        **_status(row, today),
        "is_group": row["ID_GRUPO_EVENTO"] is not None,
        "frequency_count": sum(len(item["FREQUENCIAS"]) for item in row["ESTACOES"]),
        "created_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
        "stations": stations,
        "place": places.pop() if len(places) == 1 else "",
    }


def _station_item(station: DbRow) -> dict[str, object]:
    """Prepara uma estação para o detalhe da UTE.

    Args:
        station (DbRow): Estação de UteHandler.list_utes, com `FREQUENCIAS`.

    Returns:
        dict[str, object]: A estação com `frequencies` (`mhz`, `khz` e `range`, a
            faixa autorizada), `first` e `last` (a menor e a maior frequência)
            e `place` (o endereço com as coordenadas), tudo em texto.
    """
    address = " · ".join(filter(None, (station["DE_LOCAL"], station["MUNICIPIO"])))
    address = address or "Local não informado"
    point = (
        ""
        if station["VR_LATITUDE"] is None
        else f" ({station['VR_LATITUDE']}, {station['VR_LONGITUDE']})"
    )
    measures = [
        (item["VR_FREQUENCIA_MHZ"], item["VR_BW_KHZ"])
        for item in station["FREQUENCIAS"]
    ]
    centers = [mhz for mhz, _ in measures]
    return {
        **station,
        "frequencies": [
            {
                "mhz": aligned_text(mhz),
                "khz": number_text(khz),
                "range": f"{aligned_text(mhz - khz / 2000)} a "
                f"{aligned_text(mhz + khz / 2000)}",
            }
            for mhz, khz in measures
        ],
        "first": aligned_text(min(centers)) if centers else "—",
        "last": aligned_text(max(centers)) if centers else "—",
        "place": f"{address}{point}",
    }


def ute_code(row: DbRow) -> str:
    """Nome curto da UTE nas telas.

    Args:
        row (DbRow): Linha de TB_UTE.

    Returns:
        str: "Ato 665/2026" ou, sem o ato, "UTE 12".
    """
    if row["NU_ATO"] is None:
        return f"UTE {row['ID_UTE']}"
    return f"Ato {row['NU_ATO']}/{row['DT_ATO'].year}"


def _status(row: DbRow, today: date) -> dict[str, str]:
    """Situação da UTE no dia, com a classe do selo (as cores de query-<n>.css).

    Args:
        row (DbRow): Linha de TB_UTE.
        today (date): Dia de referência.

    Returns:
        dict[str, str]: `status` e `status_class`.
    """
    if today < row["DT_INICIO"]:
        return {"status": "A iniciar", "status_class": "previsto"}
    if today > row["DT_FIM"]:
        return {"status": "Encerrada", "status_class": "encerrado"}
    return {"status": "Vigente", "status_class": "andamento"}


# --- Comparação ---


def ute_frequencies(utes: list[DbRow]) -> list[dict[str, str]]:
    """Manipulação: lista as frequências autorizadas, para o aviso do formulário.

    A tela compara a faixa de cada emissão digitada com a destas. A frequência
    repetida em várias estações da mesma UTE entra uma vez.

    Args:
        utes (list[DbRow]): UTEs do evento (UteHandler.list_utes).

    Returns:
        list[dict[str, str]]: `ute_id`, `entity`, `frequency` (MHz) e
            `bandwidth` (kHz), com os números em texto para não perder casas.
    """
    found = {
        (
            str(row["ID_UTE"]),
            row["NO_ENTIDADE"],
            as_number(item["VR_FREQUENCIA_MHZ"]),
            as_number(item["VR_BW_KHZ"]),
        ): None
        for row in utes
        for station in row["ESTACOES"]
        for item in station["FREQUENCIAS"]
    }
    return [
        dict(zip(("ute_id", "entity", "frequency", "bandwidth"), item, strict=True))
        for item in found
    ]


def authorized_items(
    matches: list[AuthorizedFrequency], searched: str = ""
) -> list[dict[str, object]]:
    """Manipulação: prepara as frequências autorizadas para a tabela.

    Args:
        matches (list[AuthorizedFrequency]): Resultado de find_authorized.
        searched (str): Frequência medida, quando a tabela junta várias.

    Returns:
        list[dict[str, object]]: Cada linha com `ute_id`, `title`, `entity`,
            `mhz`, `khz`, `start`, `end`, `place`, `searched` e `remarks`
            (o que diverge da emissão, em texto).
    """
    return [
        {
            "ute_id": item.ute["ID_UTE"],
            "title": ute_code(item.ute),
            "entity": item.ute["NO_ENTIDADE"],
            "mhz": number_text(item.frequency_mhz),
            "khz": number_text(item.bandwidth_khz),
            "start": item.ute["DT_INICIO"],
            "end": item.ute["DT_FIM"],
            "place": " · ".join(
                filter(None, (item.station["DE_LOCAL"], item.station["MUNICIPIO"]))
            ),
            "searched": searched,
            "remarks": [
                text
                for text, applies in (
                    ("Fora do período", item.is_in_period is False),
                    ("Outro município", item.is_same_municipality is False),
                )
                if applies
            ],
        }
        for item in matches
    ]


def ute_comparison(
    record: DbRow,
    utes: list[DbRow],
    measured_at: datetime,
    municipality_code: int | None,
) -> dict[str, object]:
    """Manipulação: compara as frequências de um registro com as autorizadas.

    Serve ao teste de etiquetagem e à emissão suspeita. É só informação: quem
    decide se o uso é regular é o fiscal.

    Args:
        record (DbRow): Registro com `ID_UTE` (a indicada, ou None) e
            `FREQUENCIAS`.
        utes (list[DbRow]): UTEs do evento (UteHandler.list_utes).
        measured_at (datetime): Quando as frequências foram medidas.
        municipality_code (int | None): CO_MUNICIPIO_IBGE do local; None se o
            evento não informa.

    Returns:
        dict[str, object]: `authorizations` (linhas de authorized_items, na ordem
            das frequências, com `is_indicated`), `indicated` (nome da UTE
            indicada, ou None) e `uncovered` (frequências que a indicada não
            autoriza, em texto).
    """
    day = measured_at.astimezone(TIMEZONE).date()
    ute_id = record["ID_UTE"]
    authorizations = [
        {**item, "is_indicated": item["ute_id"] == ute_id}
        for row in record["FREQUENCIAS"]
        for item in authorized_items(
            find_authorized(
                utes,
                row["VR_FREQUENCIA_MHZ"],
                row["VR_BW_KHZ"],
                day,
                municipality_code,
            ),
            number_text(row["VR_FREQUENCIA_MHZ"]),
        )
    ]
    indicated = next((row for row in utes if row["ID_UTE"] == ute_id), None)
    covered = {item["searched"] for item in authorizations if item["is_indicated"]}
    measured = [number_text(row["VR_FREQUENCIA_MHZ"]) for row in record["FREQUENCIAS"]]
    return {
        "authorizations": authorizations,
        "indicated": ute_code(indicated) if indicated else None,
        "uncovered": [text for text in measured if text not in covered]
        if indicated
        else [],
    }


def number_text(value: Decimal) -> str:
    """Escreve uma medida com vírgula decimal e sem zeros à direita.

    Args:
        value (Decimal): Medida lida do banco.

    Returns:
        str: Número como "467,15".
    """
    return as_number(value).replace(".", ",")


def aligned_text(value: Decimal) -> str:
    """Escreve MHz com ao menos três casas, para alinhar a coluna da tabela.

    Args:
        value (Decimal): Frequência em MHz.

    Returns:
        str: Número como "504,000"; mais casas só se a medida as tiver.
    """
    whole, _, decimals = number_text(value).partition(",")
    return f"{whole},{decimals:0<3}"
