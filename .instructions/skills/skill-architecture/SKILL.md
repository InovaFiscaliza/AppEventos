---
name: skill-architecture
description: Define, documenta e preserva a arquitetura do appEventos, estabelecendo diretrizes de infraestrutura, conteinerização, comunicação entre serviços, autenticação e implantação. Deve ser consultada antes de qualquer alteração que possa impactar a arquitetura do sistema.
---

# Arquitetura do appEventos

## 1. Princípios arquiteturais

- Preservar a arquitetura estabelecida para o sistema.
- Priorizar simplicidade, modularidade, segurança e facilidade de manutenção.
- Evitar a introdução de tecnologias, frameworks, serviços ou dependências sem justificativa técnica.
- Não introduzir complexidade arquitetural desnecessária.
- Reutilizar os recursos e serviços existentes sempre que possível.
- Manter a separação de responsabilidades entre aplicação, infraestrutura e persistência de dados.
- Não realizar alterações arquiteturais significativas sem autorização explícita do desenvolvedor.
- Consultar os arquivos de instalação e configuração existentes antes de propor alterações.

## 2. Infraestrutura

A máquina virtual hospedeira do projeto é a `RHFISNSDSIN01`, com o seguinte ambiente:

| Recurso | Especificação |
|---|---|
| Host | RHFISNSDSIN01 |
| Sistema operacional | Red Hat Enterprise Linux 9.8 |
| Gerenciador de contêineres | Podman 5.8 |
| Backend | Python / FastAPI |
| Frontend | HTML / CSS |
| Banco de dados | PostgreSQL |
| Administração do banco | pgAdmin |
| Proxy reverso | NGINX |
| Autenticação corporativa | F5 |
| Diretório do projeto | `/appEventos/AppEventos` |

O Podman é a ferramenta estabelecida para criação, execução e gerenciamento dos contêineres do projeto.

Não substituir o Podman por Docker, Kubernetes ou outras tecnologias de conteinerização sem autorização.

## 3. Organização dos serviços

A infraestrutura do appEventos é composta por dois ambientes principais:

- `appeventos-fastapi`: contêiner responsável pela execução da aplicação e pelo ambiente de desenvolvimento.
- `appEventos-postgres`: pod responsável pelos serviços de persistência e administração do banco de dados.

### Mapeamento de portas

| Serviço | Porta do host | Porta interna |
|---|---:|---:|
| SSH | 9087 | 22 |
| HTTP / NGINX | 9088 | 80 |
| SSH do PostgreSQL | 2228 | 22 |
| PostgreSQL | 9085 | 5432 |
| pgAdmin | 9086 | 8080 |

Não alterar os mapeamentos de portas sem autorização explícita.

Antes de criar novos serviços ou contêineres, verificar possíveis conflitos de portas, nomes e endereços IP.

## 4. appeventos-fastapi

### Responsabilidades

- Executar a aplicação FastAPI.
- Processar requisições HTTP.
- Executar as regras de negócio da aplicação.
- Renderizar as interfaces web.
- Comunicar-se com o banco de dados PostgreSQL.
- Processar as informações de identidade recebidas da infraestrutura corporativa.
- Disponibilizar o ambiente de desenvolvimento acessível via SSH.

### Ambiente de desenvolvimento

O desenvolvimento da aplicação é realizado no contêiner `appeventos-fastapi`, acessado via SSH pela porta `9087` do host.

Os arquivos responsáveis pela instalação e configuração inicial estão localizados em:

`/appEventos/AppEventos/install/appEventos-fastAPI`

Alterações na infraestrutura do contêiner devem ser refletidas nos respectivos arquivos de instalação, evitando configurações manuais não reproduzíveis.

### NGINX

O NGINX atua como proxy reverso da aplicação FastAPI.

Seu arquivo de configuração está localizado em:

`/appEventos/AppEventos/install/appEventos-fastAPI/nginx-appeventos.conf`

Diretrizes:

- Preservar o encaminhamento das requisições para a aplicação FastAPI.
- Preservar os cabeçalhos necessários à autenticação corporativa.
- Não expor diretamente serviços internos da aplicação sem necessidade.
- Validar a configuração do NGINX antes de reiniciar o serviço.
- Não alterar as regras de proxy sem avaliar os impactos sobre a autenticação e a comunicação com o F5.

## 5. Autenticação e controle de acesso

A aplicação está integrada à infraestrutura corporativa de autenticação por meio de um servidor F5.

O F5 encaminha a identidade do usuário autenticado nos cabeçalhos `x-user-*`, listados em [REGRAS.md](../../REGRAS.md#fiscais).

### Diretrizes

- Preservar a integração com o mecanismo de autenticação corporativa.
- Não implementar mecanismos paralelos de autenticação sem autorização.
- Centralizar a extração e o tratamento das informações de identidade.
- Separar autenticação de autorização.
- Realizar o controle de permissões no backend.
- Não utilizar exclusivamente informações do frontend para validar permissões.
- Não considerar os cabeçalhos HTTP confiáveis quando recebidos diretamente de clientes não autenticados.
- Garantir que a infraestrutura de proxy impeça a falsificação dos cabeçalhos de identidade.
- Não conceder acesso privilegiado automaticamente quando informações de autenticação estiverem ausentes ou inválidas.
- Não implementar mecanismos de bypass de autenticação acessíveis em produção.

## 6. appEventos-postgres

O `appEventos-postgres` é um pod gerenciado pelo Podman, composto pelos serviços:

- PostgreSQL: persistência dos dados da aplicação.
- pgAdmin: administração e gerenciamento do banco de dados.

Os arquivos responsáveis pela instalação e configuração inicial estão localizados em:

`/appEventos/AppEventos/install/appEventos-postgres`

### Diretrizes de persistência

- Utilizar o PostgreSQL como banco de dados principal da aplicação.
- Preservar os volumes e diretórios responsáveis pela persistência dos dados.
- Não armazenar dados persistentes exclusivamente no sistema de arquivos efêmero dos contêineres.
- Garantir que a recriação dos contêineres não provoque perda de dados.
- Não introduzir bancos de dados adicionais sem justificativa técnica e autorização.
- Não excluir volumes, bancos, schemas ou tabelas sem autorização explícita.
- Avaliar a necessidade de backup antes de alterações estruturais ou operações potencialmente destrutivas.

### pgAdmin

- Utilizar o pgAdmin exclusivamente para administração do PostgreSQL.
- Não estabelecer dependência funcional entre a aplicação FastAPI e o pgAdmin.
- Restringir o acesso administrativo aos usuários autorizados.

## 7. Comunicação entre serviços

- Utilizar os mecanismos de rede disponibilizados pelo Podman.
- Preservar a topologia de rede existente.
- Preferir nomes de serviços ou endereços configuráveis a endereços IP fixos no código-fonte.
- Não assumir que os endereços IP dos contêineres são permanentes.
- Verificar a configuração efetiva das redes antes de alterar a comunicação entre serviços.
- Evitar a exposição desnecessária de portas e serviços internos.
- Considerar que o PostgreSQL pode estar temporariamente indisponível durante a inicialização ou manutenção da infraestrutura.

## 8. Configurações e credenciais

- Separar configurações de ambiente do código-fonte.
- Utilizar variáveis de ambiente ou mecanismos de configuração já estabelecidos no projeto.
- Não inserir credenciais, senhas, tokens ou segredos diretamente no código-fonte.
- Não versionar arquivos que contenham credenciais reais.
- Não registrar informações sensíveis nos logs da aplicação.
- Preservar as configurações existentes durante procedimentos de atualização e implantação.
- Não duplicar configurações desnecessariamente.

## 9. Instalação e implantação

O diretório `install` deve concentrar os recursos necessários à instalação, configuração e reprodução da infraestrutura do sistema.

### Diretrizes

- Manter os procedimentos de instalação reproduzíveis.
- Priorizar scripts idempotentes.
- Evitar intervenções manuais que não estejam documentadas.
- Preservar dados persistentes durante atualizações.
- Validar dependências, permissões, portas e configurações antes da implantação.
- Não recriar contêineres quando a alteração puder ser aplicada de maneira menos invasiva.
- Não interromper serviços em execução sem autorização.
- Não executar operações destrutivas de limpeza do Podman sem avaliar os recursos compartilhados com outros projetos.
- Documentar alterações relevantes nos procedimentos de instalação.

## 10. Observabilidade e diagnóstico

- Utilizar os mecanismos de logging existentes na aplicação e na infraestrutura.
- Priorizar diagnósticos não destrutivos.
- Verificar logs, processos, conectividade, permissões, recursos computacionais e configurações antes de propor alterações.
- Não ocultar erros por meio de tratamentos genéricos de exceção.
- Não registrar credenciais ou informações sensíveis de usuários.
- Avaliar os impactos sobre CPU, memória, armazenamento e rede antes de introduzir novos serviços.

## 11. Governança arquitetural

Antes de realizar uma alteração arquitetural:

1. Inspecionar a implementação e as configurações existentes.
2. Identificar a necessidade técnica da alteração.
3. Avaliar os impactos sobre os demais componentes.
4. Verificar possíveis impactos sobre outros projetos hospedados na mesma VM.
5. Identificar riscos relacionados à segurança, disponibilidade e persistência.
6. Apresentar a solução proposta e suas justificativas.
7. Solicitar autorização quando a alteração modificar a arquitetura estabelecida.
8. Atualizar a documentação após a implementação.

Não presumir que uma configuração está implementada apenas porque está descrita nesta skill. Em caso de divergência entre a documentação e o ambiente real, identificar e comunicar a inconsistência antes de realizar alterações.