# AppEventos

Aplicação web em FastAPI e Jinja2 para cadastrar eventos e equipes de fiscalização. Os dados são persistidos no PostgreSQL. A interface também recebe perfis corporativos da Anatel e consulta o município de coordenadas informadas no cadastro.

## Executar localmente

Com `uv`, execute na raiz do repositório (o `uv` usa a versão do Python fixada em `.python-version`):

```bash
uv sync
uv run uvicorn src.main:app --host 127.0.0.1 --port 8001 --reload --reload-dir src
```

Abra `http://127.0.0.1:8001`. Para usar o cadastro, configure `DATABASE_URL` com a conexão ao PostgreSQL inicializado com o esquema `SC_EVENTOS`. A instalação e a carga inicial estão no [guia do PostgreSQL](install/appEventos-postgres/README.md). Se `DATABASE_URL` estiver ausente, a aplicação usa os valores de `src/config.py` e as credenciais locais de `src/.secret/.secret_db`, quando disponíveis. Defina `SESSION_SECRET` no ambiente para preservar a assinatura da sessão entre reinicializações.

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
├── main.py                 # Cria o app, registra os roteadores e publica /static/<área>
├── config.py               # Configuração compartilhada da aplicação
├── web/                    # Interface, uma pasta por área da barra superior
│   ├── rendering.py        # render_page: única saída HTML; templates nomeados por área
│   ├── layout/             # Moldura de todas as páginas
│   │   ├── router.py       # Página inicial e cabeçalho (evento de trabalho e modo)
│   │   ├── header.py       # Contexto do cabeçalho de todas as páginas
│   │   ├── work_event.py   # Contexto do evento de trabalho
│   │   ├── templates/      # base, index, header, side_menu, user_menu, event_select, notice_dialog, work_event_picker
│   │   └── static/         # Temas, layout.css, app.js, fontes e imagens
│   ├── registration/       # Menu Cadastro
│   │   ├── router.py       # Evento (com município e ação), teste e etiquetagem, incidente, emissão
│   │   └── templates/      # layout.html (menu) e <tipo>_reg.html
│   ├── query/              # Menu Consulta
│   │   ├── router.py       # Evento (lista, detalhe, edição, exclusão) e demais consultas
│   │   ├── templates/      # layout.html (menu), <tipo>_query.html e <tipo>_query_detail.html
│   │   └── static/         # query.css, event-group-batches-1.js
│   ├── fiscais/            # Menu Fiscais (só nos modos Administrador e Desenvolvedor)
│   │   ├── router.py       # Diretório de fiscais e troca dos perfis elevados
│   │   ├── templates/      # fiscais.html
│   │   └── static/         # fiscais.css, fiscais.js
│   └── forms/              # Formulários usados pelo Cadastro e pela Consulta
│       ├── event_form.py   # Monta o formulário de evento e converte o evento gravado em campos
│       ├── label_images.py # Arquivos de etiqueta enviados com os formulários
│       ├── tagging_form.py # Dados do formulário de teste e conversão do teste gravado
│       ├── templates/      # event_form.html, tagging_form.html, label_svg.html (desenho da etiqueta), label_fields.html (faixas e aparência), label_preview.html
│       └── static/         # registration-forms-26.css, event-form-6.js, label-fields-6.js, tagging-form-11.js
├── modules/                # Regras por entidade do domínio
│   ├── events/
│   │   ├── models.py               # Formulário, erros, permissões e perfis
│   │   ├── event_access.py         # Perfis disponíveis e eventos autorizados
│   │   ├── event_registration.py   # Validação, cadastro e edição do evento
│   │   ├── event_group_registration.py  # Validação e cadastro do grupo de eventos
│   │   ├── event_handler.py        # Leituras e transações do evento e da equipe
│   │   ├── event_filters.py        # Filtros da lista de consulta: leitura e aplicação
│   │   ├── action_receipt.py       # Comprovante assinado da ação consultada
│   │   └── team_suggestion.py      # Sugestão de equipe a partir da ação
│   ├── fiscais/
│   │   ├── models.py               # Fiscal do diretório e erro da troca de perfis
│   │   ├── fiscal_handler.py       # Cadastro, sincronização, listagem e perfis de fiscais
│   │   ├── fiscal_directory.py     # Diretório e regras da troca de perfis elevados
│   │   ├── fiscal_filters.py       # Filtros do diretório: leitura e aplicação
│   │   └── user_profile.py         # Identidade lida dos cabeçalhos X-User-*
│   ├── session/
│   │   └── user_session.py         # Sessão HTTP, cookies e permissões do fiscal
│   └── tagging/
│       ├── models.py               # Formulário, erro e registro validado do teste
│       ├── label_batch_handler.py  # Acesso ao banco dos lotes de etiquetas
│       ├── label_batch_writer.py   # Gravação dos lotes, sem numerações sobrepostas
│       ├── label_art_adapter.py    # Converte a arte enviada (SVG, PNG, JPG) ao padrão
│       ├── label_art_reader.py     # Leitura das artes dos lotes
│       ├── label_art_registration.py # Troca da arte de um lote e dos do mesmo modelo
│       ├── label_design.py         # Modelos de etiqueta da aplicação, com cor e texto
│       ├── label_identity.py       # Aparência escolhida na tela: padrão, modelo ou arquivo
│       ├── label_ranges.py         # Validação das faixas, com prefixo
│       ├── label_batch_builder.py  # Lotes informados nos cadastros de evento e de grupo
│       ├── label_batch_registration.py # Regras dos lotes: cadastro, ligação à sede e exclusão
│       ├── tagging_handler.py      # Acesso ao banco do teste, entidades e dimensões
│       └── tagging_registration.py # Regras do teste: validação, CPF/CNPJ, cadastro, edição e exclusão
├── utils/
│   ├── efiscaliza_api.py      # Consulta ações e seleções do eFiscaliza
│   └── municipalities_api.py  # Consulta a malha municipal do Ibama
└── infra/
    ├── db_handler.py       # Única porta para o PostgreSQL: conexões, transações e CRUD parametrizado
    ├── events_db.py        # DbHandler configurado para o esquema SC_EVENTOS
    └── debugger.py         # Abre o depurador quando a depuração está ligada
```

As regras sobre onde colocar código novo estão nas skills [skill-devbackend](.instructions/skills/skill-devbackend/SKILL.md) e [skill-devfrontend](.instructions/skills/skill-devfrontend/SKILL.md). Por exemplo, para alterar os campos do evento, comece por `src/web/forms/templates/event_form.html`; para alterar uma regra de cadastro, edite `src/modules/events/event_registration.py`.

A identificação do município parte da latitude e da longitude. `src/utils/municipalities_api.py` obtém do Ibama os códigos IBGE dos polígonos que intersectam o ponto, e `EventRegistration.identify_municipality` confirma, pelo `EventHandler`, se há um único município correspondente em `TB_MUNICIPIO`.

A ação de fiscalização é obrigatória no cadastro de evento, e cada ação pertence a um único evento. O código é validado no eFiscaliza ao salvar, e o identificador textual é obtido da resposta da API. O cliente usa HTTP Basic com senha vazia e lê o nome de usuário de `src/.secret/.secret_efiscaliza`, com o nome em uma linha ou uma entrada `user=valor`. O cliente procura a CA interna em `src/.secret/efiscaliza-ca.pem`. Para usar outro arquivo PEM, configure `EFISCALIZA_CA_FILE`.

## Eventos, permissões e evento de trabalho

Todo usuário identificado consulta todos os eventos. As demais permissões dependem do vínculo com cada evento em `TB_EVENTO_FISCAL` e do modo em uso:

| Quem | Consulta | Registra incidentes, emissões e testes | Edita o evento | Exclui o evento |
| --- | --- | --- | --- | --- |
| Fiscal fora da equipe | sim | não | não | não |
| Fiscal da equipe | sim | sim | não | não |
| Coordenador do evento (`IC_COORDENACAO = 1`) | sim | sim | sim | não |
| Modo Administrador ou Desenvolvedor | sim | sim, em qualquer evento | sim, em qualquer evento | sim, em qualquer evento |

Os modos Administrador e Desenvolvedor existem para quem tem o papel ativo em `TB_FISCAL_ROLE` e precisam ser ativados no menu do nome do usuário. Fora deles, o usuário trabalha como Fiscal.

O seletor do cabeçalho guarda o **evento de trabalho**: aquele em que o usuário registra incidentes, emissões e testes. Ele lista só os eventos em que o usuário pode registrar. Essas páginas mostram o evento de trabalho ou pedem que ele seja escolhido. No cadastro de um novo evento, o seletor fica travado, e o evento criado passa a ser o de trabalho quando o usuário integra a equipe. A seleção é limpa quando o evento deixa de ser de trabalho ou é excluído.

A exclusão não apaga nada: grava `IC_ATIVO = 0`. O evento some das consultas e do seletor, deixa de aceitar registros e libera sua ação de inspeção para um novo cadastro; a equipe e os registros vinculados continuam no banco.

Os testes ficam em `tests/`. Execute a suíte com `uv run pytest -q`. As convenções para manutenção estão em [AGENTS.md](AGENTS.md).
