---
name: skill-devbackend
description: Define onde e como organizar o código de backend do appEventos (Python/FastAPI, acesso ao PostgreSQL pelo DbHandler, esquema SQL, testes e scripts de shell). Indica a área de `src/web/` e o módulo de `src/modules/` de cada trecho, como dividir uma funcionalidade entre models, handler, operação, formulário e rota, a ordem do conteúdo nos arquivos e as regras de acesso ao banco. Deve ser consultada ao criar, mover ou dividir rotas, módulos, handlers, consultas SQL, testes ou scripts.
---

# Organização do backend do appEventos

Nomes e glossário estão no [AGENTS.md](../../../AGENTS.md); estilo, docstrings e exceções, na [skill-coding](../skill-coding/SKILL.md). O mapa atual dos arquivos está no [README](../../../README.md#organização-de-src).

## 1. Duas divisões complementares

- **`src/web/` por área da interface**, espelhando a barra superior. Cada área reúne `router.py`, `templates/` e `static/`:
  - `layout/`: o que aparece em todas as páginas (página inicial, cabeçalho, seletor de evento, menu do usuário e avisos);
  - `registration/`: menu Cadastro;
  - `query/`: menu Consulta;
  - `tickets/`: menu Tickets, criado com o primeiro código;
  - `forms/`: formulários usados por mais de um menu (`<funcionalidade>_form.py`, o template e o JS do formulário).
- **`src/modules/` por entidade do domínio** (`events`, `tagging`, `fiscais`, `session`). Cadastro e Consulta usam as mesmas regras, por isso a lógica não se divide por menu.

As dependências seguem um único sentido: `web` → `modules` → `utils`/`infra`. Nada em `modules/` importa de `web/`.

| Peça | Local | Faz | Não faz |
|---|---|---|---|
| Rota | `src/web/<área>/router.py` | Lê parâmetros HTTP, confere sessão e evento de trabalho, chama a operação, traduz o erro em status e responde com `render_page`. | SQL, regras de negócio ou `TemplateResponse` direto. |
| Formulário compartilhado | `src/web/forms/<funcionalidade>_form.py` | Monta o contexto do formulário para cadastro e consulta. | Validação de negócio. |
| Operação | `src/modules/<entidade>/<entidade>_<operação>.py` | Valida, aplica as regras e traduz `psycopg.Error` no erro da funcionalidade. | SQL e objetos HTTP. |
| Handler | `src/modules/<entidade>/<entidade>_handler.py` | Lê e grava pelo `DbHandler` (seção 4). | Regras de negócio. |
| Tipos | `src/modules/<entidade>/models.py` | Formulário (`BaseModel`), exceção, uma dataclass por tabela gravada (`TABLE`, `columns()`) e limites `MAX_*`. | Acesso ao banco. |
| Integração | `src/utils/<serviço>_api.py` | Funções de acesso a um serviço externo, com timeout e credenciais em `src/.secret/`. | Regras do appEventos. |
| Infraestrutura | `src/infra/` | `DbHandler`, `EventsDb` e depurador. | Conhecimento do domínio. |

`main.py` registra os roteadores e publica cada `src/web/<área>/static/` em `/static/<área>`. `rendering.py` carrega cada `src/web/<área>/templates/` com o prefixo da área (`query/event_query.html`). Uma área nova é reconhecida pelas próprias pastas; basta incluir o roteador em `main.py`.

## 2. Criar uma funcionalidade

A funcionalidade de teste e etiquetagem é a referência: `modules/tagging/`, `web/forms/tagging_form.py` e as seções correspondentes nos roteadores de `registration` e `query`. Crie só as peças necessárias, nesta ordem:

1. Confira a regra no [REGRAS.md](../../REGRAS.md).
2. Crie `src/modules/<entidade>/` com `__init__.py` (docstring de uma linha), `models.py`, o handler e a operação. Cada classe tem o nome do arquivo (`tagging_registration.py` → `TaggingRegistration`). Uma operação com ciclo de vida próprio ganha um arquivo próprio (`event_summary.py`, `event_access.py`).
3. Abra uma seção `# --- Assunto ---` no `router.py` de cada menu envolvido. Não crie um roteador por funcionalidade.
4. Se o formulário servir a mais de um menu, coloque-o em `src/web/forms/`.
5. Crie templates e estáticos conforme a [skill-devfrontend](../skill-devfrontend/SKILL.md).
6. Crie `tests/test_<funcionalidade>.py` (seção 6).
7. Atualize o mapa do README.

## 3. Ordem dentro dos arquivos

- **Módulos Python:** docstring de uma frase; imports em três grupos (biblioteca padrão, externos e `src.`, sempre absolutos); constantes privadas, com comentário quando o valor vier de um limite externo; a classe pública.
- **Classes:** métodos públicos agrupados por `# --- Assunto ---`, na ordem `list_`/`get_`/`find_` → `insert_`/`register` → `update` → `delete`. Os privados ficam no fim, na ordem em que são chamados.
- **Roteadores:** `router = APIRouter(...)`; a rota do menu; uma seção por funcionalidade, na ordem do menu, com GET da página, POST e endpoints JSON (`lookup_*`). Cada rota segue a ordem **coleta → manipulação → ação**, e cada função faz um só desses papéis: **coleta** lê do banco ou de um serviço e devolve os dados, ou `None` se falhar, sem decidir a resposta (`tagging_form_data`, `event_form_data`); **manipulação** converte, valida e monta o contexto a partir do que recebe, sem ler o banco nem alterar a sessão (`tagging_form_context`, `_<assunto>_context`); **ação** fica com a rota: retirar o aviso da sessão, decidir o status, gravar, chamar `render_page` ou redirecionar. Não crie wrappers `_render_*`. As funções privadas da seção ficam no fim da própria seção.
- **Dividir arquivos:** divida quando o arquivo misturar operações independentes, ou proponha a divisão quando passar de cerca de 500 linhas. Não crie `helpers.py`, `common.py` ou `utils.py` genéricos. Código de duas funcionalidades fica com a dona do dado; código só técnico vai para `src/infra/`.
- **Mover código:** atualize imports, os alvos de `monkeypatch` nos testes, os nomes de templates e o README.

## 4. Banco de dados: sempre pelo `DbHandler`

[`src/infra/db_handler.py`](../../../src/infra/db_handler.py) é a única porta para o PostgreSQL. Ele cuida de conexão, transações, composição segura de SQL e CRUD parametrizado. `EventsDb` ([`src/infra/events_db.py`](../../../src/infra/events_db.py)) o configura para o esquema `SC_EVENTOS`.

- Todo acesso ao banco fica em uma classe `<Entidade>Handler(EventsDb)`. Rotas, operações e integrações não abrem conexão nem cursor e não importam `psycopg.sql`.
- Use os métodos estruturados: `_select_row`, `_select_batch`, `_select_aggregate`, `_insert_row`/`_insert_batch`, `_update_row`/`_update_batch`, `_delete_row`/`_delete_batch`, `_upsert_row`/`_upsert_batch`/`_upsert_lower`. Filtros são dicionários `coluna__operador` (`eq`, `ne`, `lt`, `gt`, `lte`, `gte`, `like`, `ilike`, `lower_eq`, `trim_ne`, `between`, `in`, `not_in`); o `DbHandler` cita os nomes e vincula os valores.
- Use `_select_raw` e `_execute` somente para o que o CRUD não cobre (JOIN, CTE, agregação composta). Monte a consulta com `psycopg.sql` (`sql.SQL`, `sql.Identifier`) e passe todos os valores em `params`.
- **Nunca** monte SQL com f-string, `+`, `%` ou `.format()` a partir de valores, nem receba nomes de coluna ou tabela vindos do usuário. Isso impede SQL injection.
- Gravações relacionadas ficam dentro de `with self._unit_of_work():`. Não envie `BEGIN`/`COMMIT` pelo SQL.
- Se faltar uma capacidade genérica, como um operador novo, proponha estender o `DbHandler` em vez de escrever SQL cru no handler.
- Nomes de tabelas e colunas, inclusive as chaves de `DbRow`, ficam como no banco (`TB_EVENTO`, `ID_FISCAL`).

## 5. Esquema do banco

- [`install/postgres/0001_novobd.sql`](../../../install/postgres/0001_novobd.sql) é a fonte do esquema `SC_EVENTOS`. Ele cria o banco do zero ou atualiza um banco existente, em uma única transação.
- Toda mudança de estrutura (tabela, coluna, índice, restrição ou domínio) também entra nesse arquivo, de forma idempotente (`IF NOT EXISTS` ou blocos com verificação), para que uma instalação nova reproduza o banco em uso.
- Aplicar a mudança no banco em execução exige autorização e segue o [guia do PostgreSQL](../../../install/appEventos-postgres/README.md). Nunca apague tabelas, colunas ou registros sem autorização.

## 6. Testes

- Use um arquivo por funcionalidade em `tests/`, sem subpastas (`test_<funcionalidade>.py`). Integrações têm arquivo próprio (`test_efiscaliza_api.py`).
- Teste pelas rotas com `TestClient(app)`. Substitua handlers e serviços com `monkeypatch` no ponto de uso, sem PostgreSQL, eFiscaliza ou Ibama reais.
- Coloque constantes e fixtures no início do arquivo e os testes na ordem do fluxo do usuário.

## 7. Scripts fora de `src`

| Tipo | Local | Convenção |
|---|---|---|
| Operação do contêiner | `shell/` | Bash com `set -Eeuo pipefail`, nome em português no formato verbo-alvo (`reiniciar-fastapi.sh`), subcomandos como argumento e comentário inicial. |
| Instalação | `install/appEventos-*/` | Ver [skill-architecture](../skill-architecture/SKILL.md). |
| Esquema e carga | `install/postgres/` | Seção 5. |
| Script Python permanente | Não há pasta hoje. | Proponha `scripts/` e confirme antes de criá-la. |

`_legacy/` e `referencias/` servem só para consulta. Arquivos temporários seguem a skill-coding (Código temporário).

## 8. Antes de concluir

- Não há SQL fora dos handlers nem valores interpolados em SQL.
- Não há regra de negócio nas rotas.
- Nada em `modules/` importa de `web/`.
- O `0001_novobd.sql` acompanha qualquer mudança de esquema.
- O README está atualizado, e `uv run pytest -q` passou.
