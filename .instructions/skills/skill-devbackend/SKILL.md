---
name: skill-devbackend
description: Define onde e como organizar o código de backend do appEventos (Python/FastAPI, acesso ao PostgreSQL pelo DbHandler, esquema SQL e scripts de shell). Indica o módulo de `src/modules/` e a pasta espelho em `src/web/` de cada trecho, como dividir uma funcionalidade entre models, handler, operação, formulário e rota, a ordem do conteúdo nos arquivos e as regras de acesso ao banco. Deve ser consultada ao criar, mover ou dividir rotas, módulos, handlers, consultas SQL ou scripts. Os testes seguem a skill-testing.
---

# Organização do backend do appEventos

Nomes e glossário estão no [AGENTS.md](../../../AGENTS.md); estilo, docstrings e exceções, na [skill-coding](../skill-coding/SKILL.md). O mapa atual dos arquivos está no [README](../../../README.md#organização-de-src).

## 1. Organização: `modules/` e o espelho em `web/`

- **`src/modules/` por entidade do domínio** (`events`, `tagging`, `emissions`, `issues`, `utes`, `tickets`, `fiscais`, `session`, `arts`). Cadastro e Consulta usam as mesmas regras, por isso a lógica não se divide por menu.
- **`src/web/` espelha `src/modules/`**: cada módulo que tem tela ganha uma pasta com o mesmo nome, reunindo `router.py`, o `<funcionalidade>_form.py` ou `<funcionalidade>_pages.py` (se houver), `templates/` e `static/`. O mesmo `router.py` traz as rotas de Cadastro e de Consulta do módulo:
  - `layout/`: o que é comum a todas as páginas, sem regra de nenhum módulo: página inicial, cabeçalho, seletor de evento, menu do usuário, avisos, os menus Cadastro e Consulta (`/cadastro`, `/consulta` e os layouts deles), `rendering.py` e o CSS comum aos formulários e às listas;
  - `events/`: evento e grupo de eventos, com os lotes e a arte das etiquetas, que aparecem nas telas deles;
  - `tagging/`: teste e etiquetagem;
  - `emissions/` e `issues/`: emissão suspeita e incidente;
  - `utes/`: autorizações de Uso Temporário do Espectro;
  - `fiscais/`: menu Fiscais, diretório e perfis elevados, só nos modos Administrador e Desenvolvedor;
  - `tickets/`: menu Tickets, o tratamento das emissões suspeitas e dos incidentes.
- Módulos sem tela própria (`session`, `arts`, `common`) não têm pasta em `web/`.
- **`src/modules/common/`** guarda as tabelas gravadas por mais de um módulo, cada uma com sua classe em `models.py` e seu handler: entidade (`EntityHandler`), responsável (`ResponsibleHandler`), frequência emitida e a base dos anexos (`Attachment`, lidos por `AttachmentHandler`). O teste, a emissão e o incidente são **registros do evento** e têm as mesmas etapas, escritas uma vez: `Record` (dados), `RecordRegistration` (regras) e `RecordHandler` (gravação); cada módulo só define o que tem de próprio. Também guarda o que vem junto com essas tabelas: os campos do formulário (`EntityFormData`), as regras (`EntityRegistration`, `AttachmentFiles`), a base das operações (`Registration`) e o erro base (`RegistrationError`). O ticket também: a emissão e o incidente abrem um ao serem gravados (`TicketOpeningHandler`). O município (`MunicipalityHandler`), só lido, também fica ali: serve à emissão e ao incidente. Não é pasta de utilitários: só entra uma tabela quando um segundo módulo passa a gravá-la.

As dependências seguem um único sentido: `web` → `modules` → `utils`/`infra`. Nada em `modules/` importa de `web/`.

| Peça | Local | Faz | Não faz |
|---|---|---|---|
| Rota | `src/web/<módulo>/router.py` | Lê parâmetros HTTP, confere sessão e evento de trabalho, chama a operação, traduz o erro em status e responde com `render_page`. | SQL, regras de negócio ou `TemplateResponse` direto. |
| Formulário | `src/web/<módulo>/<funcionalidade>_form.py` | Monta o contexto do formulário para cadastro e consulta. | Validação de negócio. |
| Telas de registro | `src/web/<módulo>/<funcionalidade>_pages.py` | Herda `RecordPages` (`web/common/record_pages.py`) e informa o que muda no teste, na emissão ou no incidente. | Repetir as etapas da base. |
| Operação | `src/modules/<entidade>/<entidade>_<operação>.py` | Valida, aplica as regras e traduz `psycopg.Error` no erro da funcionalidade. | SQL e objetos HTTP. |
| Handler | `src/modules/<entidade>/<entidade>_handler.py` | Lê e grava pelo `DbHandler` (seção 5). | Regras de negócio. |
| Tipos | `src/modules/<entidade>/models.py` | Formulário (`BaseModel`), exceção, uma dataclass por tabela gravada (`TABLE`, `columns()`, e `from_row()` quando a linha lida vira objeto) e limites `MAX_*` (seção 4). | Acesso ao banco. |
| Integração | `src/utils/<serviço>_api.py` | Funções de acesso a um serviço externo, com timeout e credenciais em `src/.secret/`. | Regras do appEventos. |
| Infraestrutura | `src/infra/` | `DbHandler`, `EventsDb` e depurador. | Conhecimento do domínio. |

`main.py` registra os roteadores e publica cada `src/web/<pasta>/static/` em `/static/<pasta>`. `layout/rendering.py` carrega cada `src/web/<pasta>/templates/` com o prefixo da pasta (`events/event_list.html`). Uma pasta nova é reconhecida pelos próprios `templates/` e `static/`; basta incluir o roteador em `main.py`, na ordem dos menus.

## 2. Criar uma funcionalidade

Para um registro do evento, a referência é o incidente, o mais simples dos três: `modules/issues/` e `web/issues/`, sobre as bases de `common/`. Para as demais, a UTE: `modules/utes/` e `web/utes/`. Crie só as peças necessárias, nesta ordem:

1. Confira a regra no [REGRAS.md](../../REGRAS.md).
2. Crie `src/modules/<entidade>/` com `__init__.py` (docstring de uma linha), `models.py`, o handler e a operação. Cada classe tem o nome do arquivo (`tagging_registration.py` → `TaggingRegistration`). Uma operação com ciclo de vida próprio ganha um arquivo próprio (`event_access.py`, `event_filters.py`).
3. Crie `src/web/<módulo>/` com `__init__.py` e `router.py`, com as seções `# --- Cadastro ---` e `# --- Consulta ---`, e inclua o roteador em `main.py`. Uma funcionalidade nova de um módulo existente ganha uma seção no `router.py` dele, ou um roteador próprio se o arquivo passar de cerca de 500 linhas (`events/group_router.py`).
4. O formulário usado no Cadastro e na Consulta fica em `src/web/<módulo>/<funcionalidade>_form.py`, com o template em `templates/partials/` e o JS em `static/`, na mesma pasta.
5. Crie templates e estáticos conforme a [skill-devfrontend](../skill-devfrontend/SKILL.md).
6. Crie os testes conforme a [skill-testing](../skill-testing/SKILL.md).
7. Atualize o mapa do README.

## 3. Ordem dentro dos arquivos

- **Módulos Python:** docstring de uma frase; imports em três grupos (biblioteca padrão, externos e `src.`, sempre absolutos); constantes privadas, com comentário quando o valor vier de um limite externo; a classe pública.
- **Classes:** métodos públicos agrupados por `# --- Assunto ---`, na ordem `list_`/`get_`/`find_` → `insert_`/`register` → `update` → `delete`. Os privados ficam no fim, na ordem em que são chamados.
- **Roteadores:** `router = APIRouter(...)`; uma seção por tela, primeiro as do Cadastro e depois as da Consulta, com GET da página, POST e endpoints JSON (`lookup_*`). Cada rota segue a ordem **coleta → manipulação → ação**, e cada função faz um só desses papéis: **coleta** lê do banco ou de um serviço e devolve os dados, ou `None` se falhar, sem decidir a resposta (`tagging_form_data`, `event_form_data`); **manipulação** converte, valida e monta o contexto a partir do que recebe, sem ler o banco nem alterar a sessão (`tagging_form_context`, `_<assunto>_context`); **ação** fica com a rota: retirar o aviso da sessão, decidir o status, gravar, chamar `render_page` ou redirecionar. Não crie wrappers `_render_*`. O aviso da página seguinte se grava com `notify` (`web/common/notices.py`), e os ids usam `PathId` e `QueryId` (`web/common/parameters.py`). As funções privadas da seção ficam no fim da própria seção.
- **Dividir arquivos:** divida quando o arquivo misturar operações independentes, ou proponha a divisão quando passar de cerca de 500 linhas. Não crie `helpers.py`, `common.py` ou `utils.py` genéricos. Código de duas funcionalidades fica com a dona do dado; uma tabela gravada por dois módulos vai para `src/modules/common/`; código só técnico vai para `src/infra/`.
- **Mover código:** atualize imports, os alvos de `monkeypatch` nos testes, os nomes de templates e o README.

## 4. Objetos do cadastro: formulário → objetos → handler

- O formulário chega como `<Módulo>FormData` (`BaseModel`), com os valores em texto e os nomes do HTML. Ele não é tabela.
- O `FormData` de um formulário com entidade herda `EntityFormData`; a operação herda `Registration` (com `error = <Módulo>Error`) e delega a entidade e os responsáveis a `EntityRegistration(<Módulo>Error)`. Os anexos usam uma subclasse de `AttachmentFiles` com a classe da tabela, a pasta, o nome do registro e o erro (`TaggingAttachments`).
- A operação (`<entidade>_registration.py`) valida o `FormData` e monta **uma dataclass `frozen` por tabela**: `TaggingTest`, `Entity`, `Responsible`, `EmittedFrequency`, `TaggingLabel`... Os atributos seguem a regra de nomes do [AGENTS.md](../../../AGENTS.md#atributos-que-espelham-colunas). Erro de validação levanta `<Módulo>Error` (`TaggingError`, `EventError`), subclasse de `RegistrationError`.
- O objeto principal é **dono dos filhos**: `TaggingTest` leva `entity`, `responsibles`, `frequencies`, `labels`, `fiscais` e `attachments`. Não há classe `Record` à parte.
- Cada objeto sabe virar colunas (`columns()`) e, quando é lido para validar, nascer de uma linha (`from_row()`). Ele **não** grava a si mesmo: quem grava é o handler, dentro de `_unit_of_work()`, porque o objeto e os filhos entram juntos ou não entram.
- O ID do pai só existe depois do INSERT: `columns()` do filho recebe esse ID (`TaggingLabel.columns(tagging_test_id)`), ou o handler cria uma cópia com `dataclasses.replace`.
- **Handlers por tabela, uma transação:** o handler do módulo herda os handlers das tabelas comuns (`class TaggingHandler(RecordHandler, LabelArtReader)`). Assim, `save_entity` e `link_responsibles` rodam na mesma conexão do teste.
- As leituras para tela e consulta continuam devolvendo `DbRow`; só viram objeto quando a regra precisa (`Entity.from_row` na validação).

## 5. Banco de dados: sempre pelo `DbHandler`

[`src/infra/db_handler.py`](../../../src/infra/db_handler.py) é a única porta para o PostgreSQL. Ele cuida de conexão, transações, composição segura de SQL e CRUD parametrizado. `EventsDb` ([`src/infra/events_db.py`](../../../src/infra/events_db.py)) o configura para o esquema `SC_EVENTOS`.

- Todo acesso ao banco fica em uma classe `<Entidade>Handler(EventsDb)`. Rotas, operações e integrações não abrem conexão nem cursor e não importam `psycopg.sql`.
- Use os métodos estruturados: `_select_row`, `_select_batch`, `_select_aggregate`, `_insert_row`/`_insert_batch`, `_update_row`/`_update_batch`, `_delete_row`/`_delete_batch`, `_upsert_row`/`_upsert_batch`/`_upsert_lower`. Filtros são dicionários `coluna__operador` (`eq`, `ne`, `lt`, `gt`, `lte`, `gte`, `like`, `ilike`, `lower_eq`, `trim_ne`, `between`, `in`, `not_in`); o `DbHandler` cita os nomes e vincula os valores.
- Use `_select_raw` e `_execute` somente para o que o CRUD não cobre (JOIN, CTE, agregação composta). Monte a consulta com `psycopg.sql` (`sql.SQL`, `sql.Identifier`) e passe todos os valores em `params`.
- **Nunca** monte SQL com f-string, `+`, `%` ou `.format()` a partir de valores, nem receba nomes de coluna ou tabela vindos do usuário. Isso impede SQL injection.
- Gravações relacionadas ficam dentro de `with self._unit_of_work():`. Não envie `BEGIN`/`COMMIT` pelo SQL.
- Se faltar uma capacidade genérica, como um operador novo, proponha estender o `DbHandler` em vez de escrever SQL cru no handler.
- Nomes de tabelas e colunas, inclusive as chaves de `DbRow`, ficam como no banco (`TB_EVENTO`, `ID_FISCAL`).

## 6. Esquema do banco

- [`install/postgres/0001_novobd.sql`](../../../install/postgres/0001_novobd.sql) é a fonte do esquema `SC_EVENTOS`. Ele cria o banco do zero ou atualiza um banco existente, em uma única transação.
- Toda mudança de estrutura (tabela, coluna, índice, restrição ou domínio) também entra nesse arquivo, de forma idempotente (`IF NOT EXISTS` ou blocos com verificação), para que uma instalação nova reproduza o banco em uso.
- Aplicar a mudança no banco em execução exige autorização e segue o [guia do PostgreSQL](../../../install/appEventos-postgres/README.md). Nunca apague tabelas, colunas ou registros sem autorização.

## 7. Testes

Onde ficam, o que testar em cada camada e como escrevê-los estão na [skill-testing](../skill-testing/SKILL.md).

## 8. Scripts fora de `src`

| Tipo | Local | Convenção |
|---|---|---|
| Operação do contêiner | `shell/` | Bash com `set -Eeuo pipefail`, nome em português no formato verbo-alvo (`reiniciar-fastapi.sh`), subcomandos como argumento e comentário inicial. |
| Instalação | `install/appEventos-*/` | Ver [skill-architecture](../skill-architecture/SKILL.md). |
| Esquema e carga | `install/postgres/` | Seção 6. |
| Script Python permanente | Não há pasta hoje. | Proponha `scripts/` e confirme antes de criá-la. |

`_legacy/` e `referencias/` servem só para consulta. Arquivos temporários seguem a skill-coding (Código temporário).

## 9. Antes de concluir

- Não há SQL fora dos handlers nem valores interpolados em SQL.
- Não há regra de negócio nas rotas.
- Nada em `modules/` importa de `web/`.
- O `0001_novobd.sql` acompanha qualquer mudança de esquema.
- O README está atualizado, e `uv run pytest -q` passou.
