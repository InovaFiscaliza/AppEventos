# Instruções para agentes no AppEventos

Este arquivo é o ponto de entrada. Cada assunto tem uma única fonte: não repita em outro arquivo o que já está nela.

| Assunto | Fonte |
| --- | --- |
| Regras de negócio | [.instructions/REGRAS.md](.instructions/REGRAS.md) |
| Infraestrutura, contêineres, NGINX, PostgreSQL e implantação | [skill-architecture](.instructions/skills/skill-architecture/SKILL.md) |
| Estilo e qualidade de código, docstrings e JSDoc | [skill-coding](.instructions/skills/skill-coding/SKILL.md) |
| Onde colocar código Python, SQL e scripts | [skill-devbackend](.instructions/skills/skill-devbackend/SKILL.md) |
| Testes: o que testar, onde, fixtures compartilhados e escrita | [skill-testing](.instructions/skills/skill-testing/SKILL.md) |
| Onde colocar templates, CSS e JS; identidade visual | [skill-devfrontend](.instructions/skills/skill-devfrontend/SKILL.md) |
| Mapa dos arquivos e execução local | [README.md](README.md) |
| Nomes no código e glossário do domínio | Este arquivo |

`.claude/skills` e `.agents/skills` (Codex) são links simbólicos para `.instructions/skills`, e o `CLAUDE.md` importa este arquivo. Edite sempre os originais em `.instructions/`.

## Ambiente

- Gerencie dependências com `uv`: `uv sync`, `uv add <pacote>` e `uv run <comando>`. Não use `pip install`.
- Valide as mudanças com `uv run pytest -q` na raiz.

## Nomes no código

- Escreva identificadores em inglês: módulos, pacotes, classes, funções, métodos, parâmetros, variáveis, constantes e arquivos de teste. Docstrings, comentários e textos exibidos ao usuário continuam em português.
- Use `PascalCase` em classes (`EventAccess`), `snake_case` em funções, métodos, variáveis e módulos (`can_view`, `event_registration.py`), `UPPER_SNAKE_CASE` em constantes (`MAX_NAME_LENGTH`) e o prefixo `_` no que é privado ao módulo ou à classe (`_validate_name`). Em JavaScript, use `camelCase` em funções e variáveis.
- Os nomes que atravessam camadas também ficam em inglês: atributos `name` do formulário, chaves JSON das rotas, chaves de sessão, variáveis de contexto e de `{% set %}` nos templates, nomes de rota em `url_for` e parâmetros de URL.
- Ficam em português, como já estão: colunas e tabelas do banco (`TB_EVENTO`, `NO_FISCAL`), caminhos das URLs (`/cadastro/evento`), ids, classes CSS e atributos `data-*` do HTML (`#formulario-teste`, `.acoes`, `data-sem-confirmacao`) e valores que compõem classes CSS (`"sucesso"`, `"previsto"`). Os novos seguem o mesmo padrão.
- Funções booleanas começam por `is_`, `has_` ou `can_`. Prefira verbos consistentes: `get_` lê um registro, `list_` lê vários, `fetch_` consulta um serviço ou uma autorização, `find_` procura correspondências, `parse_` converte entrada, `validate_` aplica regras, `insert_`/`update_` gravam.

### Atributos que espelham colunas

Nas classes de tabela (`models.py`), cada atributo sai da coluna por uma regra fixa, para que um leve ao outro:

| Prefixo da coluna | Atributo | Exemplo |
| --- | --- | --- |
| `ID_` | `<x>_id`; a chave da própria tabela é `id` | `ID_ENTIDADE` → `entity_id` |
| `CO_` | `<x>_code` | `CO_PERFIL` → `profile_code` |
| `NO_` | `<x>_name` | `NO_ARQUIVO` → `file_name` |
| `IC_` | `is_<x>` ou `has_<x>`, tipo `bool` | `IC_ESTRANGEIRO` → `is_foreign` |
| `DH_` / `DT_` | `<x>_at` / `<x>_date` | `DH_CRIACAO` → `created_at` |
| `NU_` | `<x>_number` | `NU_INICIAL` → `initial_number` |
| `DE_`, `TX_`, `VR_`, `QT_`, `SG_`, `ED_` | o corpo traduzido, com a unidade da coluna | `VR_FREQUENCIA_MHZ` → `frequency_mhz` |

- O sujeito da própria tabela sai do nome: `NO_ENTIDADE` em `Entity` é `name`; `CO_ETIQUETA` em `TaggingLabel` é `code`.
- O glossário abaixo prevalece: `TX_OBSERVACAO` → `notes`, `SG_UF` → `state`.
- A conversão de tipo fica em `columns()` e `from_row()` (`bool` ↔ `IC_` 0/1).
- Os campos do `<Módulo>FormData` são os `name` do HTML e seguem a mesma regra quando o campo leva uma coluna: `name="equipment_type_code"` vai para `CO_TIPO_EQUIPAMENTO`, `name="is_equipment_approved"` para `IC_EQUIPAMENTO_HOMOLOGADO`. Listas paralelas vão no plural, com a unidade da coluna (`frequencies_mhz`, `label_codes`, `responsible_document_codes`). Campos sem coluna, como `location`, `in_group` e `scope`, ficam com o nome da tela.

Glossário do domínio:

| Português | Código |
| --- | --- |
| fiscal | `fiscal` (plural `fiscais`), exceção mantida em português por clareza |
| ação de inspeção/fiscalização | `inspection_action`, `action` |
| comprovante (da ação) | `receipt` |
| evento | `event` |
| equipe | `team` |
| responsável | `responsible` |
| participante | `participant` |
| município | `municipality` (UF: `state`) |
| perfil de acesso (Fiscal, Coordenador...) | `role` |
| perfil do usuário (nome, e-mail, cargo) | `profile` |
| cadastro | `registration` |
| consulta | `query`, `lookup` (consulta a um serviço) |
| teste e etiquetagem | `tagging` (nomes de rota e classes: `registration_tagging`, `TaggingHandler`); `has_labeling_test` só no indicador do evento e do grupo `IC_TESTE_ETIQUETAGEM` |
| observação | `notes` |
| aviso | `notice` |
| situação (do evento) | `status` |
| ticket | `ticket`; registrar (andamento), relatar, conferir e devolver são as ações do tratamento (`TICKET_ACTIONS`) |
| incidente | `issue` (`registration_issue`, `query_issue`); a tabela continua `TB_INCIDENTE` |
| emissão suspeita | `emission` (`registration_suspicious_emission`) |
| UTE (Uso Temporário do Espectro) | `ute`; ato do SEI: `act`; estação: `station` |
