# AppEventos

Aplicação web em FastAPI e Jinja2 para a fiscalização de grandes eventos pela Anatel. Em cada evento, a equipe registra testes e etiquetagem de equipamentos, emissões suspeitas, incidentes e autorizações de Uso Temporário do Espectro (UTE), e trata os problemas em tickets. Os dados ficam no PostgreSQL, e os anexos, numa pasta do servidor.

O usuário é identificado pelos cabeçalhos `X-User-*` da infraestrutura corporativa. A aplicação também consulta o eFiscaliza (ações de inspeção), o Ibama (município das coordenadas) e o SEI (atos de UTE). As regras de negócio estão em [REGRAS.md](.instructions/REGRAS.md), e a implantação, nos guias do [contêiner FastAPI](install/appEventos-fastAPI/README.md) e do [PostgreSQL](install/appEventos-postgres/README.md).

## Executar localmente

Com `uv`, execute na raiz do repositório (o `uv` usa a versão do Python fixada em `.python-version`):

```bash
uv sync
uv run uvicorn src.main:app --host 127.0.0.1 --port 8001 --reload --reload-dir src
```

Abra `http://127.0.0.1:8001`. O banco precisa ter o esquema `SC_EVENTOS`; a instalação e a carga inicial estão no [guia do PostgreSQL](install/appEventos-postgres/README.md).

Todas as variáveis de ambiente são opcionais:

| Variável | Para que serve | Sem ela |
| --- | --- | --- |
| `DATABASE_URL` | Conexão ao PostgreSQL, como `postgresql+psycopg://usuario:senha@host:5432/DB_EVENTOS` | Usa o endereço de `src/config.py` e o `user` e o `password` de `src/.secret/.secret_db`, um arquivo JSON |
| `SESSION_SECRET` | Assina o cookie de sessão e o comprovante da ação de inspeção | Uma chave nova a cada início: reiniciar o servidor descarta o evento escolhido e o modo em uso |
| `APPEVENTOS_ATTACHMENTS_PATH` | Pasta dos anexos | `/var/lib/appeventos/anexos` |
| `EFISCALIZA_CA_FILE` | Arquivo PEM da CA interna usada pelo eFiscaliza | `src/.secret/efiscaliza-ca.pem`, se existir |

### Depurar no VS Code

Abra a pasta `/appEventos/AppEventos` (no contêiner, pelo Remote-SSH na porta 9087), e não `/appEventos`: o VS Code só lê o `.vscode` da pasta aberta. Em *Executar e Depurar*:

- **FastAPI (depuração)** sobe um Uvicorn separado em `127.0.0.1:8001`, que o VS Code encaminha para a sua máquina. O serviço da porta 9088 continua no ar.
- **FastAPI (depuração com recarga)** reinicia a cada alteração em `src`.
- **Pytest (arquivo aberto)** depura o arquivo de teste aberto. O painel *Testes* também oferece *Depurar teste* em cada caso.

O servidor de depuração recebe as requisições sem passar pelo NGINX. Sem os cabeçalhos `X-User-Name` e `X-User-Email`, o usuário aparece como anônimo e o cadastro fica bloqueado.

Para depurar o próprio serviço da porta 8080, que recebe as requisições reais da 9088 com a identidade do usuário, não rode o `main.py` nem pare o processo: o supervisor encerra o contêiner quando o Uvicorn sai sem pedido de reinício. Em vez disso:

1. No terminal do contêiner, execute `shell/depurar-fastapi.sh ligar`. O Uvicorn reinicia com o depurador aguardando em `127.0.0.1:5678`.
2. No VS Code, inicie **Anexar ao FastAPI (8080)** e marque os pontos de parada.
3. Use a aplicação pela porta 9088 normalmente.
4. Ao terminar, execute `shell/depurar-fastapi.sh desligar`.

O depurador fica desligado por padrão e só aceita conexões de dentro do contêiner.

## Organização de `src`

```text
src/
├── main.py                 # Cria o app, registra os roteadores e publica /static/<pasta>
├── config.py               # Configuração compartilhada da aplicação
├── web/                    # Interface: a moldura comum e uma pasta por módulo de src/modules
│   ├── layout/             # Comum a todas as páginas
│   │   ├── router.py       # Escolha do evento (Início), cabeçalho (evento escolhido e modo) e menus Cadastro e Consulta
│   │   ├── rendering.py    # render_page: única saída HTML; templates nomeados pela pasta
│   │   ├── header.py       # Contexto do cabeçalho de todas as páginas
│   │   ├── work_event.py   # Evento escolhido: consulta (qualquer um) e registro (equipe); eventos da página inicial
│   │   ├── templates/      # base, index (Início) e as molduras registration_layout e query_layout (menus); partials/: header, side_menu, user_menu, event_select, event_options, work_event_picker, map_picker e os diálogos (notice_dialog, loading_dialog)
│   │   └── static/         # Temas, layout-22.css, forms-20.css (formulários), query-5.css (listas da Consulta), app-15.js, map-picker-4.js (ponto no mapa), editable-list-1.js (lápis das listas), fontes e imagens
│   ├── common/             # O que o teste, a emissão, o incidente e a UTE compartilham
│   │   ├── router.py       # Buscas de entidades e responsáveis
│   │   ├── record_pages.py # Telas de cadastro e de consulta dos três registros; cada módulo preenche o que muda
│   │   ├── record_form.py  # Entidade, responsáveis, município, anexos e números no formato da tela
│   │   ├── access.py       # Quem é o usuário da sessão e o que ele pode
│   │   ├── notices.py      # notify: aviso mostrado na página seguinte
│   │   ├── parameters.py   # Ids recebidos no caminho e na consulta
│   │   ├── attachment_uploads.py # Arquivos de anexo enviados com o formulário
│   │   ├── attachment_responses.py # Entrega do arquivo do anexo e da miniatura
│   │   ├── templates/      # record_new, record_list e record_detail: bases das páginas dos três registros, estendidas em cada módulo; partials/: record_form, os painéis dele (fiscais, frequências, local, situação e anexos), municipality_field, placed_record_card (cartão da emissão e do incidente) e entity_fields
│   │   └── static/         # record-form-12.js: fiscais, entidade, responsáveis e frequências; attachments-1.js: painel de anexos; municipality-3.js: município pelo ponto (Ibama)
│   ├── events/             # Evento e grupo de eventos (modules/events), com os lotes e a arte das etiquetas
│   │   ├── router.py       # Página do evento (/eventos/<id>), cadastro, consulta e buscas (município, ação)
│   │   ├── group_router.py # Cadastro e consulta de grupo de eventos
│   │   ├── label_router.py # Lotes e arte das etiquetas, na página do evento e na do grupo
│   │   ├── event_detail.py # Acesso, leitura e contexto comuns aos três roteadores
│   │   ├── event_overview.py # Dados da página de um evento e resumo do grupo
│   │   ├── event_form.py   # Monta o formulário de evento e converte o evento gravado em campos
│   │   ├── label_images.py # Arquivos de etiqueta enviados com os formulários
│   │   ├── templates/      # event_overview (página do evento), event_list, event_detail (ficha e edição), event_new, event_new_choice, event_gate (quem pode cadastrar), event_group_overview (página do grupo), event_group_list, event_group_new, event_group_edit e label_art_edit; partials/: event_form, event_card, event_group_card, event_delete_dialog, event_label_batches, label_svg (desenho da etiqueta), label_cards, label_fields e label_preview
│   │   └── static/         # event-form-11.js, label-fields-10.js, event-group-batches-3.js, event-overview-3.js (mapa) e event-overview-11.css
│   ├── tagging/            # Teste e etiquetagem (modules/tagging)
│   │   ├── router.py       # Cadastro e consulta do teste, buscas e anexos
│   │   ├── tagging_pages.py # O que as telas do teste têm de próprio
│   │   ├── label_query.py  # Consulta de etiqueta: de qual equipamento é o número e quais já foram usadas
│   │   ├── templates/      # tagging_new, tagging_list, tagging_detail e label_query (consulta de etiqueta); partials/: tagging_form e tagging_card (cartão da lista)
│   │   └── static/         # tagging-form-17.js: etiquetas, homologação, tipo "Outros" e UTE; label-query-7.css
│   ├── emissions/          # Emissão suspeita (modules/emissions)
│   │   ├── router.py       # Cadastro e consulta da emissão e anexos
│   │   ├── emission_pages.py # O que as telas da emissão têm de próprio
│   │   └── templates/      # emission_new, emission_list e emission_detail; partials/: emission_form
│   ├── issues/             # Incidente (modules/issues)
│   │   ├── router.py       # Cadastro e consulta do incidente e anexos
│   │   ├── issue_pages.py  # O que as telas do incidente têm de próprio
│   │   └── templates/      # issue_new, issue_list e issue_detail; partials/: issue_form
│   ├── tickets/            # Menu Tickets (modules/tickets)
│   │   ├── router.py       # Lista, abertura, edição e tratamento
│   │   ├── ticket_form.py  # Dados do formulário, cartões da lista e histórico
│   │   ├── templates/      # ticket_layout (moldura), ticket_list, ticket_new, ticket_edit e ticket_detail; partials/: ticket_form
│   │   └── static/css/     # tickets-3.css
│   ├── utes/               # UTE (modules/utes)
│   │   ├── router.py       # Leitura do ato, cadastro, consulta, edição e exclusão
│   │   ├── ute_views.py    # Dados do formulário e da consulta; comparação com o teste e a emissão
│   │   ├── templates/      # ute_new, ute_list e ute_detail; partials/: ute_form, ute_authorized, ute_comparison (teste e emissão) e ute_field (campo UTE do teste e da emissão)
│   │   └── static/         # css/utes-13.css, js/ute-form-7.js e js/ute-detail-3.js (consulta)
│   └── fiscais/            # Menu Fiscais (só nos modos Administrador e Desenvolvedor)
│       ├── router.py       # Diretório de fiscais e troca dos perfis elevados
│       ├── templates/      # fiscal_list (diretório de fiscais)
│       └── static/         # fiscais-3.css, fiscais-2.js
├── modules/                # Regras por entidade do domínio; src/web tem uma pasta para cada um com tela
│   ├── common/                     # Tabelas de mais de um módulo; sem tela própria
│   │   ├── models.py               # Entity, Responsible, EmittedFrequency, Attachment, Record, tickets, EntityFormData, RegistrationError e limites
│   │   ├── registration.py         # Base das operações de cadastro: campos obrigatórios, opcionais e de lista
│   │   ├── record_registration.py  # Base do cadastro e da edição de teste, emissão e incidente
│   │   ├── entity_registration.py  # Regras da entidade e dos responsáveis, com CPF/CNPJ; entidade opcional
│   │   ├── frequency_registration.py # Regras das frequências emitidas
│   │   ├── attachment_files.py     # Regras dos anexos: tipos, limites, arquivos na pasta e miniaturas
│   │   ├── entity_handler.py       # Entidades e perfis (TB_ENTIDADE)
│   │   ├── responsible_handler.py  # Responsáveis e vínculos com a entidade no evento
│   │   ├── attachment_handler.py   # Leitura dos anexos dos registros e dos tickets
│   │   ├── record_handler.py       # Base dos handlers dos três registros: filhos, frequências e anexos
│   │   ├── municipality_handler.py # Municípios para o local da emissão e do incidente
│   │   └── ticket_opening_handler.py # Abertura do ticket, na transação da emissão ou do incidente, e a situação deles
│   ├── emissions/                  # Emissão suspeita; a entidade é opcional (emissor não identificado)
│   │   ├── models.py               # Formulário, Emission (TB_EMISSAO_SUSPEITA), fiscal, anexo e erro
│   │   ├── emission_handler.py     # Listas do formulário e gravação da emissão; herda os handlers de common
│   │   ├── emission_registration.py # Regras próprias da emissão e exclusão
│   │   └── emission_attachments.py # Pasta e mensagens dos anexos da emissão
│   ├── issues/                     # Incidente; entidade e frequências opcionais
│   │   ├── models.py               # Formulário, Issue (TB_INCIDENTE), fiscal, anexo e erro
│   │   ├── issue_handler.py        # Listas do formulário, leitura e gravação do incidente; herda os handlers de common
│   │   ├── issue_registration.py   # Regras próprias do incidente
│   │   └── issue_attachments.py    # Pasta e mensagens dos anexos do incidente
│   ├── events/
│   │   ├── models.py               # Formulário, Event (TB_EVENTO), EventGroup, EventSummary, erro e permissões
│   │   ├── event_access.py         # Perfis disponíveis e eventos autorizados
│   │   ├── event_registration.py   # Validação, cadastro, edição, exclusão e reativação do evento
│   │   ├── event_group_registration.py  # Validação, cadastro e edição do grupo de eventos
│   │   ├── event_handler.py        # Leituras e transações do evento, do grupo e da equipe
│   │   ├── event_filters.py        # Filtros da lista de consulta: leitura e aplicação
│   │   ├── action_receipt.py       # Comprovante assinado da ação consultada
│   │   └── team_suggestion.py      # Sugestão de equipe a partir da ação
│   ├── fiscais/
│   │   ├── models.py               # Fiscal do diretório e erro da troca de perfis
│   │   ├── fiscal_handler.py       # Cadastro, sincronização, listagem e perfis de fiscais
│   │   ├── fiscal_directory.py     # Diretório e regras da troca de perfis elevados
│   │   ├── fiscal_filters.py       # Filtros do diretório: leitura e aplicação
│   │   └── user_profile.py         # Identidade lida dos cabeçalhos X-User-*
│   ├── arts/
│   │   ├── models.py               # LabelArt e erro da arte
│   │   ├── label_art_adapter.py    # Converte a arte enviada (SVG, PNG, JPG) ao padrão
│   │   ├── label_art_reader.py     # Leitura das artes dos lotes
│   │   ├── label_design.py         # Modelos de etiqueta da aplicação, com cor e texto
│   │   └── label_identity.py       # Aparência escolhida na tela: padrão, modelo ou arquivo
│   ├── session/
│   │   └── user_session.py         # Sessão HTTP, cookies e permissões do fiscal
│   ├── tickets/
│   │   ├── models.py               # Formulários, anexo e erro; as demais tabelas do ticket ficam em common/models.py
│   │   ├── ticket_attachments.py   # Pasta e regras dos anexos do tratamento
│   │   ├── ticket_handler.py       # Leitura, edição, mudança de situação e histórico
│   │   ├── ticket_registration.py  # Regras da abertura manual e da edição
│   │   └── ticket_workflow.py      # Regras do tratamento: comentário, relato, devolução, conclusão e reabertura
│   ├── utes/
│   │   ├── models.py               # Formulário, Ute (TB_UTE), estação, frequência e erro
│   │   ├── act_reader.py           # Lê o ato do SEI e propõe os valores do formulário
│   │   ├── ute_handler.py          # Leitura, gravação e exclusão
│   │   ├── ute_registration.py     # Regras do cadastro
│   │   └── ute_matching.py         # Frequências autorizadas que tocam uma medida
│   └── tagging/
│       ├── models.py               # Formulário, erro, TaggingTest e suas tabelas filhas, lotes
│       ├── label_batch_handler.py  # Acesso ao banco dos lotes de etiquetas
│       ├── label_batch_writer.py   # Gravação dos lotes, sem numerações sobrepostas
│       ├── label_art_registration.py # Troca da arte de um lote e dos do mesmo modelo
│       ├── label_models.py         # Localiza os lotes de um modelo, para as regras de cadastro e de arte
│       ├── label_ranges.py         # Validação das faixas, com prefixo
│       ├── label_search.py         # Etiqueta vista em campo: lotes e testes com o número
│       ├── label_batch_builder.py  # Faixas dos formulários viram lotes, com a aparência nos cadastros
│       ├── label_batch_registration.py # Regras da exclusão dos lotes
│       ├── tagging_attachments.py  # Anexos do teste: pasta, tabela e erro sobre as regras de common
│       ├── tagging_handler.py      # Acesso ao banco do teste; herda os handlers de common
│       └── tagging_registration.py # Regras do teste: validação, cadastro, edição e exclusão
├── utils/
│   ├── efiscaliza_api.py      # Consulta ações e seleções do eFiscaliza
│   ├── municipalities_api.py  # Consulta a malha municipal do Ibama
│   ├── sei_api.py             # Baixa os atos públicos do SEI
│   └── text.py                # Compara textos sem acentos nem maiúsculas
└── infra/
    ├── db_handler.py       # Única porta para o PostgreSQL: conexões, transações e CRUD parametrizado
    ├── events_db.py        # DbHandler configurado para o esquema SC_EVENTOS
    ├── file_store.py       # Arquivos na pasta de anexos (APPEVENTOS_ATTACHMENTS_PATH)
    └── debugger.py         # Abre o depurador quando a depuração está ligada
```

As regras sobre onde colocar código novo estão nas skills [skill-devbackend](.instructions/skills/skill-devbackend/SKILL.md) e [skill-devfrontend](.instructions/skills/skill-devfrontend/SKILL.md). Por exemplo, para alterar os campos do evento, comece por `src/web/events/templates/partials/event_form.html`; para alterar uma regra de cadastro, edite `src/modules/events/event_registration.py`.

A identificação do município parte da latitude e da longitude. `src/utils/municipalities_api.py` obtém do Ibama os códigos IBGE dos polígonos que intersectam o ponto, e `EventRegistration.identify_municipality` confirma, pelo `EventHandler`, se há um único município correspondente em `TB_MUNICIPIO`.

A ação de fiscalização pode ser informada no cadastro do evento ou depois, na edição, e cada ação pertence a um único evento ativo. O código é validado no eFiscaliza ao salvar, e o identificador textual é obtido da resposta da API. O cliente usa HTTP Basic com senha vazia e lê o nome de usuário de `src/.secret/.secret_efiscaliza`, com o nome em uma linha ou uma entrada `user=valor`.

## Eventos, permissões e evento escolhido

Todo usuário identificado consulta todos os eventos. As demais permissões dependem do vínculo com cada evento em `TB_EVENTO_FISCAL` e do modo em uso:

| Quem | Consulta | Registra testes, emissões, incidentes e UTEs do evento; abre e trata tickets | Edita o evento | Cadastra, exclui e reativa eventos |
| --- | --- | --- | --- | --- |
| Fiscal fora da equipe | sim | não | não | não |
| Fiscal da equipe | sim | sim | não | não |
| Coordenador do evento (`IC_COORDENACAO = 1`) | sim | sim | sim | não |
| Modo Administrador ou Desenvolvedor | sim | sim, em qualquer evento | sim, em qualquer evento | sim, em qualquer evento |

Só o coordenador do evento e os modos Administrador e Desenvolvedor concluem ou devolvem um ticket (reabrir é de toda a equipe), cadastram a UTE de um grupo de eventos e excluem uma UTE. Só esses dois modos cadastram e editam grupos de eventos e mexem nas etiquetas do evento e do grupo.

Os modos Administrador e Desenvolvedor existem para quem tem o papel ativo em `TB_FISCAL_ROLE` e precisam ser ativados no menu do nome do usuário. Fora deles, o usuário trabalha como Fiscal. No menu Fiscais, quem está em um desses modos altera os perfis de qualquer fiscal, inclusive os próprios; só o último administrador não pode ser retirado. Numa instalação nova, o primeiro administrador é [gravado no banco](install/appEventos-postgres/README.md#primeiro-administrador).

O seletor do cabeçalho e a página de cada evento (`/eventos/<id>`) guardam na sessão o **evento escolhido**, que pode ser qualquer evento ativo. A página inicial (`/`) é sempre a escolha, para que o Voltar do navegador retorne a ela; a opção Evento do menu abre a página do escolhido ou, sem um, essa escolha. As consultas e os tickets mostram os registros dele a todos (`query_event_context`). As rotas que gravam só o aceitam como **evento de trabalho** se o usuário puder registrar nele (`work_event_data` e `EventPermissions.can_register`); uma rota nova que grave deve fazer o mesmo e entrar em `WORK_EVENT_ONLY`, em `tests/test_access.py`. No cadastro de um novo evento, o seletor fica travado, e o evento criado passa a ser o escolhido. A seleção é limpa quando o evento é excluído.

A exclusão não apaga nada: grava `IC_ATIVO = 0`. O evento sai da página inicial e do seletor, deixa de aceitar registros e libera sua ação de inspeção para um novo cadastro; a equipe e os registros vinculados continuam no banco. A pesquisa de eventos ainda encontra os desativados, e quem está no modo Administrador ou Desenvolvedor pode reativá-los, desde que nenhum outro evento ativo use a mesma ação.

Os testes ficam em `tests/`. Execute a suíte com `uv run pytest -q`. Os testes de tela (`tests/test_browser_forms.py`) abrem os formulários num Chromium sem janela, pelo Playwright; o contêiner já traz o navegador (`PLAYWRIGHT_BROWSERS_PATH`). Fora dele, instale-o uma vez com `uv run playwright install chromium`. As convenções para manutenção estão em [AGENTS.md](AGENTS.md).
