"""Testes da consulta e da edição de eventos."""

import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError
from psycopg.errors import ForeignKeyViolation
from psycopg.pq import DiagnosticField

from src.main import app
from src.modules.eventos import cadastro_evento
from src.modules.eventos.acesso_eventos import AcessoEventos
from src.modules.eventos.comprovante_acao import emitir_comprovante
from src.modules.eventos.evento_handler import EventoHandler
from src.modules.eventos.resumo_evento import formatar_periodo, identificar_situacao
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.sessao import sessao_fiscal
from src.utils import api_efiscaliza
from src.web.routers import consulta, index

ID_FISCAL = 7
URL = "/consulta/evento/5"


class BancoEmMemoria:
    """Aplica em memória as operações do handler, com rollback."""

    def __init__(self) -> None:
        self.eventos = {5: {
            "ID_EVENTO": 5, "NO_EVENTO": "São João <b>", "DT_INICIO": date(2026, 6, 1),
            "DT_FIM": date(2026, 6, 30), "VR_LATITUDE": Decimal("0.000000"),
            "VR_LONGITUDE": Decimal("-35.209000"), "CO_MUNICIPIO_IBGE": 2408102,
            "ID_FISCAL_RESPONSAVEL": 7, "IC_TESTE_ETIQUETAGEM": 1, "TX_OBSERVACAO": None,
            "CO_ACAO_FISCALIZACAO": 248368, "TX_ACAO_FISCALIZACAO": "ACAO_2026_00162",
        }}
        # IC_ABORDAGEM representa um papel que a tela não conhece.
        self.equipe = {
            fiscal: {"ID_FISCAL": fiscal, "IC_COORDENACAO": coordena, "IC_ABORDAGEM": 1}
            for fiscal, coordena in ((7, 1), (8, 0), (9, 1))
        }
        self.transacao = False

    @contextmanager
    def unidade(self, _handler):
        copia = deepcopy((self.eventos, self.equipe))
        self.transacao = True
        try:
            yield
        except Exception:
            self.eventos, self.equipe = copia
            raise
        finally:
            self.transacao = False

    def selecionar(self, _handler, tabela, where, **opcoes):
        assert self.transacao
        if "ID_EVENTO__in" in where:
            return [dict(e) for i, e in self.eventos.items() if i in where["ID_EVENTO__in"]]
        if tabela == "TB_MUNICIPIO" and "CO_MUNICIPIO_IBGE__in" in where:
            return [
                {"CO_MUNICIPIO_IBGE": codigo, "NO_MUNICIPIO": "Natal", "SG_UF": "RN"}
                for codigo in where["CO_MUNICIPIO_IBGE__in"]
            ]
        if tabela == "TB_EVENTO":
            return [dict(self.eventos[i]) for i in self.eventos if i == where["ID_EVENTO"]]
        if tabela == "TB_MUNICIPIO":
            return [{"NO_MUNICIPIO": "Natal", "SG_UF": "RN"}]
        return [{"ID_FISCAL": fiscal} for fiscal in sorted(self.equipe)]

    def atualizar(self, _handler, tabela, dados, where):
        assert self.transacao
        alvo = self.eventos.get(where["ID_EVENTO"]) if tabela == "TB_EVENTO" else (
            self.equipe.get(where["ID_FISCAL"])
        )
        if alvo is not None:
            alvo.update(dados)
        return int(alvo is not None)

    def excluir(self, _handler, tabela, where):
        assert self.transacao and where["ID_EVENTO"] == 5
        for fiscal in where["ID_FISCAL__in"]:
            del self.equipe[fiscal]

    def inserir(self, _handler, tabela, linhas):
        assert self.transacao
        for linha in linhas:
            assert linha["ID_FISCAL"] not in self.equipe
            self.equipe[linha["ID_FISCAL"]] = {**linha, "IC_ABORDAGEM": 0}


@pytest.fixture
def banco(monkeypatch: pytest.MonkeyPatch) -> BancoEmMemoria:
    """Substitui as operações do handler de eventos."""
    memoria = BancoEmMemoria()
    monkeypatch.setattr(EventoHandler, "_unit_of_work", lambda h: memoria.unidade(h))
    for metodo, funcao in {
        "_select_batch": memoria.selecionar, "_update_row": memoria.atualizar,
        "_delete_batch": memoria.excluir, "_insert_batch": memoria.inserir,
    }.items():
        monkeypatch.setattr(EventoHandler, metodo, lambda h, *a, _f=funcao, **k: _f(h, *a, **k))
    return memoria


@pytest.fixture
def externos(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as consultas ao Ibama e ao eFiscaliza."""
    mocks = {
        "municipio": Mock(return_value={"codigo": 1, "nome": "Outro", "uf": "PB"}),
        "acao": Mock(return_value=api_efiscaliza.AcaoFiscalizacao("ACAO_NOVA", (), ())),
    }
    monkeypatch.setattr(cadastro_evento, "identificar_municipio", mocks["municipio"])
    monkeypatch.setattr(api_efiscaliza, "consultar_acao", mocks["acao"])
    return mocks


@pytest.fixture
def entrar(monkeypatch: pytest.MonkeyPatch, banco, externos):
    """Cria um cliente identificado no perfil e com os eventos informados."""
    def _entrar(perfil: str, eventos: tuple[int, ...] = (5,)) -> TestClient:
        acesso = AcessoEventos({perfil: perfil}, perfil, [
            {"ID_EVENTO": i, "NO_EVENTO": f"Evento <{i}>"} for i in eventos
        ])
        for modulo in (sessao_fiscal, consulta, index):
            monkeypatch.setattr(modulo, "consultar_acesso_eventos", lambda *_: acesso)
        monkeypatch.setattr(FiscalHandler, "sincronizar_fiscal", lambda *_: ID_FISCAL)
        monkeypatch.setattr(FiscalHandler, "listar_fiscais_para_evento", lambda _: [
            {"ID_FISCAL": i, "NO_FISCAL": f"Fiscal {i}"} for i in (7, 8, 9, 10)
        ])
        return TestClient(app, headers={"X-User-Name": "Fiscal", "X-User-Email": "f@example.test"})
    return _entrar


def formulario(**alteracoes: object) -> dict[str, object]:
    """Monta os valores que a tela envia sem alterações, exceto as informadas."""
    return {
        "nome": "São João <b>", "data_inicio": "2026-06-01", "data_fim": "2026-06-30",
        "latitude": "0.000000", "longitude": "-35.209000", "id_fiscal_responsavel": "7",
        "ids_fiscais": ["7", "8", "9"], "teste_etiquetagem": "1", "observacao": "",
        "codigo_acao": "248368", **alteracoes,
    }


EDITORES = ["coordenador", "admin", "developer"]


@pytest.mark.parametrize("perfil", ["fiscal", *EDITORES])
def test_consulta_exibe_o_evento_bloqueado(entrar, perfil: str) -> None:
    """Todos leem o evento preenchido, e só quem edita vê o botão Editar."""
    pagina = entrar(perfil).get(URL)

    assert pagina.status_code == 200
    assert pagina.headers["cache-control"] == "no-store"
    for trecho in (
        'value="São João &lt;b&gt;"', 'value="2026-06-01"', 'value="0.000000"',
        'value="Natal (RN)"', 'value="248368"', 'value="ACAO_2026_00162"', 'data-modo="consulta"',
    ):
        assert trecho in pagina.text
    assert re.findall(r'name="ids_fiscais" value="(\d+)"', pagina.text) == ["7", "8", "9"]
    assert re.search(r'<option value="7" selected>', pagina.text)
    paineis = re.findall(r'<fieldset class="wf-panel[^>]*>', pagina.text)
    assert len(paineis) == 4 and all("disabled" in painel for painel in paineis)
    assert "Salvar alterações</button>\n</div>\n</form>" not in pagina.text
    assert ("?editar=1" in pagina.text) == (perfil in EDITORES)
    assert ("Somente leitura." in pagina.text) == (perfil == "fiscal")


@pytest.mark.parametrize("perfil", ["fiscal", *EDITORES])
def test_editar_libera_os_campos_so_para_quem_pode(entrar, perfil: str) -> None:
    """O parâmetro editar não libera os campos de quem não tem permissão."""
    pagina = entrar(perfil).get(URL, params={"editar": 1})

    paineis = re.findall(r'<fieldset class="wf-panel[^>]*>', pagina.text)
    assert any("disabled" in painel for painel in paineis) == (perfil == "fiscal")


def test_fiscal_nao_salva_mesmo_enviando_o_formulario(entrar, banco) -> None:
    """A permissão é conferida no servidor."""
    antes = deepcopy((banco.eventos, banco.equipe))

    assert entrar("fiscal").post(URL, data=formulario(nome="Invasão")).status_code == 403
    assert (banco.eventos, banco.equipe) == antes


@pytest.mark.parametrize("perfil", EDITORES)
def test_evento_fora_do_perfil_nao_e_lido_nem_salvo(entrar, banco, perfil: str) -> None:
    """Coordenar outro evento não dá acesso a este."""
    antes = deepcopy((banco.eventos, banco.equipe))
    cliente = entrar(perfil, eventos=(6,))

    assert cliente.get(URL).status_code == 404
    assert cliente.post(URL, data=formulario(nome="Invasão")).status_code == 404
    assert (banco.eventos, banco.equipe) == antes


def test_anonimo_nao_consulta_nem_salva(entrar, banco) -> None:
    """Sem identidade, nada é exibido ou gravado."""
    antes = deepcopy((banco.eventos, banco.equipe))
    cliente = entrar("admin")
    del cliente.headers["X-User-Email"]

    assert cliente.get("/consulta/evento").status_code == 401
    assert cliente.get(URL).status_code == 401
    assert cliente.post(URL, data=formulario()).status_code == 401
    assert (banco.eventos, banco.equipe) == antes


@pytest.mark.parametrize("caminho", ["0", "-1", "2147483648", "abc"])
def test_identificador_invalido_e_recusado(entrar, caminho: str) -> None:
    """Identificadores fora do intervalo não chegam ao banco."""
    assert entrar("admin").get(f"/consulta/evento/{caminho}").status_code == 422


@pytest.mark.parametrize("perfil", EDITORES)
def test_salvar_sem_mudancas_nao_consulta_servicos(entrar, banco, externos, perfil: str) -> None:
    """Conserva ação, município e papéis, mesmo com os serviços fora do ar."""
    for externo in externos.values():
        externo.side_effect = RuntimeError("fora do ar")
    antes = deepcopy((banco.eventos, banco.equipe))

    resposta = entrar(perfil).post(URL, data=formulario(), follow_redirects=False)

    assert (resposta.status_code, resposta.headers["location"]) == (303, "5")
    assert (banco.eventos, banco.equipe) == antes


def test_salvar_exibe_aviso_uma_vez(entrar, banco) -> None:
    """Volta à consulta com o aviso, que não se repete."""
    cliente = entrar("coordenador")

    pagina = cliente.post(URL, data=formulario(nome=" Novo nome ", observacao="Obs"))

    assert "As alterações de Novo nome foram salvas." in pagina.text
    assert "Cadastrar outro evento" not in pagina.text
    assert "aviso-cadastro" not in cliente.get(URL).text
    assert banco.eventos[5]["NO_EVENTO"] == "Novo nome"
    assert banco.eventos[5]["TX_OBSERVACAO"] == "Obs"


def test_troca_de_equipe_preserva_os_demais_papeis(entrar, banco) -> None:
    """Remove e inclui fiscais sem recriar os vínculos que permanecem."""
    entrar("admin").post(URL, data=formulario(ids_fiscais=["9", "10"]))

    assert sorted(banco.equipe) == [7, 9, 10]
    assert banco.equipe[7]["IC_COORDENACAO"] == 1
    assert banco.equipe[9] == {"ID_FISCAL": 9, "IC_COORDENACAO": 1, "IC_ABORDAGEM": 1}
    assert banco.equipe[10]["IC_COORDENACAO"] == 0


@pytest.mark.parametrize(("novo", "equipe", "esperado"), [
    ("8", ["7", "8", "9"], {7: 0, 8: 1, 9: 1}),
    ("10", ["7", "8"], {7: 0, 8: 0, 10: 1}),
    ("8", ["8"], {8: 1}),
    ("", ["7", "8", "9"], {7: 0, 8: 0, 9: 1}),
])
def test_troca_de_responsavel_move_a_coordenacao(
    entrar, banco, novo: str, equipe: list[str], esperado: dict[int, int]
) -> None:
    """O responsável precisa coordenar, e o anterior deixa de coordenar."""
    resposta = entrar("admin").post(
        URL, data=formulario(id_fiscal_responsavel=novo, ids_fiscais=equipe), follow_redirects=False
    )

    assert resposta.status_code == 303
    assert {i: f["IC_COORDENACAO"] for i, f in banco.equipe.items()} == esperado
    assert banco.eventos[5]["ID_FISCAL_RESPONSAVEL"] == (int(novo) if novo else None)


def test_coordenada_alterada_recalcula_o_municipio(entrar, banco, externos) -> None:
    """Só consulta o Ibama quando o ponto muda."""
    entrar("admin").post(URL, data=formulario(latitude="-7"))

    externos["municipio"].assert_called_once_with(-7.0, -35.209)
    assert banco.eventos[5]["CO_MUNICIPIO_IBGE"] == 1


def test_remover_acao_e_coordenadas(entrar, banco) -> None:
    """Campos opcionais podem ser esvaziados."""
    entrar("admin").post(URL, data=formulario(codigo_acao="", latitude="", longitude=""))

    evento = banco.eventos[5]
    assert [evento[c] for c in (
        "CO_ACAO_FISCALIZACAO", "TX_ACAO_FISCALIZACAO", "VR_LATITUDE", "CO_MUNICIPIO_IBGE"
    )] == [None] * 4


def test_acao_alterada_exige_comprovante(entrar, banco) -> None:
    """O comprovante da ação gravada não serve para outra."""
    cliente = entrar("admin")
    gravado = re.search(r'name="comprovante_acao" type="hidden"\s+value="([^"]+)"', cliente.get(URL).text)
    antes = deepcopy(banco.eventos)

    for comprovante in ("", gravado[1]):
        resposta = cliente.post(URL, data=formulario(codigo_acao="999", comprovante_acao=comprovante))
        assert resposta.status_code == 400
        assert "O código não corresponde à ação consultada." in resposta.text
    assert banco.eventos == antes

    novo = emitir_comprovante(999, "ACAO_NOVA", ID_FISCAL)
    assert cliente.post(URL, data=formulario(codigo_acao="999", comprovante_acao=novo)).status_code == 200
    assert banco.eventos[5]["CO_ACAO_FISCALIZACAO"] == 999
    assert banco.eventos[5]["TX_ACAO_FISCALIZACAO"] == "ACAO_NOVA"


def test_erro_mantem_a_edicao_e_a_acao_gravada(entrar, banco) -> None:
    """Reapresenta os campos liberados, com o que foi digitado."""
    antes = deepcopy(banco.eventos)

    pagina = entrar("admin").post(URL, data=formulario(nome="Digitado", data_fim="2020-01-01"))

    assert pagina.status_code == 400
    assert "As alterações não foram salvas" in pagina.text
    assert 'value="Digitado"' in pagina.text
    assert 'value="ACAO_2026_00162"' in pagina.text
    assert not any("disabled" in p for p in re.findall(r'<fieldset class="wf-panel[^>]*>', pagina.text))
    assert banco.eventos == antes


@pytest.mark.parametrize(("erro", "status", "mensagem"), [
    (OperationalError("detalhe interno"), 503, "Não foi possível gravar o evento"),
    (
        ForeignKeyViolation(info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}),
        400, "Um dos fiscais da equipe não está mais disponível.",
    ),
])
def test_falha_na_equipe_reverte_o_evento(
    entrar, banco, monkeypatch: pytest.MonkeyPatch, erro: Exception, status: int, mensagem: str
) -> None:
    """Evento e equipe são salvos juntos ou não são salvos."""
    antes = deepcopy((banco.eventos, banco.equipe))
    monkeypatch.setattr(EventoHandler, "_insert_batch", Mock(side_effect=erro))

    pagina = entrar("admin").post(URL, data=formulario(nome="X", ids_fiscais=["10"]))

    assert pagina.status_code == status
    assert mensagem in pagina.text
    assert "detalhe interno" not in pagina.text
    assert (banco.eventos, banco.equipe) == antes


def test_evento_excluido_durante_a_edicao(entrar, banco, monkeypatch: pytest.MonkeyPatch) -> None:
    """Informa que o evento deixou de existir entre a leitura e a gravação."""
    monkeypatch.setattr(EventoHandler, "atualizar_evento", lambda *_: False)

    pagina = entrar("admin").post(URL, data=formulario())

    assert pagina.status_code == 400
    assert "O evento não existe mais." in pagina.text


def test_quem_perde_o_acesso_volta_ao_inicio(entrar, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sair da própria equipe não leva a uma página de erro."""
    cliente = entrar("coordenador")
    original = consulta.consultar_acesso_eventos(0, "")
    vazio = AcessoEventos({"fiscal": "Fiscal"}, "fiscal", [])
    monkeypatch.setattr(consulta, "consultar_acesso_eventos", Mock(side_effect=[original, vazio]))

    resposta = cliente.post(URL, data=formulario(), follow_redirects=False)

    assert resposta.headers["location"] == "../../"


def test_lista_de_eventos_e_evento_ativo(entrar, banco) -> None:
    """Lista os eventos acessíveis ou abre o selecionado no cabeçalho."""
    banco.eventos[6] = {
        **banco.eventos[5], "ID_EVENTO": 6, "NO_EVENTO": "Sem dados",
        "DT_INICIO": None, "DT_FIM": None, "CO_MUNICIPIO_IBGE": None,
    }
    banco.eventos[7] = {**banco.eventos[5], "ID_EVENTO": 7, "NO_EVENTO": "De outra equipe"}
    cliente = entrar("fiscal", eventos=(5, 6))

    lista = cliente.get("/consulta/evento")
    assert 'href="http://testserver/consulta/evento/5"' in lista.text
    for trecho in (
        "São João &lt;b&gt;", "Natal (RN)", "01/06/2026 a 30/06/2026",
        "Sem dados", "Local não informado", "Período não informado",
    ):
        assert trecho in lista.text
    assert "De outra equipe" not in lista.text

    cliente.post("/contexto", data={"id_evento": 5})
    resposta = cliente.get("/consulta/evento", follow_redirects=False)
    assert (resposta.status_code, resposta.headers["location"]) == (303, "evento/5")
    assert "Sem dados" in cliente.get("/consulta/evento", params={"todos": 1}).text


def test_lista_vazia(entrar) -> None:
    """Orienta quem não tem eventos no perfil."""
    assert "Nenhum evento disponível." in entrar("fiscal", eventos=()).get("/consulta/evento").text


def test_urls_de_apoio_sao_relativas_a_tela(entrar) -> None:
    """Os endereços funcionam quando o proxy remove o prefixo público."""
    pagina = entrar("admin").get(URL).text

    assert 'data-consulta-url="../../eventos/municipio"' in pagina
    assert 'data-acao-url="../../eventos/acao-fiscalizacao"' in pagina


@pytest.mark.parametrize("perfil", ["fiscal", *EDITORES])
def test_permissao_exige_perfil_e_evento(perfil: str) -> None:
    """A regra de edição não depende de a rota já ter filtrado o evento."""
    acesso = AcessoEventos({}, perfil, [{"ID_EVENTO": 5}])

    assert acesso.pode_consultar(5) and not acesso.pode_consultar(6)
    assert acesso.pode_editar(5) == (perfil in EDITORES)
    assert not acesso.pode_editar(6)


@pytest.mark.parametrize(("hoje", "situacao"), [
    (date(2026, 5, 31), "previsto"), (date(2026, 6, 1), "andamento"),
    (date(2026, 6, 30), "andamento"), (date(2026, 7, 1), "encerrado"),
])
def test_situacao_inclui_o_primeiro_e_o_ultimo_dia(hoje: date, situacao: str) -> None:
    """O evento está em andamento nos dias de início e de fim."""
    assert identificar_situacao(date(2026, 6, 1), date(2026, 6, 30), hoje) == situacao


@pytest.mark.parametrize(("inicio", "fim", "periodo", "situacao"), [
    (None, None, "Período não informado", ""),
    (date(2026, 6, 1), date(2026, 6, 1), "01/06/2026", "andamento"),
    (date(2026, 6, 1), None, "01/06/2026", ""),
])
def test_periodo_incompleto(inicio, fim, periodo: str, situacao: str) -> None:
    """Datas ausentes ou iguais não geram intervalos estranhos."""
    assert formatar_periodo(inicio, fim) == periodo
    assert identificar_situacao(inicio, fim, date(2026, 6, 1)) == situacao


def test_falha_ao_listar_eventos(entrar, monkeypatch: pytest.MonkeyPatch) -> None:
    """Falha do banco na lista não expõe detalhes."""
    cliente = entrar("admin")
    monkeypatch.setattr(
        EventoHandler, "listar_resumos", Mock(side_effect=OperationalError("detalhe interno"))
    )

    resposta = cliente.get("/consulta/evento")

    assert resposta.status_code == 503
    assert "detalhe interno" not in resposta.text
