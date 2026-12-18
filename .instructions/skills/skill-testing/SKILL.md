---
name: skill-testing
description: Define como escrever, organizar e manter os testes do appEventos (pytest, sem banco nem serviços reais). Indica o que testar em cada camada, em que arquivo cada teste fica, os fixtures e auxiliares compartilhados, como escrever as docstrings dos testes, o que não testar e como revisar o estoque. Deve ser consultada ao criar, alterar, mover ou apagar testes e ao remover uma funcionalidade.
---

# Testes do appEventos

Nomes seguem o [AGENTS.md](../../../AGENTS.md); estilo, a [skill-coding](../skill-coding/SKILL.md), exceto as docstrings (seção 5). Rode a suíte com `uv run pytest -q` na raiz.

## 1. Princípios

- Cada teste protege uma regra ou um comportamento que o usuário percebe. Um teste que não falharia diante de um defeito plausível não acrescenta nada.
- Antes de criar um teste, procure o que já cobre o assunto (busque pela regra ou pela mensagem de erro) e acrescente um caso à tabela dele.
- Cada regra é testada em um só lugar. Se o cadastro e a edição passam pelo mesmo código, o caso não se repete nos dois.
- Ao remover uma funcionalidade, apague os testes dela no mesmo trabalho. Não mantenha testes que só confirmam que algo deixou de existir.
- Meça o volume pelas funções de teste, não pelos casos parametrizados.

## 2. O que testar em cada camada

| Camada | Como | O quê |
| --- | --- | --- |
| Regras (`*Registration`, `LabelRanges`, `ActionReceipt`, `TeamSuggestion`...) | Direto na classe, com o handler substituído | Cada regra e cada mensagem de recusa, em tabela parametrizada. |
| Handler | Direto no handler, com `_select_batch`, `_update_row` e afins substituídos | Só o que o handler decide: bloqueio, filtros, ordem e atomicidade das gravações. |
| Rota | `TestClient` | Um caso de sucesso (status, redirecionamento e chamada à regra) e um de recusa (status e mensagem na página), mais o que só a rota faz, como reabrir o formulário com os valores digitados ou montar o JSON de uma consulta. |
| Acesso | [tests/test_access.py](../../../tests/test_access.py) | Toda rota que grava ou abre um formulário de alteração entra na tabela rota × perfil. Os outros arquivos não repetem recusas por perfil. |
| Menus | [tests/test_navigation.py](../../../tests/test_navigation.py) | Opções liberadas e bloqueadas e módulo destacado. |
| Tela | `TestClient` com `HtmlPage` | O que o usuário vê e pode acionar: textos, links e destinos dos formulários. |
| Navegador | [tests/test_browser_forms.py](../../../tests/test_browser_forms.py), Playwright com a aplicação num Uvicorn local | Só formulários cujo JavaScript monta ou confere campos (listas paralelas, faixas, sobreposições): um fluxo completo por formulário, conferindo o objeto entregue ao handler. |

## 3. Onde fica cada teste

- Use um arquivo por funcionalidade em `tests/`, sem subpastas (`test_<funcionalidade>.py`). Integrações têm arquivo próprio (`test_efiscaliza_api.py`). Acesso e menus ficam nos arquivos transversais da seção 2.
- Em cada arquivo, siga esta ordem: docstring do módulo, imports, constantes, fixtures e testes em seções `# --- Assunto ---`. As regras vêm primeiro e as rotas depois, na ordem do fluxo do usuário.
- Não use PostgreSQL, eFiscaliza ou Ibama reais. Substitua handlers e serviços com `monkeypatch` no ponto de uso.
- Nos testes de navegador, o servidor roda no mesmo processo: o `monkeypatch` do teste vale para ele. Preencha os campos pelo rótulo (`get_by_label`) ou pelo `id`, nunca pelo `name`, para que o teste sobreviva à troca dos nomes. A internet fica bloqueada e um erro de JavaScript reprova o teste.

## 4. Fixtures e auxiliares compartilhados

- [tests/conftest.py](../../../tests/conftest.py) oferece `sign_in(role, team, events, fiscal_id)`, que devolve um cliente identificado com as permissões pedidas. Não monte `EventPermissions` nem cabeçalhos de identidade nos arquivos. O fixture `login` de cada arquivo chama `sign_in` e só acrescenta os dados do módulo.
- [tests/html_page.py](../../../tests/html_page.py) oferece `HtmlPage(html, within=None)`, que lê a página pelo que o usuário vê:
  - `text` (sem o que está oculto ou num `<details>` fechado), `links` (com a query string), `link_targets` e `buttons` (pelo nome acessível), `button_forms` (o formulário que cada botão envia), `forms`, `statuses`, `alerts`, `menus` e `current`;
  - `fields` (valores que cada campo mostra, pelo `name` ou, sem ele, pelo `id`), `options` (das listas, dos rádios e dos botões com `name`), `required`, `disabled_fields` e `hidden_fields`;
  - `data` e `data_values(atributo)`, os dados que a página entrega ao JavaScript em atributos `data-*`;
  - com `within`, só a região de um `id`, como o aviso (`within="aviso"`) ou o seletor do cabeçalho (`within="evento"`).
- Um fixture só vai para o `conftest.py` quando dois ou mais arquivos o usam.
- Bancos falsos em memória (`InMemoryDb`, `FakeDb`) ficam no arquivo que os usa.

## 5. Escrita

- **Docstrings:** escreva uma frase que diga o que o teste garante. Acrescente uma segunda frase só quando a regra não for óbvia. Em `tests/`, as docstrings dispensam as seções `Args:` e `Returns:` da skill-coding, inclusive em fixtures e auxiliares.
- **Tabelas:** prefira `pytest.mark.parametrize` a copiar um teste, e use `ids=` quando os valores forem ilegíveis.
- **Um caminho por teste:** não escreva `if` que dependa do parâmetro dentro do teste. Se os casos pedem conferências diferentes, separe-os em dois testes.
- **Mensagens:** confira a frase que o usuário lê, com `match=` ou `in page.text`, e não a marcação em volta dela.
- **Recusas:** confira também que nada foi gravado, seja pelo mock da gravação não chamado, seja pelo banco falso inalterado.

## 6. O que não testar

- Marcação HTML, como classes CSS, ids, ordem das tags e nomes de estáticos com versão. O que o usuário vê, o que o formulário envia e o que a página entrega ao JavaScript se conferem pelo `HtmlPage`. A exceção é o desenho SVG das etiquetas, que é o próprio produto: ele se confere direto na macro `label_svg` ou na prévia.
- O texto do SQL gerado. Confira o filtro passado ao `DbHandler` ou o resultado.
- O comportamento do FastAPI ou do Pydantic, como a validação dos tipos de parâmetro.
- Funcionalidades removidas.
- Detalhes privados que a regra pública já cobre.

Os testes antigos que conferem o texto do SQL são ajustados quando forem alterados por outro motivo.

## 7. Antes de concluir

- Os testes da regra alterada acompanham a mudança, e os da funcionalidade removida foram apagados.
- Toda rota nova que grava está na tabela de `test_access.py`.
- Nenhum teste novo confere marcação HTML ou texto de SQL.
- `uv run pytest -q` e `uvx ruff check` passaram.
