# Contrato do container appEventos FastAPI

Esta pasta faz parte do repositório do appEventos. O deploy lê do projeto as
versões do Python (`.python-version`) e do Playwright (`uv.lock`). Não deve
depender de configuração, serviços ou entrypoints do RF.Fusion.

O container `appeventos-fastapi` usa Debian 13, Python do projeto instalado
pelo `uv` (versão de `.python-version`), FastAPI com Uvicorn, NGINX e SSH. O fluxo HTTP é
`cliente -> host:9088 -> NGINX:80 -> Uvicorn:127.0.0.1:8080`.
O SSH é publicado em `9087:22`. A rede é `podman`, com IP atribuído pelo Podman.
O diretório `/appEventos` do host é montado em `/appEventos` com `:z`.
Os anexos ficam em `$HOME/appeventos-dados/anexos` do host, montado em
`/var/lib/appeventos/anexos` com `:Z`; não são servidos diretamente pelo NGINX.

O código da aplicação e seu `.venv` pertencem ao volume. O Python e o `uv`
pertencem à imagem, em caminho fixo (`/opt/uv/python`), para que o `.venv`
continue válido após recriar o container. O Chromium dos testes de tela fica
na imagem pelo mesmo motivo, em `/opt/ms-playwright`, na versão do
`playwright` do `uv.lock`. No início, o entrypoint roda
`uv sync --frozen`, que instala as dependências do `uv.lock` no `.venv`, e o
Uvicorn desse ambiente executa `src.main:app`. Sem `.venv` utilizável,
`APP_MODULE` seleciona o import ASGI. O padrão, `bootstrap:app`, tenta importar
`src.main:app`, inclusive pelo Uvicorn do `.venv` do projeto; se falhar,
registra o erro e disponibiliza uma aplicação mínima com `/`, `/docs` e
`/health` respondendo 503, sem criar arquivos no volume ou conectar ao banco.

Tini administra o processo inicial. O entrypoint supervisiona Uvicorn, NGINX e
SSH. O supervisor do Uvicorn aceita um sinal para reiniciar somente esse
processo. Uma saída inesperada de qualquer serviço encerra o container com
falha. Os logs HTTP e da
aplicação vão para stdout/stderr. As chaves de host SSH ficam em volume próprio.
A credencial inicial SSH é `root/changeme`; `SSH_PASSWORD` permite sobrescrever
a senha no deploy. A chave de sessão (`SESSION_SECRET`) fica no host, em
`$HOME/appeventos-dados/session-secret`, e o deploy a repassa ao container.
O deploy recusa
substituir um container existente e não remove dados.
