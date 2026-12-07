"""Sugere a equipe do evento a partir dos fiscais da ação do eFiscaliza."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from unicodedata import category, normalize

from src.infra.db_handler import DbRow
from src.utils.efiscaliza_api import InspectionAction


class TeamSuggestion:
    """Associa os nomes da ação do eFiscaliza aos fiscais cadastrados localmente.

    A busca usa os nomes, pois os IDs do eFiscaliza pertencem a outro sistema.

    Args:
        None.

    Returns:
        TeamSuggestion: Sugestão de equipe, sem estado próprio.
    """

    def suggest(
        self, action: InspectionAction, fiscais: Iterable[DbRow]
    ) -> tuple[int | None, list[int]]:
        """Encontra os fiscais locais correspondentes às seleções da ação.

        Args:
            action (InspectionAction): Ação retornada pelo eFiscaliza.
            fiscais (Iterable[DbRow]): Registros locais com ID_FISCAL e NO_FISCAL.

        Returns:
            tuple[int | None, list[int]]: ID do responsável, quando a ação tem um
                só e ele foi encontrado, e IDs dos demais participantes encontrados.
        """
        ids_by_name = self._group_ids_by_name(fiscais)
        responsible_ids = self._find_ids(action.responsible, ids_by_name)
        participant_ids = self._find_ids(action.participants, ids_by_name)

        has_single_responsible = (
            len(action.responsible) == 1 and len(responsible_ids) == 1
        )
        responsible = responsible_ids[0] if has_single_responsible else None
        return responsible, [
            fiscal for fiscal in participant_ids if fiscal != responsible
        ]

    @staticmethod
    def _normalize_name(name: str) -> str:
        """Remove diferenças de acento, caixa e espaçamento de um nome.

        Args:
            name (str): Nome original.

        Returns:
            str: Nome usado apenas para comparação.
        """
        # A forma NFD separa os acentos, que pertencem à categoria Mn.
        decomposed = normalize("NFD", name.casefold())
        unaccented = "".join(
            letter for letter in decomposed if category(letter) != "Mn"
        )
        return " ".join(unaccented.split())

    def _group_ids_by_name(self, fiscais: Iterable[DbRow]) -> dict[str, list[int]]:
        """Agrupa os fiscais locais pelo nome normalizado.

        Args:
            fiscais (Iterable[DbRow]): Registros com ID_FISCAL e NO_FISCAL.

        Returns:
            dict[str, list[int]]: IDs por nome. Homônimos ficam na mesma lista.
        """
        ids_by_name = defaultdict(list)
        for fiscal in fiscais:
            ids_by_name[self._normalize_name(str(fiscal["NO_FISCAL"]))].append(
                int(fiscal["ID_FISCAL"])
            )
        return ids_by_name

    def _find_ids(
        self, names: Iterable[str], ids_by_name: Mapping[str, list[int]]
    ) -> list[int]:
        """Localiza os nomes que correspondem a um único fiscal local.

        Args:
            names (Iterable[str]): Nomes informados pelo eFiscaliza.
            ids_by_name (Mapping[str, list[int]]): IDs locais por nome normalizado.

        Returns:
            list[int]: IDs sem duplicatas, na ordem dos nomes. Nomes desconhecidos
                e homônimos são omitidos.
        """
        candidates = [ids_by_name.get(self._normalize_name(name), []) for name in names]
        return list(dict.fromkeys(ids[0] for ids in candidates if len(ids) == 1))
