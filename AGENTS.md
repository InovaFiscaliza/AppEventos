# Instruções para agentes no AppEventos

## Organização de `src`

- Use `src/main.py` para montar o FastAPI, registrar roteadores e publicar os arquivos estáticos. O ponto de entrada é `src.main:app`.
- Centralize configurações da aplicação em `src/config.py` e parâmetros de conexão ao PostgreSQL em `src/infra/events_db.py`.
- Use `src/web/routers/` para declarar endpoints, receber parâmetros HTTP, chamar a operação correspondente e montar a resposta. Os roteadores espelham as pastas de templates: `index.py` (página inicial), `header.py` (seleção do evento de trabalho e do modo), `registration.py` (menu `/cadastro` e todos os cadastros) e `query.py` (menu `/consulta` e todas as consultas). Dentro de cada um, as rotas ficam agrupadas por assunto com um comentário `# --- Assunto ---`. Mantenha templates em `src/web/templates/` nesta estrutura: `base.html` e `index.html` na raiz; `header/` (`event_select`, `header`, `side_menu`, `user_menu`); `registration/` com uma tela por tipo (`event_reg`, `tagging_reg`, `issue_reg`, `emission_reg`); `query/` com uma tela por consulta (`event_query`, `event_query_detail`, `tagging_query`, `tagging_query_detail`, `issue_query`, `emission_query`); e `shared/` com o que várias telas usam. Recursos de um formulário (CSS e JS) ficam no próprio template compartilhado do formulário.
- Coloque CSS, JavaScript, imagens e fontes em `src/web/static/`. Nos templates, gere URLs de recursos com `url_for('static', path=...)` e informe o caminho relativo a esse diretório.
- Organize as regras por funcionalidade. Use `src/modules/events/` para o cadastro e a localização de eventos e `src/modules/fiscais/` para os fiscais e o acesso corporativo. Nomeie cada módulo pela operação que realiza, como `event_registration.py`.
- Em `src/modules/`, cada módulo expõe uma classe com o nome do arquivo (`event_registration.py` → `EventRegistration`). Tipos de dados compartilhados (modelos de formulário, exceções, dataclasses e constantes) ficam em `models.py` da funcionalidade. O SQL fica somente nas classes `*Handler`, que herdam de `EventsDb`.
- Em `src/utils/`, os clientes de integração externa (eFiscaliza, malha municipal do Ibama) são módulos de funções.
- Toda rota que devolve HTML usa `render_page` (`src/web/rendering.py`) ou `render_event_form` (`src/web/event_form.py`). Não chame `TemplateResponse` diretamente.
- Mantenha validação de negócio e processamento nas funcionalidades. Mantenha formulários HTTP, templates e mapeamento de erros em respostas na camada web. Use `src/modules/session/` para sessão HTTP, cookies e contexto do perfil do cabeçalho.
- Mantenha as gravações relacionadas na mesma unidade de trabalho do `DbHandler`. Use `src/infra/` para a infraestrutura compartilhada de PostgreSQL e logging. O cliente da malha municipal do Ibama e a confirmação do município em `TB_MUNICIPIO` ficam em `src/utils/municipalities_api.py`.
- Use imports absolutos a partir de `src`. Ao mover módulos, atualize os imports, os pontos de substituição nos testes e as referências a arquivos nos templates.
- Execute `uv run pytest -q` na raiz para validar mudanças. Consulte o [README](README.md) para o mapa de arquivos e o comando de execução.

## Nomes no código

- Escreva identificadores em inglês: módulos, pacotes, classes, funções, métodos, parâmetros, variáveis, constantes e arquivos de teste. Docstrings, comentários e textos exibidos ao usuário continuam em português.
- Use `PascalCase` em classes (`EventAccess`), `snake_case` em funções, métodos, variáveis e módulos (`can_view`, `event_registration.py`), `UPPER_SNAKE_CASE` em constantes (`MAX_NAME_LENGTH`) e o prefixo `_` no que é privado ao módulo ou à classe (`_validate_name`). Em JavaScript, use `camelCase` em funções e variáveis.
- Os nomes que atravessam camadas também ficam em inglês: atributos `name` do formulário, chaves JSON das rotas, chaves de sessão, variáveis de contexto e de `{% set %}` nos templates, nomes de rota em `url_for` e parâmetros de URL.
- Ficam como estão: colunas e tabelas do banco (`TB_EVENTO`, `NO_FISCAL`), os caminhos das URLs (`/cadastro/evento`), ids e classes CSS do HTML e valores que compõem classes CSS (`"sucesso"`, `"previsto"`).
- Funções booleanas começam por `is_`, `has_` ou `can_`. Prefira verbos consistentes: `get_` lê um registro, `list_` lê vários, `fetch_` consulta um serviço ou uma autorização, `find_` procura correspondências, `parse_` converte entrada, `validate_` aplica regras, `insert_`/`update_` gravam.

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
| teste e etiquetagem | `tagging` (nomes de rota e classes: `registration_tagging`, `TaggingHandler`); `labeling_test` só no indicador do evento `IC_TESTE_ETIQUETAGEM` |
| observação | `notes` |
| aviso | `notice` |
| situação (do evento) | `status` |
| incidente | `issue` (`registration_issue`, `query_issue`); a tabela continua `TB_INCIDENTE` |
| emissão suspeita | `emission` (`registration_suspicious_emission`) |

## Documentação de código

- Escreva a documentação em português, preservando os nomes (em inglês) de funções, parâmetros, tipos e APIs.
- Documente módulos, classes, funções e métodos públicos de Python ao criá-los ou alterar seu contrato.
- Use docstrings com aspas triplas. Comece com uma frase curta que descreva a responsabilidade. Após uma linha em branco, explique regras de negócio, efeitos colaterais ou decisões relevantes quando houver.
- Use as seções `Args:` e `Returns:`, nessa ordem. Em `Args:`, escreva `nome (tipo): descrição`. Omita `self` e `cls` e use `None.` quando não houver argumentos. Em `Returns:`, informe o tipo e o significado do retorno, incluindo o que representam valores vazios ou opcionais. Use `None.` quando a função apenas produzir efeitos colaterais.
- Acrescente `Raises:` depois de `Returns:` quando o contrato incluir exceções relevantes para o chamador. Descreva em que condição cada exceção é levantada.
- Em JavaScript, use JSDoc para funções que precisam de documentação e comente variáveis de escopo do arquivo quando sua responsabilidade ou seu ciclo de vida não estiver claro.
- Use comentários próximos ao código para explicar decisões, restrições de integrações e detalhes difíceis de inferir. Evite repetir o que a expressão já diz.
- Em tarefas de documentação, preserve o comportamento do código.

Exemplo de docstring Python

```python
def normalize_name(name: str) -> str:
    """Remove espaços das extremidades de um nome.

    Args:
        name (str): Nome recebido do formulário.

    Returns:
        str: Nome sem espaços nas extremidades. Pode ser vazio.
    """
    return name.strip()
```
## Regras de negócio:
Disponível em `.instructions/REGRAS.md`