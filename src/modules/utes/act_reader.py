"""Lê o ato de UTE publicado no SEI e preenche o formulário de cadastro.

O formato do ato não é garantido: a leitura nunca grava, só propõe valores
que uma pessoa confere e aprova. O que não for encontrado fica vazio e vira
um aviso, em vez de um valor adivinhado.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from src.modules.utes.models import UteError, UteFormData

_MONTHS = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
_LONG_DATE = r"(\d{1,2})º? de (\w+) de (\d{4})"
_ACT = re.compile(rf"\bAto n[º°o.]+ ?([\d.]+), de {_LONG_DATE}", re.IGNORECASE)
_ENTITY = re.compile(
    r"\bAutorizar (.+?), (CNPJ|CPF)(?:/MF)? n[º°o.]+ ?([\dA-Z./-]+)", re.IGNORECASE
)
_PERIOD = re.compile(rf"\bPeríodo: ?{_LONG_DATE} a {_LONG_DATE}", re.IGNORECASE)
_PROCESS = re.compile(r"\bprocesso n[º°o.]+ ?(\d[\d./-]+\d)", re.IGNORECASE)
_SEI_DOCUMENT = re.compile(r"\bSEI n[º°o.]+ ?(\d+)", re.IGNORECASE)
# "a) Estação 1 : Rua X, 10 - Rio de Janeiro/RJ - Coord.: Lat.22S544100 / Long.43W114800"
# O endereço também pode ter " - ": o município é o que vem depois do último.
_STATION = re.compile(
    r"\bEstação (\d+) ?: ?(.+) - ([^/]+)/([A-Z]{2}) - "
    r"Coord\.: ?Lat\. ?(\S+) ?/ ?Long\. ?(\S+)"
)
_STATION_START = re.compile(r"\w+\) ?Estação \d+ ?:")
# Graus, hemisfério, minutos, segundos e centésimos: 22S543789 é 22°54'37,89" S.
_COORDINATE = re.compile(r"(\d{1,3})([NSEWLO])(\d{2})(\d{2})(\d{2})")
# "467,15000 (MHz)": valor e unidade na mesma célula.
_MEASURE = re.compile(r"([\d.,]+) ?\((\w+)\)")
_MHZ = {"KHZ": Decimal("0.001"), "MHZ": Decimal(1), "GHZ": Decimal(1000)}


@dataclass(frozen=True)
class ActReading:
    """Resultado da leitura de um ato.

    Args:
        data (UteFormData): Valores propostos para o formulário.
        frequency_count (int): Frequências lidas, sem as repetidas.
        repeated_count (int): Linhas do ato que repetiam estação, frequência
            e largura, deixadas de fora.
        is_total_checked (bool): True se a soma dos valores das linhas lidas é
            igual ao total impresso no ato, sinal de que nenhuma linha faltou.
        warnings (tuple[str, ...]): O que a pessoa precisa completar ou conferir.

    Returns:
        ActReading: Leitura a conferir na tela.
    """

    data: UteFormData
    frequency_count: int
    repeated_count: int
    is_total_checked: bool
    warnings: tuple[str, ...]


class _TextExtractor(HTMLParser):
    """Converte o HTML do ato em linhas de texto.

    Um parágrafo ou uma linha de tabela vira uma linha; as células ficam
    separadas por tabulação.

    Args:
        None.

    Returns:
        _TextExtractor: Leitor a alimentar com `feed`.
    """

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._hidden = 0
        self._cells = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Abre uma linha no parágrafo e na linha da tabela; pula estilo e script."""
        if tag in ("style", "script"):
            self._hidden += 1
        elif tag == "tr":
            self._parts.append("\n")
        elif tag in ("td", "th"):
            self._cells += 1
            self._parts.append("\t")
        elif tag in ("p", "br", "div", "table"):
            # Dentro da célula, a quebra não separa a linha da tabela.
            self._parts.append(" " if self._cells else "\n")

    def handle_endtag(self, tag: str) -> None:
        """Fecha a linha ou a parte escondida."""
        if tag in ("style", "script"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in ("td", "th"):
            self._cells = max(0, self._cells - 1)
        elif tag in ("p", "tr", "div") and not self._cells:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        """Guarda o texto visível, com os espaços normalizados."""
        if not self._hidden:
            self._parts.append(re.sub(r"\s+", " ", data))

    def lines(self) -> list[str]:
        """Devolve as linhas não vazias do documento.

        Args:
            None.

        Returns:
            list[str]: Linhas com as células separadas por tabulação.
        """
        rows = "".join(self._parts).split("\n")
        cells = ([cell.strip() for cell in row.split("\t")] for row in rows)
        return [
            "\t".join(re.sub(r" +", " ", cell) for cell in row)
            for row in cells
            if any(row)
        ]


class ActReader:
    """Reconhece os dados de um ato de UTE por regras fixas.

    Args:
        None.

    Returns:
        ActReader: Leitor sem estado próprio.
    """

    def read(self, html: str) -> ActReading:
        """Lê o HTML de um ato.

        Args:
            html (str): Página do documento no SEI.

        Returns:
            ActReading: Valores propostos, conferências e avisos.

        Raises:
            UteError: Se nenhuma frequência for reconhecida.
        """
        extractor = _TextExtractor()
        extractor.feed(html)
        extractor.close()
        lines = extractor.lines()
        text = "\n".join(line.replace("\t", " ").strip() for line in lines)

        warnings: list[str] = []
        frequencies, repeated, is_total_checked = self._read_frequencies(
            lines, warnings
        )
        if not frequencies:
            raise UteError(
                "Não reconheci a tabela de frequências deste documento. Confira se o "
                "link é o do ato ou preencha o formulário."
            )
        values = self._read_header(text, warnings)
        values.update(self._read_stations(lines, frequencies, warnings))
        return ActReading(
            data=UteFormData(**values),
            frequency_count=sum(len(items) for items in frequencies.values()),
            repeated_count=repeated,
            is_total_checked=is_total_checked,
            warnings=tuple(warnings),
        )

    # --- Partes do ato ---

    def _read_header(self, text: str, warnings: list[str]) -> dict[str, object]:
        """Lê o ato, a entidade, o período e os números do SEI.

        Args:
            text (str): Texto do documento.
            warnings (list[str]): Lista que recebe um aviso por dado ausente.

        Returns:
            dict[str, object]: Campos de UteFormData encontrados.
        """
        values: dict[str, object] = {}
        act = _ACT.search(text)
        act_date = _iso_date(*act.groups()[1:]) if act else ""
        if act and act_date:
            values["act_number"] = act[1].replace(".", "")
            values["act_date"] = act_date
        else:
            warnings.append("Não encontrei o número e a data do ato.")
        entity = _ENTITY.search(text)
        if entity:
            values["entity_name"] = entity[1].strip()
            values["entity_profile_code"] = "PF" if entity[2].upper() == "CPF" else "PJ"
            values["entity_document_code"] = entity[3].rstrip(".-/")
        else:
            warnings.append("Não encontrei a entidade autorizada.")
        period = _PERIOD.search(text)
        start, end = (
            (_iso_date(*period.groups()[:3]), _iso_date(*period.groups()[3:]))
            if period
            else ("", "")
        )
        values["start_date"], values["end_date"] = start, end
        if not (start and end):
            warnings.append("Não encontrei o período autorizado.")
        for field, pattern, missing in (
            ("process_code", _PROCESS, "Não encontrei o número do processo."),
            ("sei_document_code", _SEI_DOCUMENT, "Não encontrei o número SEI."),
        ):
            found = pattern.search(text)
            if found:
                values[field] = found[1]
            else:
                warnings.append(missing)
        return values

    def _read_frequencies(
        self, lines: list[str], warnings: list[str]
    ) -> tuple[dict[int, list[tuple[Decimal, Decimal]]], int, bool]:
        """Lê a tabela de frequências e confere a soma dos valores.

        A linha tem estação, frequência com unidade, K, largura com unidade e
        outras colunas; as duas últimas são o valor mínimo e o devido.

        Args:
            lines (list[str]): Linhas do documento.
            warnings (list[str]): Lista que recebe os avisos.

        Returns:
            tuple[dict[int, list[tuple[Decimal, Decimal]]], int, bool]: MHz e
                kHz por estação, quantas linhas eram repetidas e se a soma
                conferiu com o total impresso.
        """
        stations: dict[int, list[tuple[Decimal, Decimal]]] = {}
        repeated = 0
        unread = 0
        sums = [Decimal(0), Decimal(0)]
        total: list[Decimal | None] = []
        for line in lines:
            cells = [cell for cell in line.split("\t") if cell]
            if cells[0].startswith("Valor Total") and not total:
                total = [_number(cell) for cell in cells[1:3]]
            if len(cells) < 5 or not cells[0].isdigit():
                continue
            frequency = _MEASURE.fullmatch(cells[1])
            if frequency is None:
                continue
            frequency_mhz = _in_mhz(frequency)
            bandwidth = _MEASURE.fullmatch(cells[3])
            bandwidth_mhz = _in_mhz(bandwidth) if bandwidth else None
            if not frequency_mhz or not bandwidth_mhz:
                unread += 1
                continue
            for index, cell in enumerate(cells[-2:]):
                sums[index] += _number(cell) or 0
            item = (frequency_mhz, bandwidth_mhz * 1000)
            found = stations.setdefault(int(cells[0]), [])
            if item in found:
                repeated += 1
            else:
                found.append(item)
        if unread:
            warnings.append(
                f"{unread} linha(s) da tabela de frequências não foram entendidas. "
                "Complete pelo ato."
            )
        is_total_checked = bool(stations) and total == sums
        if stations and not is_total_checked:
            warnings.append(
                "A soma dos valores das linhas lidas não confere com o total do "
                "ato: pode faltar alguma frequência. Compare com o documento."
            )
        return stations, repeated, is_total_checked

    def _read_stations(
        self,
        lines: list[str],
        frequencies: dict[int, list[tuple[Decimal, Decimal]]],
        warnings: list[str],
    ) -> dict[str, list[str]]:
        """Lê os locais e junta a cada estação as frequências dela.

        Args:
            lines (list[str]): Linhas do documento.
            frequencies (dict[int, list[tuple[Decimal, Decimal]]]): MHz e kHz
                por estação.
            warnings (list[str]): Lista que recebe os avisos.

        Returns:
            dict[str, list[str]]: Listas `station_*` de UteFormData.
        """
        places: dict[int, tuple[str, str, str, str]] = {}
        unread = 0
        for line in lines:
            found = _STATION.search(line)
            if found is None:
                unread += bool(_STATION_START.match(line.strip()))
                continue
            latitude, longitude = _degrees(found[5]), _degrees(found[6])
            if not (latitude and longitude):
                unread += 1
                latitude = longitude = ""
            places[int(found[1])] = (
                found[2].strip(" -"),
                f"{found[3].strip()}/{found[4]}",
                latitude,
                longitude,
            )
        if unread:
            warnings.append(
                f"O local de {unread} estação(ões) não foi entendido por completo. "
                "Complete pelo ato."
            )
        idle = sorted(set(places) - set(frequencies))
        if idle:
            warnings.append(
                "Sem frequência na tabela, deixei de fora a(s) estação(ões) "
                f"{', '.join(map(str, idle))}."
            )
        missing = sorted(set(frequencies) - set(places))
        if missing and not unread:
            warnings.append(
                f"O ato não traz o local da(s) estação(ões) "
                f"{', '.join(map(str, missing))}."
            )
        values: dict[str, list[str]] = {
            "station_numbers": [],
            "station_locations": [],
            "station_municipalities": [],
            "station_latitudes": [],
            "station_longitudes": [],
            "station_frequencies": [],
        }
        for number in sorted(frequencies):
            place = places.get(number, ("", "", "", ""))
            row = (str(number), *place, frequency_lines(frequencies[number]))
            for column, value in zip(values.values(), row):
                column.append(value)
        return values


def frequency_lines(frequencies: list[tuple[Decimal, Decimal]]) -> str:
    """Escreve as frequências como o formulário as mostra.

    Args:
        frequencies (list[tuple[Decimal, Decimal]]): MHz e kHz.

    Returns:
        str: Uma por linha, como "467,15 / 12,5".
    """
    return "\n".join(
        " / ".join(f"{value.normalize():f}".replace(".", ",") for value in item)
        for item in frequencies
    )


def _number(text: str) -> Decimal | None:
    """Converte um número do ato, com vírgula ou ponto decimal.

    O ato usa "1.234,56" nas linhas e "1234.56" no total.

    Args:
        text (str): Conteúdo da célula.

    Returns:
        Decimal | None: Valor, ou None se não for um número.
    """
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _in_mhz(measure: re.Match[str]) -> Decimal | None:
    """Converte uma medida com unidade para MHz.

    Args:
        measure (re.Match[str]): Correspondência de _MEASURE.

    Returns:
        Decimal | None: Valor em MHz; None se a unidade ou o número for
            desconhecido ou zero.
    """
    value, factor = _number(measure[1]), _MHZ.get(measure[2].upper())
    return value * factor if value and factor else None


def _iso_date(day: str, month: str, year: str) -> str:
    """Converte uma data por extenso para AAAA-MM-DD.

    Args:
        day (str): Dia.
        month (str): Nome do mês em português.
        year (str): Ano.

    Returns:
        str: Data ISO, ou vazio se a data não existir.
    """
    try:
        return date(int(year), _MONTHS.index(month.lower()) + 1, int(day)).isoformat()
    except ValueError:
        return ""


def _degrees(text: str) -> str:
    """Converte uma coordenada do ato para graus decimais.

    Args:
        text (str): Coordenada como "22S543789".

    Returns:
        str: Graus com seis casas, negativos ao sul e a oeste; vazio se o
            formato for outro.
    """
    found = _COORDINATE.fullmatch(text)
    if found is None:
        return ""
    minutes, seconds = int(found[3]), Decimal(f"{found[4]}.{found[5]}")
    if minutes >= 60 or seconds >= 60:
        return ""
    value = int(found[1]) + Decimal(minutes) / 60 + seconds / 3600
    # O ato usa W; O (oeste) e L (leste) são as letras em português.
    sign = -1 if found[2] in "SWO" else 1
    return f"{sign * value:.6f}"
