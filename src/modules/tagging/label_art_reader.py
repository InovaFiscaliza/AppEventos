"""Lê as artes das etiquetas, sem a imagem, para quem lista lotes."""

from collections.abc import Iterable

from src.infra.events_db import EventsDb
from src.modules.tagging.models import LabelArt


class LabelArtReader(EventsDb):
    """Base dos handlers que leem lotes junto com a arte deles.

    Args:
        None.

    Returns:
        LabelArtReader: Handler configurado para abrir a sessão sob demanda.
    """

    def _read_label_arts(self, art_ids: Iterable[int | None]) -> dict[int, LabelArt]:
        """Lê as artes pelos identificadores encontrados nos lotes.

        A imagem (BI_ARTE) fica de fora: só a rota que a entrega precisa dela.

        Args:
            art_ids (Iterable[int | None]): ID_ARTE_ETIQUETA dos lotes; None nos
                que não têm arte.

        Returns:
            dict[int, LabelArt]: Artes pelo identificador.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        found = set(art_ids) - {None}
        if not found:
            return {}
        rows = self._select_batch(
            LabelArt.TABLE,
            {"ID_ARTE_ETIQUETA__in": sorted(found)},
            columns=LabelArt.COLUMNS,
        )
        return {row["ID_ARTE_ETIQUETA"]: LabelArt.from_row(row) for row in rows}
