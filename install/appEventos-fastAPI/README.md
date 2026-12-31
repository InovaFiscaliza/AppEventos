# Container appEventos FastAPI

Imagem, deploy e supervisão do container da aplicação. Segue o
[contrato local](ARCHITECTURE.md) e o [ambiente de execução](ENVIRONMENT.md). O
banco tem [guia próprio](../appEventos-postgres/README.md).

O deploy constrói uma imagem Debian 13 atualizada (`apt-get upgrade` no build)
com NGINX, SSH, git, cliente do PostgreSQL 17 (`psql`, `pg_dump`), `uv` e o
Python do projeto, na versão de `/appEventos/AppEventos/.python-version`. As
dependências da aplicação (FastAPI, psycopg e as demais) vêm do `uv.lock`. Não
depende dos arquivos ou da configuração do RF.Fusion.

| Recurso | Configuração |
|---|---|
| Container | `appeventos-fastapi` |
| Imagem | `appeventos-fastapi:debian13` |
| Python | versão de `.python-version`, instalada pelo `uv` em `/opt/uv/python` |
| SSH | `9087:22` |
| HTTP via NGINX | `9088:80` |
| Uvicorn interno | `127.0.0.1:8080` |
| Rede | `podman`, IP atribuído automaticamente |
| Volume compartilhado | `/appEventos:/appEventos:z` |
| Anexos | `$HOME/appeventos-dados/anexos:/var/lib/appeventos/anexos:Z` |
| Chaves SSH | Volume `appeventos-fastapi-ssh` |

## Deploy

No host proprietário do Podman, prepare `/appEventos` com acesso para o operador
e confirme a disponibilidade das portas e da rede `podman`. Entre nesta pasta:

```bash
./deploy-appeventos.sh
```

Esse comando basta para subir a aplicação. Na primeira subida, o entrypoint
roda `uv sync --frozen` e cria `/appEventos/AppEventos/.venv` com as
dependências do `uv.lock`. Isso exige acesso à internet e pode levar alguns
minutos; o deploy espera até 3 minutos. Nas subidas seguintes o `.venv`, que
fica no volume, já está pronto e o `uv sync` só confere.

Para recriar o container (por exemplo, depois de mudar esta pasta), remova só o
container; volumes e pastas do host são preservados:

```bash
podman stop appeventos-fastapi && podman rm appeventos-fastapi
./deploy-appeventos.sh
```

O deploy lê estas variáveis do ambiente de quem o executa, todas opcionais:

| Variável | Sem ela |
|---|---|
| `SSH_PASSWORD` | A senha do SSH é `changeme` (veja Acessos) |
| `APPEVENTOS_ATTACHMENTS_DIR` | Anexos em `$HOME/appeventos-dados/anexos` |
| `EFISCALIZA_CA_FILE` (caminho dentro do container) | CA em `src/.secret/efiscaliza-ca.pem` |
| `SESSION_SECRET` | Chave criada pelo deploy em `$HOME/appeventos-dados/session-secret` |
| `APP_MODULE` | `bootstrap:app` |

As demais [variáveis da aplicação](../../README.md#executar-localmente) não são
repassadas ao container. A chave de sessão é criada no primeiro deploy e
reaproveitada nos seguintes, para que o evento e o modo escolhidos sobrevivam aos
reinícios. Não a versione nem a compartilhe: quem a tem pode forjar o cookie de
sessão. Um container criado antes desse recurso precisa ser recriado para
recebê-la.

O instalador recusa substituir um container existente. O build instala as
dependências da imagem e não instala pacotes no host. No volume compartilhado,
o container só altera o `.venv` do projeto. O diretório é montado com `:z` para compartilhamento
SELinux com o container PostgreSQL do appEventos. Os arquivos da aplicação
permanecem no host; não são servidos diretamente pelo NGINX.

Os anexos (testes de etiquetagem, emissões, incidentes e tickets) ficam fora do código,
em `$HOME/appeventos-dados/anexos` do usuário dono do Podman (partição `/home`),
criado pelo deploy se não existir. `APPEVENTOS_ATTACHMENTS_DIR` troca esse
caminho. No container, a pasta aparece em `/var/lib/appeventos/anexos`, montada
com `:Z` porque só este container a usa, e a aplicação a usa por padrão
(`APPEVENTOS_ATTACHMENTS_PATH` troca o caminho dentro do container). O NGINX
aceita envios de até 100 MB e comprime páginas, CSS, JavaScript, JSON e SVG.

## Acessos

- Documentação interativa: `http://IP_DA_VM:9088/docs`.
- Verificação HTTP: `http://IP_DA_VM:9088/health`.
- SSH: `ssh root@IP_DA_VM -p 9087`.
- Logs: `podman logs -f appeventos-fastapi`.

A cada início, o entrypoint roda `uv sync --frozen` no projeto e executa
`src.main:app` com o Python do `.venv`. Sem `.venv` utilizável (por exemplo, se
o `uv sync` falhar), sobe `APP_MODULE` (padrão `bootstrap:app`), uma aplicação
mínima de diagnóstico em `/opt/appeventos/venv`, sem banco de dados, cujo
`/health` responde 503: o healthcheck e o deploy acusam a falha.
Mantenha em `src.main:app` um endpoint `/health` com HTTP 200.

Dependências da aplicação entram com `uv add <pacote>` no projeto, sem
reconstruir a imagem; depois, reinicie o FastAPI. `requirements.txt` lista só
o necessário à aplicação mínima. Para trocar a versão do Python, altere
`.python-version` e recrie o container.

A imagem grava as variáveis `UV_*` em `/etc/environment`, para que sessões SSH
(inclusive o VS Code) usem o Python de `/opt/uv/python`. Sem isso, um `uv sync`
pelo terminal baixaria outro Python em `/root`, que se perde na recriação.

A imagem também traz o Chromium dos testes de tela (Playwright), em
`/opt/ms-playwright` (`PLAYWRIGHT_BROWSERS_PATH`, gravada da mesma forma). O
deploy lê a versão do `playwright` no `uv.lock` e instala o navegador dela. Se
um `uv lock` mudar essa versão, rode `uv run playwright install chromium` no
container até a próxima reconstrução da imagem.

O container reinicia com `unless-stopped`. A saída inesperada de Uvicorn, NGINX
ou SSH encerra o runtime e seus demais processos. Com o entrypoint atualizado,
execute `/appEventos/AppEventos/shell/reiniciar-fastapi.sh` dentro do contêiner
para carregar alterações em Python. O script reinicia o Uvicorn e verifica
`/health` pelo NGINX, sem interromper o SSH. Para depurar o serviço em execução,
veja [Depurar no VS Code](../../README.md#depurar-no-vs-code).

Em um container que ainda usa o entrypoint anterior, instale o novo entrypoint e
reinicie o container uma vez para ativar o supervisor. Alterações na imagem
exigem reconstruí-la e recriar o container. O deploy preserva recursos em caso de
falha para diagnóstico.

A credencial SSH inicial é `root/changeme`. Para outra senha, forneça
`SSH_PASSWORD` pelo ambiente antes do deploy.
A senha SSH é inicializada na criação do container; alterações feitas por SSH
persistem em reinícios, mas uma recriação usa a senha fornecida no novo deploy.
As chaves de host persistem no volume nomeado. HTTP e a documentação inicial
são publicados sem autenticação; configure acesso e HTTPS conforme o ambiente.
