# Padrões de código Python

## 1. Convenções gerais

- Siga as recomendações da PEP 8 e da PEP 257, respeitando as convenções específicas desta skill.
- Siga as regras de nomes e o glossário do [AGENTS.md](../../../AGENTS.md#nomes-no-código).
- Formate e verifique o código com o Ruff na configuração padrão: `uvx ruff format src tests` e `uvx ruff check src tests`.
- Limite as linhas a 88 colunas, o padrão do Ruff, inclusive em docstrings e comentários, que o formatador não quebra.

## 2. Funções e métodos

- Crie funções com responsabilidade bem definida.
- Priorize funções curtas, coesas e compreensíveis.
- Evite código excessivamente verboso.
- Utilize retornos antecipados quando reduzirem o aninhamento.
- Evite funções internas sem necessidade.
- Evite fragmentar operações simples em diversas funções auxiliares.
- Evite parâmetros booleanos que alterem substancialmente o comportamento da função.
- Evite assinaturas com quantidade excessiva de parâmetros.
- Não crie classes quando uma função simples for suficiente.
- Não estabeleça limites arbitrários de linhas que prejudiquem a coesão da implementação.

## 3. Tipagem

- Utilize type hints nos parâmetros e retornos das funções.
- Priorize tipos específicos em vez de tipos genéricos.
- Evite o uso indiscriminado de `Any`.
- Utilize a sintaxe moderna de tipagem compatível com a versão Python do projeto.
- Utilize modelos estruturados quando houver necessidade real de representar contratos de dados.
- Não introduza estruturas complexas de tipagem para operações triviais.
- Mantenha a coerência entre os type hints, as docstrings e o comportamento efetivo da implementação.

## 4. Documentação de código

- Escreva a documentação em português, preservando os nomes em inglês de funções, parâmetros, tipos e APIs.
- Documente módulos, classes, funções e métodos públicos de Python ao criá-los ou alterar seu contrato.
- Documente funções e métodos privados quando apresentarem comportamentos não triviais.
- Use docstrings com aspas triplas. Comece com uma frase curta que descreva a responsabilidade. Após uma linha em branco, explique regras de negócio, efeitos colaterais ou decisões relevantes quando houver.
- Nas docstrings de funções e métodos, use as seções `Args:` e `Returns:`, nessa ordem. Em `tests/`, as docstrings seguem a [skill-testing](../skill-testing/SKILL.md).
- Em `Args:`, escreva `nome (tipo): descrição`. Omita `self` e `cls` e use `None.` quando não houver argumentos.
- Em `Returns:`, informe o tipo e o significado do retorno, incluindo o que representam valores vazios ou opcionais. Use `None.` quando a função apenas produzir efeitos colaterais e não retornar um valor.
- Acrescente `Raises:` depois de `Returns:` quando o contrato incluir exceções relevantes para o chamador. Descreva em que condição cada exceção é levantada.
- Use comentários próximos ao código para explicar decisões, restrições de integrações e detalhes difíceis de inferir.
- Evite repetir o que a expressão já diz.
- Mantenha a documentação atualizada e coerente com a implementação.
- Em tarefas de documentação, preserve o comportamento do código.

### Exemplo de docstring simples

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

### Exemplo de docstring com exceções

```python
def calculate_duration(start: datetime, end: datetime) -> timedelta:
    """Calcula a duração de um evento.

    Args:
        start (datetime): Data e horário de início.
        end (datetime): Data e horário de encerramento.

    Returns:
        timedelta: Intervalo entre o início e o encerramento.

    Raises:
        ValueError: Quando o encerramento for anterior ao início.
    """
    if end < start:
        raise ValueError("O encerramento não pode ser anterior ao início.")

    return end - start
```

### Exemplo de docstring sem argumentos ou retorno

```python
def clear_cache() -> None:
    """Limpa o cache de dados da aplicação.

    Args:
        None.

    Returns:
        None.
    """
    cache.clear()
```

## 5. Imports

- Organize imports em biblioteca padrão, bibliotecas externas e módulos internos.
- Evite imports com wildcard.
- Remova imports não utilizados.
- Evite dependências circulares.
- Mantenha imports no início do módulo, salvo quando houver justificativa técnica.
- Respeite a ordenação definida pelas ferramentas de formatação do projeto.

## 6. Estruturas de controle

- Evite condicionais excessivamente aninhadas.
- Utilize guard clauses quando apropriado.
- Utilize comprehensions quando favorecerem a legibilidade.
- Evite comprehensions complexas ou com múltiplos níveis.
- Evite expressões ternárias encadeadas.
- Não condense múltiplas operações em uma única linha apenas para reduzir o tamanho do código.
- Priorize estruturas de controle explícitas quando facilitarem a compreensão da implementação.

## 7. Exceções

- Capture exceções específicas.
- Restrinja blocos `try` às operações que efetivamente podem falhar.
- Preserve a causa original das exceções quando necessário.
- Não utilize `except:` indiscriminadamente.
- Não utilize `except Exception: pass`.
- Evite capturar exceções apenas para relançá-las sem adicionar contexto.
- Não retorne valores ambíguos para representar falhas.
- Não silencie erros para simular o funcionamento correto da aplicação.

## 8. Validação de dados

- Utilize os mecanismos de validação já estabelecidos no projeto.
- Evite repetir validações que já foram executadas de maneira confiável.
- Separe validações estruturais de regras de negócio.
- Utilize mensagens de erro claras e contextualizadas.
- Não crie funções auxiliares para cada validação trivial.
- Evite verificações defensivas excessivas quando os contratos de entrada já garantirem a integridade dos dados.
- Preserve as validações necessárias nas fronteiras de confiança da aplicação.

## 9. Logging

- Utilize o módulo `logging`, com `logger = logging.getLogger(__name__)` no início do módulo.
- Não utilize `print()` como mecanismo permanente de logging.
- Utilize níveis de logging coerentes com a natureza da informação.
- Registre informações suficientes para diagnóstico.
- Evite logs redundantes ou excessivos.
- Não registre credenciais, tokens ou informações pessoais desnecessárias.

## 10. Recursos externos

- Utilize context managers para gerenciamento de recursos quando aplicável.
- Configure timeouts em requisições externas.
- Garanta o encerramento adequado de conexões e arquivos.
- Evite operações bloqueantes em contextos assíncronos.
- Não utilize programação assíncrona indiscriminadamente.
- Reutilize os mecanismos existentes de comunicação com serviços externos.

## 11. Configurações e constantes

- Evite valores mágicos cujo significado não seja evidente.
- Centralize configurações de ambiente.
- Utilize os mecanismos existentes em `config.py` quando apropriado.
- Não espalhe URLs, credenciais ou parâmetros de infraestrutura pelo código.
- Não transforme todo valor literal em uma constante sem necessidade.
- Evite duplicar configurações existentes.

## 12. Qualidade e manutenção

- Não introduza código morto.
- Não mantenha implementações antigas comentadas.
- Não duplique funções utilitárias existentes.
- Evite abstrações especulativas.
- Evite dependências desnecessárias.
- Preserve a compatibilidade com a versão Python utilizada pelo projeto.
- Restrinja refatorações ao escopo da tarefa.
- Execute lint e testes relacionados à implementação realizada.
- Informe eventuais limitações ou validações que não puderam ser executadas.