"""Determina os perfis disponíveis e os eventos acessíveis ao fiscal."""

from contextlib import closing
from dataclasses import dataclass

from src.infra.db_handler import DbRow
from src.modules.eventos.evento_handler import EventoHandler

PERFIS_EVENTO = {"fiscal": "Fiscal", "coordenador": "Coordenador"}
PERFIS_GLOBAIS = {"admin": "Administrador", "developer": "Desenvolvedor"}
PERFIS_EDICAO = {"coordenador", *PERFIS_GLOBAIS}

# A ordem define a apresentação no menu do usuário.
_PERFIS = PERFIS_EVENTO | PERFIS_GLOBAIS


@dataclass
class AcessoEventos:
    """Reúne as opções do menu de eventos.

    Args:
        perfis (dict[str, str]): Identificadores e rótulos dos perfis disponíveis.
        perfil (str): Perfil em uso após verificar a autorização.
        eventos (list[DbRow]): IDs e nomes dos eventos acessíveis no perfil em uso.

    Returns:
        AcessoEventos: Opções disponíveis para a sessão autenticada.
    """

    perfis: dict[str, str]
    perfil: str
    eventos: list[DbRow]

    def pode_consultar(self, id_evento: int) -> bool:
        """Indica se o evento é acessível no perfil em uso.

        Args:
            id_evento (int): Identificador do evento.

        Returns:
            bool: True quando o evento está entre os acessíveis.
        """
        return any(evento["ID_EVENTO"] == id_evento for evento in self.eventos)

    def pode_editar(self, id_evento: int) -> bool:
        """Indica se o perfil em uso permite editar o evento.

        No perfil Coordenador, os eventos acessíveis são só os coordenados.

        Args:
            id_evento (int): Identificador do evento.

        Returns:
            bool: True para evento acessível em um perfil que edita.
        """
        return self.perfil in PERFIS_EDICAO and self.pode_consultar(id_evento)


def consultar_acesso_eventos(id_fiscal: int, perfil: str) -> AcessoEventos:
    """Consulta a autorização vigente para navegar pelos eventos.

    O vínculo no evento dá acesso como Fiscal. A coordenação exige o indicador
    no mesmo vínculo. Papéis globais ativos dão acesso à lista completa.

    Args:
        id_fiscal (int): Identificador do fiscal autenticado.
        perfil (str): Perfil solicitado ou armazenado na sessão.

    Returns:
        AcessoEventos: Opções atuais. Um perfil indisponível recua para Fiscal.

    Raises:
        psycopg.Error: Se a consulta ao banco falhar.
    """
    papel_global = perfil if perfil in PERFIS_GLOBAIS else None
    with closing(EventoHandler()) as banco:
        papeis, vinculados, acessiveis = banco.consultar_acesso(id_fiscal, papel_global)
    coordenados = [evento for evento in vinculados if evento["IC_COORDENACAO"] == 1]

    disponiveis = {"fiscal"} | (papeis & PERFIS_GLOBAIS.keys())
    if coordenados:
        disponiveis.add("coordenador")
    if perfil not in disponiveis:
        perfil = "fiscal"

    return AcessoEventos(
        perfis={chave: rotulo for chave, rotulo in _PERFIS.items() if chave in disponiveis},
        perfil=perfil,
        eventos=coordenados if perfil == "coordenador" else acessiveis,
    )
