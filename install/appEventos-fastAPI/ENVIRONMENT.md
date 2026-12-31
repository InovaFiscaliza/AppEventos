# Ambiente do appEventos FastAPI

O host do deploy precisa de Podman, rede `podman`, portas `9087` e `9088`
disponíveis e diretório `/appEventos` acessível pelo operador.
Execute o deploy como o usuário proprietário dos containers.

O runtime é o container `appeventos-fastapi`, com Debian 13. O código montado
fica em `/appEventos`; o Python do projeto (versão de `.python-version`) fica
em `/opt/uv/python` e o ambiente da aplicação em `/appEventos/AppEventos/.venv`,
sincronizado com o `uv.lock` a cada início do container. Pacotes do sistema
pertencem ao build da imagem; dependências Python, ao `uv` do projeto
(`uv add`, `uv sync`); o Chromium dos testes de tela, à imagem
(`/opt/ms-playwright`). Para testar código da aplicação, use `uv run` dentro do
container; não instale suas dependências nos containers do RF.Fusion.

A primeira subida precisa de acesso à internet para o `uv sync` baixar os
pacotes. Os anexos ficam em `$HOME/appeventos-dados/anexos` do usuário dono do
Podman, criado pelo deploy. Ao lado dela, `session-secret` guarda a chave que
assina as sessões, também criada pelo deploy.

A validação estática dos scripts Bash pode ser feita no checkout com `bash -n`.
O build e os testes de integração de NGINX, SSH e FastAPI exigem o host Podman.
