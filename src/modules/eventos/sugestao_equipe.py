"""Sugere a equipe do evento a partir dos fiscais da ação do eFiscaliza."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from unicodedata import category, normalize

from src.infra.db_handler import DbRow
from src.utils.api_efiscaliza import AcaoFiscalizacao


def _normalizar_nome(nome: str) -> str:
    """Remove diferenças de acento, caixa e espaçamento de um nome.

    Args:
        nome (str): Nome original.

    Returns:
        str: Nome usado apenas para comparação.
    """
    # A forma NFD separa os acentos, que pertencem à categoria Mn.
    decomposto = normalize("NFD", nome.casefold())
    sem_acentos = "".join(letra for letra in decomposto if category(letra) != "Mn")
    return " ".join(sem_acentos.split())


def _agrupar_ids_por_nome(fiscais: Iterable[DbRow]) -> dict[str, list[int]]:
    """Agrupa os fiscais locais pelo nome normalizado.

    Args:
        fiscais (Iterable[DbRow]): Registros com ID_FISCAL e NO_FISCAL.

    Returns:
        dict[str, list[int]]: IDs por nome. Homônimos ficam na mesma lista.
    """
    ids_por_nome = defaultdict(list)
    for fiscal in fiscais:
        ids_por_nome[_normalizar_nome(str(fiscal["NO_FISCAL"]))].append(int(fiscal["ID_FISCAL"]))
    return ids_por_nome


def _localizar_ids(nomes: Iterable[str], ids_por_nome: Mapping[str, list[int]]) -> list[int]:
    """Localiza os nomes que correspondem a um único fiscal local.

    Args:
        nomes (Iterable[str]): Nomes informados pelo eFiscaliza.
        ids_por_nome (Mapping[str, list[int]]): IDs locais por nome normalizado.

    Returns:
        list[int]: IDs sem duplicatas, na ordem dos nomes. Nomes desconhecidos
            e homônimos são omitidos.
    """
    candidatos = [ids_por_nome.get(_normalizar_nome(nome), []) for nome in nomes]
    return list(dict.fromkeys(ids[0] for ids in candidatos if len(ids) == 1))


def sugerir_equipe(
    acao: AcaoFiscalizacao, fiscais: Iterable[DbRow]
) -> tuple[int | None, list[int]]:
    """Encontra os fiscais locais correspondentes às seleções da ação.

    A busca usa os nomes, pois os IDs do eFiscaliza pertencem a outro sistema.

    Args:
        acao (AcaoFiscalizacao): Ação retornada pelo eFiscaliza.
        fiscais (Iterable[DbRow]): Registros locais com ID_FISCAL e NO_FISCAL.

    Returns:
        tuple[int | None, list[int]]: ID do responsável, quando a ação tem um
            só e ele foi encontrado, e IDs dos demais participantes encontrados.
    """
    ids_por_nome = _agrupar_ids_por_nome(fiscais)
    responsaveis = _localizar_ids(acao.responsaveis, ids_por_nome)
    participantes = _localizar_ids(acao.participantes, ids_por_nome)

    responsavel_unico = len(acao.responsaveis) == 1 and len(responsaveis) == 1
    responsavel = responsaveis[0] if responsavel_unico else None
    return responsavel, [fiscal for fiscal in participantes if fiscal != responsavel]
