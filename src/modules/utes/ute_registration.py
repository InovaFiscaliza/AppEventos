"""Lê o ato, valida e grava ou exclui uma UTE."""

import re
import unicodedata
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from decimal import Decimal

from psycopg import Error
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.models import MAX_INTEGER
from src.modules.common.registration import Registration
from src.modules.utes.act_reader import ActReader, ActReading
from src.modules.utes.models import (
    EVENT_SCOPE,
    GROUP_SCOPE,
    MAX_ACT_URL_LENGTH,
    MAX_FREQUENCIES,
    MAX_PROCESS_LENGTH,
    MAX_SEI_DOCUMENT_LENGTH,
    MAX_STATION_LOCATION_LENGTH,
    MAX_STATIONS,
    Ute,
    UteError,
    UteFormData,
    UteFrequency,
    UteStation,
)
from src.modules.utes.ute_handler import UteHandler
from src.utils.sei_api import fetch_document, is_sei_url

# "467,15 / 12,5": MHz e kHz separados por barra, ponto e vírgula, tabulação ou espaço.
_FREQUENCY_LINE = re.compile(
    r"(\d{1,7}(?:[.,]\d{1,9})?)\s*[/;\s]\s*(\d{1,9}(?:[.,]\d{1,9})?)"
)


class UteRegistration(Registration):
    """Aplica as regras da UTE e grava pelo UteHandler.

    A autorização é conferida pela rota antes de chamar esta classe: a equipe
    do evento cadastra e edita a UTE do evento; a do grupo e a exclusão são do
    coordenador ou do modo elevado.

    Args:
        None.

    Returns:
        UteRegistration: Fluxo de cadastro, sem estado próprio.
    """

    error = UteError

    # --- Leitura do ato ---

    def read_act(self, url: str) -> ActReading:
        """Baixa o ato do SEI e propõe os valores do formulário. Não grava nada.

        A entidade do ato que já estiver cadastrada volta escolhida (`entity_id`),
        para a UTE ser ligada a ela em vez de criar outra.

        Args:
            url (str): Endereço público do ato.

        Returns:
            ActReading: Valores a conferir, já com o endereço do ato.

        Raises:
            UteError: Se o endereço não for do SEI, o SEI não responder ou o
                documento não for reconhecido, ou se o banco falhar.
        """
        address = self._validate_url(url)
        if address is None:
            raise UteError("Informe o link do ato no SEI.")
        try:
            html = fetch_document(address)
        except RuntimeError as error:
            raise UteError(
                "Não foi possível abrir o ato no SEI. Tente novamente ou preencha "
                "o formulário.",
                unavailable=True,
            ) from error
        reading = ActReader().read(html)
        reading.data.act_url = address
        with self._translate_db_error(), closing(UteHandler()) as handler:
            entity = EntityRegistration(UteError).find_registered(reading.data, handler)
        if entity is not None:
            reading.data.entity_id = str(entity["ID_ENTIDADE"])
        return reading

    # --- Gravação ---

    def register(
        self,
        data: UteFormData,
        event: DbRow,
        profiles: list[DbRow],
        author_id: int,
    ) -> int:
        """Valida e grava uma UTE conferida por uma pessoa.

        Args:
            data (UteFormData): Valores recebidos do formulário.
            event (DbRow): Evento de trabalho, com `ID_EVENTO` e
                `ID_GRUPO_EVENTO`.
            profiles (list[DbRow]): Perfis de entidade válidos.
            author_id (int): Fiscal que aprova os dados.

        Returns:
            int: ID_UTE gravado.

        Raises:
            UteError: Se os dados forem inválidos ou o banco falhar.
        """
        with self._translate_db_error(), closing(UteHandler()) as handler:
            ute = self._validate(data, event, profiles, handler)
            return handler.insert_ute(ute, author_id)

    def update(
        self, ute_id: int, data: UteFormData, event: DbRow, profiles: list[DbRow]
    ) -> None:
        """Valida e grava as alterações de uma UTE.

        Args:
            ute_id (int): ID_UTE.
            data (UteFormData): Valores recebidos do formulário.
            event (DbRow): Evento de trabalho, com `ID_EVENTO` e
                `ID_GRUPO_EVENTO`.
            profiles (list[DbRow]): Perfis de entidade válidos.

        Returns:
            None.

        Raises:
            UteError: Se os dados forem inválidos, a UTE deixar de valer num
                evento que a indica, não existir mais ou o banco falhar.
        """
        with self._translate_db_error(), closing(UteHandler()) as handler:
            ute = self._validate(data, event, profiles, handler)
            if ute.event_id is not None:
                tests, emissions = handler.list_ute_records(ute_id)
                if any(row["ID_EVENTO"] != ute.event_id for row in tests + emissions):
                    raise UteError(
                        "Outros eventos do grupo têm registros com esta UTE. "
                        "Ela precisa continuar valendo para o grupo."
                    )
            if not handler.update_ute(ute_id, ute):
                raise UteError("Esta UTE não existe mais.")

    def delete(self, ute_id: int) -> None:
        """Exclui uma UTE cadastrada por engano ou revogada.

        Args:
            ute_id (int): ID_UTE.

        Returns:
            None.

        Raises:
            UteError: Se a UTE não existir mais, estiver indicada em algum
                registro ou o banco falhar.
        """
        with self._translate_db_error(), closing(UteHandler()) as handler:
            if any(handler.list_ute_records(ute_id)):
                raise UteError(
                    "Há testes ou emissões suspeitas com esta UTE. Retire-a deles "
                    "antes de excluí-la."
                )
            if not handler.delete_ute(ute_id):
                raise UteError("Esta UTE já foi excluída.")

    # --- Validação ---

    def _validate(
        self,
        data: UteFormData,
        event: DbRow,
        profiles: list[DbRow],
        handler: UteHandler,
    ) -> Ute:
        """Confere todos os campos, na ordem da tela.

        Args:
            data (UteFormData): Valores recebidos.
            event (DbRow): Evento de trabalho.
            profiles (list[DbRow]): Perfis de entidade válidos.
            handler (UteHandler): Handler para ler a entidade e os municípios.

        Returns:
            Ute: UTE pronta para gravar.

        Raises:
            UteError: Na primeira regra violada.
        """
        act_number, act_date = self._validate_act(data)
        act_url = self._validate_url(data.act_url)
        process = self._optional(data.process_code, "O processo", MAX_PROCESS_LENGTH)
        document = self._optional(
            data.sei_document_code, "O número SEI", MAX_SEI_DOCUMENT_LENGTH
        )
        entity = EntityRegistration(UteError).validate_alone(data, profiles, handler)
        start = self._parse_date(data.start_date, "Informe o início do período.")
        end = self._parse_date(data.end_date, "Informe o fim do período.")
        if end < start:
            raise UteError("O fim do período não pode ser anterior ao início.")
        scope = self._choice(
            data.scope, {EVENT_SCOPE, GROUP_SCOPE}, "Escolha onde a UTE vale."
        )
        group_id = event["ID_GRUPO_EVENTO"] if scope == GROUP_SCOPE else None
        if scope == GROUP_SCOPE and group_id is None:
            raise UteError("Este evento não pertence a um grupo de eventos.")
        return Ute(
            entity=entity,
            start_date=start,
            end_date=end,
            stations=self._validate_stations(data, handler),
            event_id=event["ID_EVENTO"] if scope == EVENT_SCOPE else None,
            event_group_id=group_id,
            act_number=act_number,
            act_date=act_date,
            process_code=process,
            sei_document_code=document,
            act_url=act_url,
            notes=data.notes.strip() or None,
        )

    def _validate_act(self, data: UteFormData) -> tuple[int | None, date | None]:
        """Confere o número e a data do ato: os dois ou nenhum.

        O número recomeça a cada ano, por isso não identifica o ato sozinho.

        Args:
            data (UteFormData): Valores recebidos.

        Returns:
            tuple[int | None, date | None]: NU_ATO e DT_ATO.

        Raises:
            UteError: Se faltar um dos dois ou algum for inválido.
        """
        number = data.act_number.strip()
        if not number and not data.act_date.strip():
            return None, None
        if not re.fullmatch(r"[0-9]{1,9}", number) or int(number) == 0:
            raise UteError("Informe o número do ato, só com algarismos.")
        return int(number), self._parse_date(
            data.act_date, "Informe a data do ato junto com o número."
        )

    def _validate_url(self, value: str) -> str | None:
        """Aceita só endereços do SEI da Anatel; o campo é opcional.

        Args:
            value (str): Endereço recebido.

        Returns:
            str | None: Endereço, ou None se vazio.

        Raises:
            UteError: Se for de outro site ou longo demais.
        """
        url = self._optional(value, "O link do ato", MAX_ACT_URL_LENGTH)
        if url and not is_sei_url(url):
            raise UteError(
                "O link do ato deve ser do SEI da Anatel "
                "(https://sei.anatel.gov.br/...)."
            )
        return url

    def _validate_stations(
        self, data: UteFormData, handler: UteHandler
    ) -> tuple[UteStation, ...]:
        """Monta as estações a partir das listas paralelas.

        Args:
            data (UteFormData): Valores recebidos.
            handler (UteHandler): Handler para reconhecer os municípios.

        Returns:
            tuple[UteStation, ...]: Estações com ao menos uma frequência cada.

        Raises:
            UteError: Se as listas não andarem juntas ou algum valor for inválido.
        """
        rows = (
            data.station_numbers,
            data.station_locations,
            data.station_municipalities,
            data.station_latitudes,
            data.station_longitudes,
            data.station_frequencies,
        )
        if len({len(values) for values in rows}) != 1:
            raise UteError("As estações chegaram incompletas. Recarregue a página.")
        if not data.station_numbers:
            raise UteError("Informe ao menos uma estação com as frequências.")
        if len(data.station_numbers) > MAX_STATIONS:
            raise UteError(f"Uma UTE aceita até {MAX_STATIONS} estações.")
        municipalities = self._find_municipalities(data.station_municipalities, handler)
        stations: dict[int, UteStation] = {}
        for number_text, location, place, latitude, longitude, lines in zip(*rows):
            if not re.fullmatch(r"\s*[0-9]{1,9}\s*", number_text) or not (
                0 < int(number_text) <= MAX_INTEGER
            ):
                raise UteError("Informe o número de cada estação.")
            number = int(number_text)
            label = f"Estação {number}"
            if number in stations:
                raise UteError(f"{label}: o número foi usado duas vezes.")
            if bool(latitude.strip()) != bool(longitude.strip()):
                raise UteError(
                    f"{label}: informe a latitude e a longitude, ou nenhuma."
                )
            has_point = bool(latitude.strip())
            if place.strip() and _place_key(place) not in municipalities:
                raise UteError(
                    f"{label}: o município {place.strip()} não foi encontrado. "
                    "Marque o ponto da estação no mapa."
                )
            stations[number] = UteStation(
                number=number,
                frequencies=self._parse_frequencies(lines, label),
                location=self._optional(
                    location, f"{label}: o local", MAX_STATION_LOCATION_LENGTH
                ),
                municipality_ibge_code=municipalities.get(_place_key(place)),
                latitude=self._parse_point(latitude, 90) if has_point else None,
                longitude=self._parse_point(longitude, 180) if has_point else None,
            )
        if sum(len(item.frequencies) for item in stations.values()) > MAX_FREQUENCIES:
            raise UteError(f"Uma UTE aceita até {MAX_FREQUENCIES} frequências.")
        return tuple(stations.values())

    @staticmethod
    def _find_municipalities(places: list[str], handler: UteHandler) -> dict[str, int]:
        """Reconhece os municípios citados, sem distinguir acentos nem maiúsculas.

        Args:
            places (list[str]): Municípios como "Rio de Janeiro/RJ".
            handler (UteHandler): Handler para ler os municípios das UFs.

        Returns:
            dict[str, int]: CO_MUNICIPIO_IBGE pela chave de _place_key.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        states = {
            place.rpartition("/")[2].strip().upper() for place in places if "/" in place
        }
        if not states:
            return {}
        return {
            _place_key(f"{row['NO_MUNICIPIO']}/{row['SG_UF']}"): row[
                "CO_MUNICIPIO_IBGE"
            ]
            for row in handler.list_state_municipalities(states)
        }

    def _parse_frequencies(self, text: str, label: str) -> tuple[UteFrequency, ...]:
        """Lê as frequências de uma estação, uma por linha.

        Uma linha igual a outra é ignorada: o próprio ato às vezes repete.

        Args:
            text (str): Linhas como "467,15 / 12,5" (MHz e kHz).
            label (str): Nome da estação para as mensagens.

        Returns:
            tuple[UteFrequency, ...]: Frequências sem repetição.

        Raises:
            UteError: Se não houver frequência ou uma linha for inválida.
        """
        frequencies: dict[UteFrequency, None] = {}
        for line in filter(None, (line.strip() for line in text.splitlines())):
            # O corte evita gastar tempo com uma linha que não é uma frequência.
            found = _FREQUENCY_LINE.fullmatch(line[:60])
            values = (
                [Decimal(value.replace(",", ".")) for value in found.groups()]
                if found
                else []
            )
            if not values or min(values) <= 0:
                raise UteError(
                    f'{label}: não entendi a linha "{line[:40]}". Escreva a frequência '
                    "em MHz e a largura em kHz, como 467,15 / 12,5."
                )
            frequencies[UteFrequency(*values)] = None
        if not frequencies:
            raise UteError(f"{label}: informe ao menos uma frequência.")
        return tuple(frequencies)

    def _parse_point(self, value: str, limit: int) -> Decimal:
        """Converte uma coordenada, também com vírgula decimal.

        Args:
            value (str): Coordenada em graus decimais.
            limit (int): 90 na latitude, 180 na longitude.

        Returns:
            Decimal: Coordenada com seis casas decimais.

        Raises:
            UteError: Se for inválida.
        """
        return self._parse_coordinate(value.replace(",", "."), limit)

    @staticmethod
    def _parse_date(value: str, message: str) -> date:
        """Converte uma data do formulário.

        Args:
            value (str): Data AAAA-MM-DD.
            message (str): Mensagem para data ausente ou inválida.

        Returns:
            date: Data.

        Raises:
            UteError: Se a data não for válida.
        """
        try:
            return date.fromisoformat(value.strip())
        except ValueError as error:
            raise UteError(message) from error

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
        """Traduz falhas do banco em mensagens para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            UteError: Se o banco rejeitar a operação.
        """
        try:
            yield
        except UniqueViolation as error:
            if error.diag.constraint_name == "IX_TB_UTE_01":
                raise UteError(
                    "Este ato já está cadastrado, neste ou em outro evento. Se ele "
                    "vale para vários eventos, deve ser do grupo de eventos."
                ) from error
            raise UteError(
                "Um dos dados acabou de ser gravado em outro cadastro. "
                "Confira e tente novamente."
            ) from error
        except CheckViolation as error:
            raise UteError(
                "Um dos dados não tem o formato esperado. Confira o CNPJ ou o CPF."
            ) from error
        except ForeignKeyViolation as error:
            raise UteError(
                "Um dos valores escolhidos não existe mais. "
                "Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise UteError(
                "Não foi possível acessar as UTEs no banco de dados.",
                unavailable=True,
            ) from error


def _place_key(place: str) -> str:
    """Normaliza um município para comparar, sem acentos nem maiúsculas.

    Args:
        place (str): Município como "São Paulo/SP".

    Returns:
        str: Chave como "sao paulo/sp".
    """
    text = unicodedata.normalize("NFKD", place).encode("ascii", "ignore").decode()
    return re.sub(r"\s*/\s*", "/", " ".join(text.lower().split()))
