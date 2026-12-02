# AppEventos

Aplicação web em FastAPI e Jinja2 para cadastrar eventos e equipes de fiscalização. Os dados são persistidos no PostgreSQL. A interface também recebe perfis corporativos da Anatel e consulta o município de coordenadas informadas no cadastro.

## Executar localmente

Com Python 3.13 ou superior e `uv`, execute na raiz do repositório:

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
├── main.py                 # Cria o app, registra rotas e publica /static
├── config.py               # Configuração compartilhada da aplicação
├── web/
│   ├── event_form.py       # Monta o formulário de evento (cadastro e consulta)
│   ├── tagging_form.py     # Dados do formulário de teste e etiquetagem (cadastro e consulta)
│   ├── rendering.py        # render_page: única saída HTML dos roteadores
│   ├── routers/
│   │   ├── index.py        # Página inicial
│   │   ├── header.py       # Cabeçalho: seleção do evento de trabalho e do modo
│   │   ├── registration.py # Menu Cadastro: evento (com município e ação), teste e etiquetagem, incidente, emissão
│   │   └── query.py        # Menu Consulta: evento (lista, detalhe, edição, exclusão) e demais consultas
│   ├── templates/
│   │   ├── base.html       # Layout compartilhado
│   │   ├── index.html
│   │   ├── header/         # Cabeçalho: event_select, header, side_menu, user_menu
│   │   ├── registration/   # Uma tela por tipo de cadastro: event_reg, tagging_reg, issue_reg, emission_reg
│   │   ├── query/          # Uma tela por consulta: event_query e tagging_query (listas) e seus _detail...
│   │   └── shared/         # Usado por várias telas: event_form, notice_dialog, work_event_picker, layouts dos menus
│   └── static/             # CSS, JavaScript, imagens e fontes servidos em /static
├── modules/
│   ├── events/
│   │   ├── models.py                      # Formulário, erros, permissões e perfis
│   │   ├── event_access.py                # Perfis disponíveis e eventos autorizados
│   │   ├── event_registration.py          # Validação, cadastro e edição do evento
│   │   ├── event_handler.py               # Leituras e transações do evento e da equipe
│   │   ├── event_summary.py               # Resumo dos eventos na lista de consulta
│   │   ├── action_receipt.py              # Comprovante assinado da ação consultada
│   │   └── team_suggestion.py             # Sugestão de equipe a partir da ação
│   ├── fiscais/
│   │   ├── fiscal_handler.py              # Cadastro, sincronização e listagem de fiscais
│   │   └── user_profile.py                # Identidade lida dos cabeçalhos X-User-*
│   ├── session/
│   │   └── user_session.py                # Sessão HTTP, cookies e contexto do cabeçalho
│   └── tagging/
│       ├── models.py                      # Formulário, erro e registro validado do teste
│       ├── tagging_handler.py             # SQL do teste, das tabelas anexas, entidades e dimensões
│       └── tagging_registration.py        # Regras do teste: validação, CPF/CNPJ, cadastro, edição e exclusão
├── utils/
│   ├── efiscaliza_api.py      # Consulta ações e seleções do eFiscaliza
│   └── municipalities_api.py  # Malha municipal do Ibama e confirmação em TB_MUNICIPIO
└── infra/
    ├── db_handler.py       # Conexões, transações e operações SQL do DbHandler
    ├── events_db.py        # Conexão ao PostgreSQL e DbHandler do esquema SC_EVENTOS
    ├── debugger.py         # Abre o depurador quando a depuração está ligada
    └── logging_utils.py    # Logging compartilhado
```

O menu de tipos de registro fica em `src/web/templates/shared/registration_layout.html`. Cada tipo tem seu próprio endereço; as rotas de cadastro ficam em `src/web/routers/registration.py` e as de consulta em `src/web/routers/query.py`. Para alterar os campos do evento, comece por `src/web/templates/shared/event_form.html`. Para alterar uma regra de cadastro, edite `src/modules/events/event_registration.py`. A rota de evento em `src/web/routers/registration.py` recebe os campos, chama o cadastro e devolve o formulário com erro ou redireciona o navegador.

A identificação do município parte da latitude e da longitude. `src/utils/municipalities_api.py` obtém os códigos IBGE dos polígonos que intersectam o ponto. O mesmo módulo confirma se há um único município correspondente em `TB_MUNICIPIO`.

A ação de fiscalização é obrigatória no cadastro de evento, e cada ação pertence a um único evento. O código é validado no eFiscaliza ao salvar, e o identificador textual é obtido da resposta da API. O cliente usa HTTP Basic com senha vazia e lê o nome de usuário de `src/.secret/.secret_efiscaliza`, com o nome em uma linha ou uma entrada `user=valor`. O cliente procura a CA interna em `src/.secret/efiscaliza-ca.pem`. Para usar outro arquivo PEM, configure `EFISCALIZA_CA_FILE`.

## Eventos, permissões e evento de trabalho

Todo usuário identificado consulta todos os eventos. As demais permissões dependem do vínculo com cada evento em `TB_EVENTO_FISCAL` e do modo em uso:

| Quem | Consulta | Registra incidentes, emissões e testes | Edita e exclui o evento |
| --- | --- | --- | --- |
| Fiscal fora da equipe | sim | não | não |
| Fiscal da equipe | sim | sim | não |
| Coordenador do evento (`IC_COORDENACAO = 1`) | sim | sim | sim |
| Modo Administrador ou Desenvolvedor | sim | sim, em qualquer evento | sim, em qualquer evento |

Os modos Administrador e Desenvolvedor existem para quem tem o papel ativo em `TB_FISCAL_ROLE` e precisam ser ativados no menu do nome do usuário. Fora deles, o usuário trabalha como Fiscal.

O seletor do cabeçalho guarda o **evento de trabalho**: aquele em que o usuário registra incidentes, emissões e testes. Ele lista só os eventos em que o usuário pode registrar. Essas páginas mostram o evento de trabalho ou pedem que ele seja escolhido. No cadastro de um novo evento, o seletor fica travado, e o evento criado passa a ser o de trabalho quando o usuário integra a equipe. A seleção é limpa quando o evento deixa de ser de trabalho ou é excluído.

A exclusão apaga o evento e sua equipe. Registros vinculados ao evento (incidentes, emissões, testes) bloqueiam a exclusão.

Os testes ficam em `tests/`. Execute a suíte com `uv run pytest -q`. As convenções para manutenção estão em [AGENTS.md](AGENTS.md).
