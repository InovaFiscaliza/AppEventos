"""Consulta a malha municipal do Ibama para localizar os municípios de um ponto.

A confirmação no cadastro local (TB_MUNICIPIO) fica no EventHandler, e
EventRegistration.identify_municipality combina as duas etapas.
"""

import json
import re
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# Endpoint de consulta espacial da camada de limites municipais do Ibama.
IBAMA_MUNICIPALITIES_URL = (
    "https://pamgia.ibama.gov.br/server/rest/services/"
    "BasesSincronizadas/lim_municipios_ibge_a/FeatureServer/0/query"
)
REQUEST_TIMEOUT = 15  # Segundos.


def find_ibge_codes(latitude: float, longitude: float) -> list[int]:
    """Localiza os códigos IBGE dos municípios que intersectam um ponto.

    Args:
        latitude (float): Latitude em graus decimais, de -90 a 90.
        longitude (float): Longitude em graus decimais, de -180 a 180.

    Returns:
        list[int]: Códigos IBGE em ordem crescente, sem duplicatas. A lista é
            vazia se nenhum polígono intersectar o ponto e pode conter mais de
            um código se o ponto cair sobre uma divisa.

    Raises:
        ValueError: Se a latitude ou a longitude estiver fora do intervalo válido.
        RuntimeError: Se a requisição falhar ou a resposta do Ibama for inválida.
    """
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Latitude ou longitude fora dos limites válidos.")

    # O ArcGIS recebe o ponto em ordem X, Y (longitude, latitude), com SRID 4326.
    params = urlencode(
        {
            "f": "json",
            "geometry": f"{longitude},{latitude}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "cd_mun",
            "returnGeometry": "false",
        }
    )

    # Identifica o aplicativo na requisição. O serviço rejeita o agente padrão do
    # urllib.
    request = Request(
        f"{IBAMA_MUNICIPALITIES_URL}?{params}",
        headers={"User-Agent": "AppEventos/1.0", "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            data = json.load(response)
    except (OSError, HTTPException, ValueError) as error:
        raise RuntimeError("Falha na consulta ao Ibama.") from error

    # O ArcGIS pode comunicar uma falha no JSON mesmo com status HTTP 200.
    if (
        not isinstance(data, dict)
        or "error" in data
        or not isinstance(data.get("features"), list)
    ):
        raise RuntimeError("Resposta inválida da consulta ao Ibama.")

    try:
        codes = [feature["attributes"]["cd_mun"] for feature in data["features"]]
    except (KeyError, TypeError) as error:
        raise RuntimeError(
            "A resposta do Ibama não contém geocódigos válidos."
        ) from error

    if any(
        not isinstance(code, str) or not re.fullmatch(r"[0-9]{7}", code)
        for code in codes
    ):
        raise RuntimeError("A resposta do Ibama não contém geocódigos válidos.")

    return sorted({int(code) for code in codes})
