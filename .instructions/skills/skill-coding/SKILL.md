---
name: skill-coding
description: Define os padrões de escrita, organização, legibilidade, documentação e qualidade de código do appEventos. Deve ser utilizada durante a criação, alteração, revisão ou refatoração de código.
---



# Padrões de desenvolvimento de código

## 1. Referências complementares

Consultar os documentos correspondentes à natureza da implementação:

- [coding-python.md](./coding-python.md): padrões de desenvolvimento em Python.
- [coding-web.md](./coding-web.md): padrões de desenvolvimento em HTML, CSS e JavaScript.

As diretrizes gerais desta skill são aplicáveis a todo o código produzido no projeto.

Antes de implementar comportamento que dependa de regra de negócio, consulte o [REGRAS.md](../../REGRAS.md). Não invente regras para preencher lacunas nem altere as existentes sem autorização; pergunte quando a regra faltar ou for ambígua e comunique divergências entre o documento e o código. Validações necessárias à integridade ou à segurança ficam no backend, nunca só na interface.

## 2. Filosofia de desenvolvimento

- Priorizar código simples, elegante, legível e de fácil manutenção.
- Preferir soluções diretas a abstrações desnecessárias.
- Evitar código excessivamente verboso.
- Priorizar a legibilidade em relação à redução artificial da quantidade de linhas.
- Evitar overengineering e otimizações prematuras.
- Implementar somente as funcionalidades necessárias ao escopo solicitado.
- Não criar mecanismos genéricos para problemas que ainda não existem.
- Preservar a consistência com os padrões estabelecidos no projeto.

## 3. Organização do código

- Aplicar os princípios KISS, DRY e YAGNI de maneira pragmática.
- Separar responsabilidades de forma clara.
- Manter funções e componentes coesos.
- Evitar funções excessivamente extensas ou com múltiplas responsabilidades.
- Evitar fragmentar operações simples em diversas funções auxiliares.
- Evitar níveis excessivos de aninhamento.
- Reutilizar implementações existentes antes de criar novas.
- Não criar arquivos, classes ou módulos sem uma responsabilidade claramente definida.
- Não transformar toda operação simples em uma abstração reutilizável.

## 4. Nomenclatura

- Utilizar nomes claros, semânticos e representativos da responsabilidade de cada elemento.
- Evitar abreviações obscuras ou ambíguas.
- Evitar nomes genéricos como `data`, `obj`, `temp`, `aux` e `result` quando houver uma alternativa mais descritiva.
- Preservar a convenção de idioma adotada pelo módulo.
- Não misturar idiomas arbitrariamente na nomenclatura.
- Evitar nomes excessivamente longos quando o contexto já esclarece sua finalidade.

## 5. Documentação e comentários

- Produzir código cuja estrutura seja naturalmente compreensível.
- Documentar interfaces, contratos, regras de negócio e comportamentos não triviais.
- Utilizar comentários para explicar decisões, motivações e particularidades da implementação.
- Não utilizar comentários que apenas descrevam literalmente a instrução seguinte.
- Evitar comentários redundantes, decorativos ou excessivamente extensos.
- Atualizar a documentação quando o comportamento da implementação for alterado.
- Não manter comentários obsoletos ou incompatíveis com o código.

## 6. Tratamento de erros

- Tratar erros de maneira explícita e contextualizada.
- Evitar tratamentos genéricos que ocultem a causa original do problema.
- Não ignorar silenciosamente exceções.
- Não utilizar exceções como mecanismo ordinário de controle de fluxo quando houver uma alternativa mais simples.
- Evitar validações redundantes em diferentes camadas.
- Validar dados nas fronteiras apropriadas da aplicação.
- Não expor informações sensíveis em mensagens de erro ou logs.

## 7. Alteração de código existente

Antes de modificar uma implementação:

- Compreender sua finalidade e suas dependências.
- Identificar funções, componentes e recursos que possam ser reutilizados.
- Preservar contratos e comportamentos existentes, salvo quando a alteração for intencional.
- Restringir as modificações ao escopo solicitado.
- Evitar refatorações não relacionadas à tarefa.
- Não sobrescrever alterações realizadas pelo desenvolvedor.
- Remover código comprovadamente obsoleto quando diretamente relacionado à alteração.

## 8. Dependências

- Priorizar os recursos nativos da linguagem e as bibliotecas já utilizadas no projeto.
- Não introduzir novas dependências para resolver problemas triviais.
- Avaliar a necessidade, manutenção e impacto de novas bibliotecas.
- Não substituir tecnologias estabelecidas sem autorização.

## 9. Código temporário

- Não misturar scripts temporários com o código principal da aplicação.
- Não versionar arquivos de diagnóstico, experimentação ou testes descartáveis.
- Remover prints, mocks temporários e mecanismos de depuração após sua utilização.
- Preservar testes automatizados que possuam valor permanente para o projeto.

## 10. Validação da implementação

Antes de concluir uma alteração:

- Verificar a conformidade com os padrões desta skill.
- Verificar a existência de código duplicado ou desnecessário.
- Verificar imports, variáveis e funções não utilizados.
- Executar os mecanismos de lint, formatação e testes disponíveis no projeto.
- Verificar possíveis regressões.
- Informar eventuais limitações ou validações que não puderam ser executadas.