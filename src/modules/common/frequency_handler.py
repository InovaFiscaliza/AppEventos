"""Lê e grava as emissões de RF (TB_FREQ_EMITIDA) e seus tipos de aplicação."""

from collections.abc import Iterable

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.common.models import EmittedFrequency


class FrequencyHandler(EventsDb):
    """Lê e grava as frequências emitidas de testes, emissões suspeitas e incidentes.

    Os handlers dos módulos herdam esta classe para gravar as frequências na
    mesma transação do registro pai.

    Args:
        None.

    Returns:
        FrequencyHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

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

    # --- Gravação ---

    def insert_frequencies(
        self,
        frequencies: Iterable[EmittedFrequency],
        event_id: int,
        *,
        tagging_test_id: int | None = None,
        emission_id: int | None = None,
        issue_id: int | None = None,
    ) -> None:
        """Grava as frequências de um só pai: teste, emissão suspeita ou incidente.

        Args:
            frequencies (Iterable[EmittedFrequency]): Frequências validadas.
            event_id (int): ID_EVENTO do pai.
            tagging_test_id (int | None): ID_TESTE_ETIQUETAGEM.
            emission_id (int | None): ID_EMISSAO_SUSPEITA.
            issue_id (int | None): ID_INCIDENTE.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        self._insert_batch(
            EmittedFrequency.TABLE,
            [
                item.columns(
                    event_id,
                    tagging_test_id=tagging_test_id,
                    emission_id=emission_id,
                    issue_id=issue_id,
                )
                for item in frequencies
            ],
        )
