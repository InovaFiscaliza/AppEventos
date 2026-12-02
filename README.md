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
│   ├── rendering.py        # render_page: única saída HTML dos roteadores
│   ├── routers/
│   │   ├── index.py        # Página inicial e seleção de perfil e evento
│   │   ├── registration.py # Menu e páginas de cadastro em preparação
│   │   ├── event.py        # Cadastro de evento, consulta de município e de ação
│   │   └── query.py        # Consulta, lista e edição de eventos
│   ├── templates/
│   │   ├── base.html       # Layout compartilhado
│   │   ├── index.html
│   │   ├── cabecalho/      # Cabeçalho, seletor de evento e menu do usuário
│   │   ├── cadastro/       # Layout e telas do módulo de cadastro
│   │   ├── consulta/       # Layout e telas do módulo de consulta
│   │   └── evento/         # Formulário de evento compartilhado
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
│   └── session/
│       └── user_session.py                # Sessão HTTP, cookies e contexto do cabeçalho
├── utils/
│   ├── efiscaliza_api.py      # Consulta ações e seleções do eFiscaliza
│   └── municipalities_api.py  # Malha municipal do Ibama e confirmação em TB_MUNICIPIO
└── infra/
    ├── db_handler.py       # Conexões, transações e operações SQL do DbHandler
    ├── events_db.py        # Conexão ao PostgreSQL e DbHandler do esquema SC_EVENTOS
    ├── debugger.py         # Abre o depurador quando a depuração está ligada
    └── logging_utils.py    # Logging compartilhado
```

O menu de tipos de registro fica em `src/web/templates/cadastro/base.html`. Cada tipo tem seu próprio endereço. Para alterar os campos do evento, comece por `src/web/templates/evento/formulario.html`. Para alterar uma regra de cadastro, edite `src/modules/events/event_registration.py`. A rota em `src/web/routers/event.py` recebe os campos, chama o cadastro e devolve o formulário com erro ou redireciona o navegador.

A identificação do município parte da latitude e da longitude. `src/utils/municipalities_api.py` obtém os códigos IBGE dos polígonos que intersectam o ponto. O mesmo módulo confirma se há um único município correspondente em `TB_MUNICIPIO`.

A ação de fiscalização é obrigatória no cadastro de evento, e cada ação pertence a um único evento. O código é validado no eFiscaliza ao salvar, e o identificador textual é obtido da resposta da API. O cliente usa HTTP Basic com senha vazia e lê o nome de usuário de `src/.secret/.secret_efiscaliza`, com o nome em uma linha ou uma entrada `user=valor`. O cliente procura a CA interna em `src/.secret/efiscaliza-ca.pem`. Para usar outro arquivo PEM, configure `EFISCALIZA_CA_FILE`.

## Eventos e perfis na sessão

Após o login, o seletor do cabeçalho lista os eventos do perfil ativo. Clique no seu nome para trocar de perfil.

- **Fiscal** vê os eventos em que integra a equipe.
- **Coordenador** vê os eventos em que seu vínculo indica coordenação.
- **Administrador** e **Desenvolvedor** veem todos os eventos quando o respectivo papel estiver ativo para o fiscal em `TB_FISCAL_ROLE`.

A aplicação consulta as permissões no PostgreSQL. Se o evento selecionado ficar fora do novo perfil, a seleção é limpa.

Os testes ficam em `tests/`. Execute a suíte com `uv run pytest -q`. As convenções para manutenção estão em [AGENTS.md](AGENTS.md).
