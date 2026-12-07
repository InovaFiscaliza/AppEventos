# Padrões de código Web

## 1. Princípios gerais

- Priorize código HTML, CSS e JavaScript simples, elegante, legível e de fácil manutenção.
- Separe estrutura, apresentação e comportamento.
- Preserve a consistência com os componentes existentes.
- Priorize recursos nativos do navegador.
- Evite abstrações, fragmentações e mecanismos de reutilização excessivos.
- Não introduza frameworks ou bibliotecas sem necessidade técnica e autorização.
- Siga as regras de nomes e idioma do [AGENTS.md](../../../AGENTS.md#nomes-no-código).

## 2. HTML

- Utilize HTML semântico.
- Mantenha a hierarquia dos elementos clara e organizada.
- Utilize indentação consistente.
- Evite aninhamento excessivo de elementos.
- Evite elementos intermediários que não possuam responsabilidade estrutural, visual ou funcional.
- Utilize elementos `div` e `span` quando não houver alternativas semanticamente mais apropriadas.
- Utilize identificadores únicos.
- Associe labels aos respectivos campos de formulário.
- Utilize elementos `button` para ações e elementos `a` para navegação.
- Evite estilos inline.
- Evite JavaScript inline e atributos de eventos como `onclick`.
- Não utilize elementos HTML exclusivamente para produzir espaçamentos visuais.
- Evite atributos `class` excessivamente extensos.

## 3. Filosofia de desenvolvimento CSS

O CSS deve permitir que o desenvolvedor identifique, de maneira rápida e direta, quais propriedades determinam a aparência de um elemento.

A legibilidade, a previsibilidade e a rastreabilidade dos estilos devem prevalecer sobre a reutilização excessiva de código.

- Priorize uma abordagem semântica e orientada a componentes.
- Evite a fragmentação de estilos em diversas classes utilitárias.
- Evite arquiteturas baseadas predominantemente em classes atômicas.
- Evite a agregação excessiva de classes CSS em um mesmo elemento HTML.
- Evite criar classes genéricas para representar propriedades CSS isoladas.
- Não crie abstrações CSS apenas para reduzir a repetição de poucas propriedades.
- Aceite pequenas repetições quando elas favorecerem a compreensão e a manutenção do código.
- Não introduza frameworks utility-first, como Tailwind CSS, sem autorização explícita.

## 4. Composição de classes CSS

Cada componente deve possuir, preferencialmente, uma classe principal que represente sua responsabilidade visual e semântica.

A classe principal deve concentrar as propriedades necessárias à compreensão da estrutura e da aparência do componente.

Classes complementares devem ser utilizadas principalmente para representar:

- Variantes do componente.
- Estados do componente.
- Comportamentos compartilhados devidamente justificados.

Evite estabelecer limites arbitrários para a quantidade de classes. Entretanto, a necessidade de diversas classes para construir a aparência básica de um elemento deve ser considerada um indício de fragmentação excessiva.

### Implementação a evitar

```html
<div class="card bg-white rounded shadow-sm flex
            flex-col gap-3 p-4 border">
    ...
</div>
```

### Implementação preferencial

```html
<div class="event-card">
    ...
</div>
```

```css
.event-card {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 16px;
    background-color: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: 8px;
    box-shadow: var(--shadow-sm);
}
```

### Utilização de variantes

```html
<button class="button button-primary">
    Salvar
</button>

<button class="button button-danger">
    Excluir
</button>
```

```css
.button {
    padding: 8px 16px;
    border: none;
    border-radius: 6px;
    cursor: pointer;
}

.button-primary {
    background-color: var(--color-primary);
    color: var(--color-on-primary);
}

.button-danger {
    background-color: var(--color-danger);
    color: var(--color-on-danger);
}
```

A classe complementar deve representar uma variação clara do componente, e não uma coleção arbitrária de propriedades visuais.

## 5. Rastreabilidade e previsibilidade dos estilos

- Mantenha as propriedades de um componente concentradas em um local claramente identificável.
- Evite distribuir declarações de uma mesma classe entre diversos arquivos CSS.
- Mantenha os estilos principais, variantes, estados e regras responsivas de um componente próximos entre si.
- Evite cadeias de sobrescrita entre classes genéricas e específicas.
- Evite depender da ordem de carregamento dos arquivos para resolver conflitos de estilo.
- Evite seletores excessivamente específicos.
- Evite seletores com múltiplos níveis de dependência hierárquica.
- Evite seletores globais que produzam efeitos inesperados em outros componentes.
- Evite o uso de identificadores HTML como seletores de estilo.
- Não utilize `!important` como solução habitual para conflitos de especificidade.
- Identifique a origem de um conflito antes de adicionar uma nova regra CSS.
- Não corrija problemas visuais adicionando sucessivas camadas de sobrescrita.
- Preserve a herança natural do CSS quando ela for previsível e intencional.

### Implementação a evitar

```css
.page .content .event-card .card-body .title {
    font-size: 16px !important;
}
```

### Implementação preferencial

```css
.event-card-title {
    font-size: 16px;
}
```

## 6. Nomenclatura CSS

- Utilize `kebab-case` para classes e propriedades customizadas.
- Utilize nomes que representem a responsabilidade do componente.
- Evite nomes baseados exclusivamente em características visuais, como `blue-box`, `large-text` ou `margin-10`.
- Evite nomes genéricos que dificultem a identificação da finalidade do elemento.
- Utilize prefixos semânticos quando necessário para relacionar elementos pertencentes ao mesmo componente.
- Preserve as convenções existentes no projeto.
- Não introduza metodologias complexas de nomenclatura sem necessidade.

### Exemplos

```css
.consulta-cartao {}
.consulta-busca {}
.consulta-busca-painel {}
.consulta-busca-acoes {}

.teste-etiquetas {}
.teste-remover {}
```

A nomenclatura deve permitir identificar a responsabilidade de uma classe sem depender da leitura de toda a sua implementação.

## 7. Organização das propriedades CSS

Organize as propriedades CSS por responsabilidade, preferencialmente na seguinte ordem:

1. Posicionamento.
2. Layout e alinhamento.
3. Dimensões.
4. Espaçamentos.
5. Tipografia.
6. Cores e fundos.
7. Bordas e efeitos visuais.
8. Interações, transições e animações.

Mantenha propriedades relacionadas próximas entre si.

### Exemplo

```css
.event-card {
    position: relative;

    display: flex;
    flex-direction: column;
    gap: 12px;

    width: 100%;
    min-height: 120px;

    padding: 16px;

    font-size: 14px;
    line-height: 1.5;

    color: var(--color-text);
    background-color: var(--color-surface);

    border: 1px solid var(--color-border);
    border-radius: 8px;
    box-shadow: var(--shadow-sm);

    transition: box-shadow 150ms ease;
}
```

- Utilize uma propriedade por linha.
- Evite declarações excessivamente condensadas.
- Utilize propriedades abreviadas quando não ocultarem informações relevantes.
- Não duplique propriedades sem justificativa técnica.
- Utilize linhas em branco para separar grupos de propriedades quando isso favorecer a leitura.

## 8. Variáveis CSS

Utilize propriedades customizadas para centralizar valores compartilhados e preservar a consistência visual da aplicação.

- Centralize cores, tipografia, espaçamentos recorrentes, bordas e sombras quando houver necessidade de padronização.
- Utilize nomes semânticos para as variáveis.
- Reutilize as variáveis existentes antes de criar novas.
- Não transforme todo valor literal em uma variável CSS.
- Evite cadeias excessivas de referências entre variáveis.
- Não utilize variáveis para ocultar propriedades que deveriam estar explícitas na definição do componente.
- Preserve a facilidade de identificação do valor efetivamente aplicado.

### Exemplo

```css
:root {
    --color-primary: #2563eb;
    --color-surface: #ffffff;
    --color-text: #1f2937;
    --color-border: #d1d5db;

    --border-radius-sm: 4px;
    --border-radius-md: 8px;
}
```

Os valores apresentados são ilustrativos. A identidade visual efetiva está na [skill-devfrontend](../skill-devfrontend/SKILL.md#6-identidade-visual).

## 9. Organização dos arquivos CSS

A distribuição do CSS entre os arquivos do projeto está na [skill-devfrontend](../skill-devfrontend/SKILL.md). Evite tanto um arquivo único excessivamente extenso quanto arquivos pequenos para elementos triviais.

## 10. Dimensionamento e unidades CSS

O dimensionamento dos elementos deve favorecer a adaptação da interface a diferentes resoluções, dimensões de viewport, configurações de navegador e preferências de acessibilidade do usuário.

- Priorize unidades relativas e dimensionamento fluido.
- Evite o uso indiscriminado de unidades absolutas, especialmente `px`.
- Utilize `rem` preferencialmente para fontes, espaçamentos e dimensões relacionadas à escala geral da interface.
- Utilize `em` quando o dimensionamento precisar acompanhar a escala tipográfica do próprio elemento.
- Utilize `%` para dimensões proporcionais ao elemento contêiner.
- Utilize `fr` para distribuição proporcional de espaços em CSS Grid.
- Utilize unidades de viewport, como `vw`, `vh`, `dvh` e `svh`, quando o dimensionamento depender efetivamente da área visível do navegador.
- Utilize `min()`, `max()` e `clamp()` quando favorecerem o dimensionamento fluido.
- Priorize `min-width`, `max-width`, `min-height` e `max-height` em relação a dimensões rígidas, quando necessário.
- Permita que o conteúdo determine naturalmente as dimensões dos componentes.
- Evite definir simultaneamente largura e altura fixas sem necessidade.
- Evite fontes com tamanhos absolutos que dificultem a adaptação às preferências do usuário.
- Preserve a capacidade de ampliação da interface por meio do zoom do navegador.
- Não utilize dimensões fixas baseadas exclusivamente na resolução do monitor utilizado durante o desenvolvimento.
- Utilize `px` quando houver justificativa técnica, como bordas finas e detalhes visuais que não precisem acompanhar a escala da interface.
- Não substitua mecanicamente todos os valores em `px` por outras unidades. Escolha a unidade de acordo com a responsabilidade da propriedade.

### Implementação a evitar

```css
.event-card {
    width: 800px;
    height: 300px;
    padding: 24px;
    font-size: 16px;
}
```

### Implementação preferencial

```css
.event-card {
    width: 100%;
    max-width: 50rem;
    padding: 1.5rem;
    font-size: 1rem;
}
```

## 11. Responsividade e adaptabilidade

A interface do appEventos deve ser capaz de se adaptar a diferentes dispositivos, resoluções e navegadores, incluindo:

- Monitores Full HD e superiores.
- Monitores HD.
- Notebooks.
- Tablets.
- Smartphones.
- Janelas de navegador redimensionadas.
- Diferentes níveis de zoom do navegador.

### Diretrizes

- Priorize layouts fluidos em vez de layouts rígidos.
- Utilize Flexbox e CSS Grid como mecanismos principais de organização espacial.
- Permita a reorganização natural dos componentes conforme o espaço disponível.
- Utilize `flex-wrap` quando os elementos puderem ocupar múltiplas linhas.
- Utilize `auto-fit`, `auto-fill` e `minmax()` para construção de grids adaptáveis.
- Utilize media queries para alterações estruturais que não possam ser resolvidas naturalmente pelo layout.
- Considere a largura disponível para o conteúdo, e não apenas a resolução física do dispositivo.
- Defina breakpoints de acordo com as necessidades do layout, evitando valores arbitrários associados exclusivamente a modelos de dispositivos.
- Evite posicionamento absoluto para estruturar layouts convencionais.
- Evite cálculos manuais de posicionamento que possam ser resolvidos pelos mecanismos nativos do CSS.
- Evite rolagem horizontal na página.
- Permita rolagem horizontal localizada em componentes que necessitem dela, como tabelas extensas.
- Garanta que textos longos não comprometam a estrutura dos componentes.
- Garanta que imagens e outros elementos de mídia respeitem as dimensões de seus contêineres.
- Não oculte funcionalidades essenciais em dispositivos com telas menores.
- Não utilize JavaScript para resolver problemas de dimensionamento que possam ser tratados diretamente pelo CSS.
- Evite criar implementações HTML distintas para desktop e smartphone quando um único componente responsivo for suficiente.
- Priorize propriedades CSS amplamente suportadas pelos navegadores utilizados no ambiente institucional.
- Não dependa de comportamentos exclusivos de um navegador.

### Exemplo de grid adaptável

```css
.event-grid {
    display: grid;
    grid-template-columns: repeat(
        auto-fit,
        minmax(min(100%, 18rem), 1fr)
    );
    gap: 1rem;
}
```

O grid deve reorganizar automaticamente seus componentes conforme o espaço disponível, sem depender de uma quantidade excessiva de media queries.

## 12. Estados dos componentes

- Utilize pseudoclasses nativas, como `:hover`, `:focus-visible`, `:disabled` e `:checked`, quando apropriado.
- Utilize classes de estado quando o comportamento não puder ser representado adequadamente por recursos nativos.
- Mantenha os estados próximos à definição principal do componente.
- Não dependa exclusivamente de `:hover` para disponibilizar informações ou funcionalidades, considerando dispositivos com telas sensíveis ao toque.
- Preserve estados de foco identificáveis para navegação por teclado.
- Evite alterações de estado que provoquem deslocamentos inesperados no layout.
- Preserve a consistência visual e funcional dos componentes independentemente do dispositivo utilizado.

## 13. Templates HTML

- Reutilize layouts, componentes e fragmentos existentes.
- Evite duplicar estruturas HTML entre páginas.
- Utilize os mecanismos de composição disponibilizados pelo sistema de templates existente.
- Mantenha a lógica de apresentação simples.
- Não fragmente estruturas HTML triviais em diversos templates.
- Não implemente regras de negócio nos templates.
- Não execute consultas ao banco de dados diretamente na camada de apresentação.
- Preserve os mecanismos de escaping de conteúdo dinâmico.
- Não desabilite o escaping sem justificativa técnica.

## 14. JavaScript

- Utilize `const` por padrão e `let` quando houver necessidade de reatribuição.
- Evite o uso de `var`.
- Utilize `camelCase` para funções, parâmetros e variáveis.
- Utilize `PascalCase` para classes.
- Utilize `UPPER_CASE` para constantes de configuração.
- Prefira comparações estritas com `===` e `!==`.
- Utilize `async/await` quando favorecer a legibilidade.
- Trate falhas em operações assíncronas.
- Evite variáveis globais.
- Evite funções excessivamente extensas.
- Evite fragmentar operações simples em diversas funções auxiliares.
- Evite abstrações e mecanismos genéricos sem necessidade.
- Utilize `addEventListener` para associação de eventos.
- Evite duplicação de listeners e inicializações.
- Não introduza dependências externas para operações simples do DOM.

## 15. Manipulação do DOM

- Centralize comportamentos relacionados ao mesmo componente.
- Evite consultas repetitivas e desnecessárias ao DOM.
- Utilize atributos `data-*` para associar informações e comportamentos aos elementos quando apropriado.
- Evite acoplar comportamentos JavaScript exclusivamente a classes visuais.
- Prefira `textContent` para inserção de conteúdo textual.
- Não utilize `innerHTML` com conteúdo não confiável.
- Preserve a integridade dos componentes durante atualizações dinâmicas.
- Prefira alterar estados por meio de classes CSS em vez de modificar individualmente diversas propriedades de estilo pelo JavaScript.

### Exemplo

```javascript
card.classList.add("is-selected");
```

Evite:

```javascript
card.style.backgroundColor = "#eff6ff";
card.style.borderColor = "#2563eb";
card.style.borderWidth = "1px";
```

## 16. Comunicação com o backend

- Reutilize os mecanismos de comunicação existentes.
- Trate adequadamente respostas HTTP e falhas de comunicação.
- Não presuma que toda resposta HTTP representa uma operação bem-sucedida.
- Evite requisições duplicadas.
- Evite o envio múltiplo de formulários durante o processamento.
- Não insira credenciais ou segredos no código JavaScript.
- Não utilize o frontend como fonte definitiva de autorização.
- Não duplique regras de negócio que pertencem ao backend.
- Preserve os contratos estabelecidos pelas APIs.

## 17. Documentação de código

- Escreva a documentação em português, preservando os nomes em inglês de funções, parâmetros, tipos e APIs.
- Utilize JSDoc para funções JavaScript que precisam de documentação.
- Descreva a responsabilidade da função, seus parâmetros, retornos e comportamentos relevantes.
- Comente variáveis de escopo do arquivo quando sua responsabilidade ou seu ciclo de vida não estiver claro.
- Utilize comentários próximos ao código para explicar decisões, restrições de integrações e detalhes difíceis de inferir.
- Documente estruturas HTML complexas quando isso favorecer a manutenção.
- Documente decisões CSS não evidentes.
- Utilize comentários para identificar seções relevantes de arquivos CSS extensos.
- Evite comentários decorativos, redundantes ou que apenas repitam a implementação.
- Em tarefas de documentação, preserve o comportamento do código.

### Exemplo de documentação JavaScript

```javascript
/**
 * Normaliza o nome recebido de um formulário.
 *
 * @param {string} name - Nome informado pelo usuário.
 * @returns {string} Nome sem espaços nas extremidades.
 */
function normalizeName(name) {
    return name.trim();
}
```

## 18. Acessibilidade

- Utilize elementos interativos semanticamente adequados.
- Preserve a navegação por teclado.
- Mantenha estados de foco identificáveis.
- Utilize atributos ARIA quando necessários.
- Não substitua recursos semânticos nativos por implementações artificiais.
- Não dependa exclusivamente de cores para comunicar estados e informações.
- Preserve o contraste adequado entre textos e fundos.

## 19. Validação da implementação

Antes de concluir uma alteração:

- Verifique se os estilos aplicados aos elementos são facilmente identificáveis.
- Verifique a existência de agregações excessivas de classes CSS.
- Verifique conflitos de especificidade e sobrescritas desnecessárias.
- Verifique a existência de estilos, funções e eventos não utilizados.
- Verifique erros no console do navegador.
- Verifique falhas nas requisições HTTP.
- Verifique o funcionamento dos componentes alterados.
- Verifique possíveis regressões em componentes compartilhados.
- Verifique a conformidade com a identidade visual do projeto.
- Execute os mecanismos de validação disponíveis.
- Informe eventuais limitações ou validações que não puderam ser executadas.