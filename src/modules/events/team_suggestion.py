"""Sugere a equipe do evento a partir dos fiscais da ação do eFiscaliza."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from unicodedata import category, normalize

from src.infra.db_handler import DbRow
from src.modules.events.models import SuggestedTeam
from src.utils.efiscaliza_api import InspectionAction


class TeamSuggestion:
    """Associa os nomes da ação do eFiscaliza aos fiscais cadastrados localmente.

    A busca usa os nomes, pois os IDs do eFiscaliza pertencem a outro sistema.
    Nomes sem fiscal local viram fiscais novos, gravados quando o evento é salvo.

    Args:
        None.

    Returns:
        TeamSuggestion: Sugestão de equipe, sem estado próprio.
    """

    def suggest(
        self, action: InspectionAction, fiscais: Iterable[DbRow]
    ) -> SuggestedTeam:
        """Separa a equipe da ação entre fiscais cadastrados e novos.

        Args:
            action (InspectionAction): Ação retornada pelo eFiscaliza.
            fiscais (Iterable[DbRow]): Registros locais com ID_FISCAL e NO_FISCAL.

        Returns:
            SuggestedTeam: Responsável, quando a ação tem um só, e participantes.
                Nomes que correspondem a mais de um fiscal local são omitidos.
        """
        ids_by_name = self._group_ids_by_name(fiscais)
        responsible_ids: list[int] = []
        new_responsible: list[str] = []
        # Com mais de um responsável na ação, a escolha fica com o usuário.
        if len(action.responsible) == 1:
            responsible_ids, new_responsible = self._split_names(
                action.responsible, ids_by_name
            )
        participant_ids, new_participants = self._split_names(
            action.participants, ids_by_name
        )

        responsible_id = responsible_ids[0] if responsible_ids else None
        responsible_name = new_responsible[0] if new_responsible else None
        responsible_key = self._normalize_name(responsible_name or "")
        has_homonyms = any(
            len(ids_by_name.get(self._normalize_name(name), [])) > 1
            for name in (*action.responsible, *action.participants)
        )
        return SuggestedTeam(
            responsible_id=responsible_id,
            new_responsible=responsible_name,
            participant_ids=tuple(
                fiscal for fiscal in participant_ids if fiscal != responsible_id
            ),
            new_participants=tuple(
                name
                for name in new_participants
                if self._normalize_name(name) != responsible_key
            ),
            is_incomplete=len(action.responsible) > 1 or has_homonyms,
        )

    def is_from_action(self, action: InspectionAction, names: Iterable[str]) -> bool:
        """Confere se todos os nomes pertencem à equipe da ação.

        Args:
            action (InspectionAction): Ação retornada pelo eFiscaliza.
            names (Iterable[str]): Nomes a conferir.

        Returns:
            bool: True quando cada nome é de um responsável ou participante da
                ação, sem diferença de acento, caixa ou espaçamento.
        """
        team = {
            self._normalize_name(name)
            for name in (*action.responsible, *action.participants)
        }
        return all(self._normalize_name(name) in team for name in names)

    def is_responsible(self, action: InspectionAction, name: str) -> bool:
        """Confere se o nome é o do único responsável da ação.

        Args:
            action (InspectionAction): Ação retornada pelo eFiscaliza.
            name (str): Nome a conferir.

        Returns:
            bool: True quando a ação tem um só responsável e o nome é o dele,
                sem diferença de acento, caixa ou espaçamento.
        """
        return len(action.responsible) == 1 and self._normalize_name(
            name
        ) == self._normalize_name(action.responsible[0])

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

    def _split_names(
        self, names: Iterable[str], ids_by_name: Mapping[str, list[int]]
    ) -> tuple[list[int], list[str]]:
        """Separa os nomes entre fiscais locais e fiscais ainda não cadastrados.

        Args:
            names (Iterable[str]): Nomes informados pelo eFiscaliza.
            ids_by_name (Mapping[str, list[int]]): IDs locais por nome normalizado.

        Returns:
            tuple[list[int], list[str]]: IDs dos nomes com um único fiscal local e
                nomes sem fiscal local, com espaços extras removidos. Ambos sem
                duplicatas, na ordem recebida. Nomes vazios e homônimos locais
                são omitidos.
        """
        ids: dict[int, None] = {}
        new_names: dict[str, str] = {}
        for name in names:
            key = self._normalize_name(name)
            if not key:
                continue
            matches = ids_by_name.get(key, [])
            if len(matches) == 1:
                ids.setdefault(matches[0])
            elif not matches:
                new_names.setdefault(key, " ".join(name.split()))
        return list(ids), list(new_names.values())
