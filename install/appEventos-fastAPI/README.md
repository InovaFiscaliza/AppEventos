# Container appEventos FastAPI

Pasta autocontida para transferência ao repositório do appEventos. Segue o
[contrato local](ARCHITECTURE.md) e o [ambiente de execução](ENVIRONMENT.md).

O deploy constrói uma imagem Debian 12 e instala Python 3.11, ambiente virtual,
FastAPI, Uvicorn com extras padrão, suporte a formulários e templates, NGINX e
SSH. Não depende dos arquivos ou da configuração do RF.Fusion.

| Recurso | Configuração |
|---|---|
| Container | `appEventos-fastAPI` |
| Imagem | `appeventos-fastapi:debian12` |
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

O instalador recusa substituir um container existente. O build instala as
dependências da imagem; não instala pacotes no host nem modifica o conteúdo do
volume compartilhado. O diretório é montado com `:z` para compartilhamento
SELinux com o container PostgreSQL do appEventos. Os arquivos da aplicação
permanecem no host; não são servidos diretamente pelo NGINX.

Os anexos (testes de etiquetagem, emissões e incidentes) ficam fora do código,
em `$HOME/appeventos-dados/anexos` do usuário dono do Podman (partição `/home`),
criado pelo deploy se não existir. `APPEVENTOS_ATTACHMENTS_DIR` troca esse
caminho. No container, a pasta aparece em `/var/lib/appeventos/anexos`, montada
com `:Z` porque só este container a usa. O NGINX aceita envios de até 100 MB.

## Acessos

- Documentação interativa: `http://IP_DA_VM:9088/docs`.
- Verificação HTTP: `http://IP_DA_VM:9088/health`.
- SSH: `ssh root@IP_DA_VM -p 9087`.
- Logs: `podman logs -f appEventos-fastAPI`.

Se existir `/appEventos/AppEventos/.venv` (criado com `uv sync`), o entrypoint
executa `src.main:app` com o Python desse ambiente. Sem esse `.venv`, sobe
`APP_MODULE` (padrão `bootstrap:app`). O `bootstrap` também tenta importar
`src.main:app`; se falhar (por exemplo, dependência ausente no Python da imagem)
e o `.venv` existir, substitui o processo pelo Uvicorn desse `.venv`. Caso
contrário, registra o erro no log e responde com uma aplicação mínima, sem banco
de dados.
Mantenha um endpoint `/health` com HTTP 200, usado pelo deploy e pelo healthcheck.
Adicione dependências da aplicação a `requirements.txt` e reconstrua a imagem.
O Python do runtime é `/opt/appeventos/venv/bin/python`.

O container reinicia com `unless-stopped`. A saída inesperada de Uvicorn, NGINX
ou SSH encerra o runtime e seus demais processos. Com o entrypoint atualizado,
execute `/appEventos/AppEventos/shell/reiniciar-fastapi.sh` dentro do contêiner
para carregar alterações em Python. O script reinicia o Uvicorn e verifica
`/health` pelo NGINX, sem interromper o SSH. Em um container que ainda usa o
entrypoint anterior, instale o novo entrypoint e reinicie o container uma vez
para ativar o supervisor. Alterações na imagem exigem reconstruí-la e recriar
o container. O deploy preserva recursos em caso de falha para diagnóstico.

A credencial SSH inicial é `root/changeme`. Para outra senha, forneça
`SSH_PASSWORD` pelo ambiente antes do deploy.
A senha SSH é inicializada na criação do container; alterações feitas por SSH
persistem em reinícios, mas uma recriação usa a senha fornecida no novo deploy.
As chaves de host persistem no volume nomeado. HTTP e a documentação inicial
são publicados sem autenticação; configure acesso e HTTPS conforme o ambiente.
