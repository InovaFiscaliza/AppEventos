---
name: skill-devfrontend
description: Define onde e como organizar o frontend do appEventos (templates Jinja2, CSS e JavaScript por módulo, com a moldura comum em `layout/`) e a identidade visual da aplicação. Indica a pasta de cada template e estático, como os layouts dos menus e os formulários compartilhados se compõem, em que arquivo cada regra CSS ou JS entra e quais tokens visuais reutilizar. Deve ser consultada ao criar, mover ou alterar telas, componentes, estilos ou scripts do navegador.
---

# Organização do frontend do appEventos

Nomes e idioma (ids, classes CSS e `data-*` em português; `name` dos campos e variáveis de contexto em inglês) estão no [AGENTS.md](../../../AGENTS.md#nomes-no-código); estilo de HTML, CSS e JS, em [coding-web.md](../skill-coding/coding-web.md); rotas e pastas, na [skill-devbackend](../skill-devbackend/SKILL.md).

## 1. Pastas

`src/web/` espelha `src/modules/`: cada módulo com tela tem uma pasta com seus templates e estáticos, e `layout/` reúne o que é comum a todas as páginas.

| Pasta | Templates (nome usado no código) | Estáticos (`url_for`) |
|---|---|---|
| `layout/` | `layout/base.html`, `index`, `header`, `side_menu`, `user_menu`, `event_select`, `notice_dialog`, `loading_dialog`, `work_event_picker`, `registration_layout.html` (menu Cadastro) e `query_layout.html` (menu Consulta) | `layout_static`: temas, `layout-<n>.css`, `forms-<n>.css`, `query-<n>.css`, `app-<n>.js`, fontes e imagens |
| `events/` | `events/event_form.html`, `event_reg.html`, `event_query.html`, `event_query_detail.html`, `event_group_*`, `event_card.html` e as etiquetas (`label_svg`, `label_cards`, `label_fields`, `label_preview`, `label_art`) | `events_static`: `event-form-<n>.js`, `label-fields-<n>.js`, `event-group-batches-<n>.js` |
| `tagging/` | `tagging/tagging_form.html`, `tagging_card.html` (cartão da lista), `label_query.html` | `tagging_static`: `tagging-form-<n>.js`, depois do `record-form-<n>.js` |
| `common/` | Telas do teste, da emissão e do incidente: `common/record_reg.html`, `record_query.html`, `record_query_detail.html` e `record_form.html`, que o formulário de cada módulo estende preenchendo o bloco `fields` com os painéis `record_fiscais`, `record_frequencies`, `record_place` e `record_status_field`; `placed_record_card.html`, o cartão da emissão e do incidente; e `common/entity_fields.html`: painel de entidade e responsáveis, uma etapa por vez, incluído pelos formulários que gravam uma entidade (`entity_required` false a deixa opcional; `has_responsibles` false tira os responsáveis, como na UTE) | `common_static`: `record-form-<n>.js`, partes comuns dos formulários de registro no evento (fiscais, entidade, responsáveis, frequências e anexos; ignora as que o formulário não tiver), carregado antes do JS do módulo, e `municipality-<n>.js`, município pelo ponto (emissão e incidente) |
| `emissions/` | `emissions/emission_form.html` | sem JS próprio: usa os de `common/` |
| `issues/` | `issues/issue_form.html` | sem JS próprio: usa os de `common/` |
| `fiscais/` | `fiscais/fiscais.html` (diretório de fiscais) | `fiscais_static`: `fiscais-<n>.css` e `fiscais-<n>.js` |
| `utes/` | `utes/ute_form.html`, incluído por `ute_reg.html`; `ute_query.html`, `ute_query_detail.html` `ute_field.html`, o campo UTE do teste e da emissão; `ute_comparison.html`, a comparação mostrada na consulta dos dois; e `ute_authorized.html`, a tabela de frequências autorizadas | `utes_static`: `utes-<n>.css` e `ute-form-<n>.js` (estações) |
| `tickets/` | `tickets/ticket_layout.html` (moldura do menu), `ticket_list.html`, `ticket_detail.html` e `ticket_form.html`, incluído por `ticket_new.html` e `ticket_edit.html` | `tickets_static`: `tickets-<n>.css`; sem JS próprio |

Em cada módulo, a tela do Cadastro é `<tipo>_reg.html`, a da Consulta é `<tipo>_query.html` (lista) e `<tipo>_query_detail.html` (detalhe), e o formulário usado pelas duas é `<funcionalidade>_form.html`. O teste, a emissão e o incidente só têm o formulário: as três telas são as de `common/`. Um componente usado por vários módulos vai para `layout/` se pertencer à moldura (diálogos, seletores, avisos); senão, fica no módulo dono do dado e os demais o incluem pelo nome (`events/label_svg.html`).

## 2. Templates

- Toda página estende `layout/base.html`. As telas do Cadastro estendem `layout/registration_layout.html` e preenchem `registration_form`; as da Consulta estendem `layout/query_layout.html` e preenchem `query_content`. Um tipo novo entra no dicionário `registration_types` ou `query_types` desse layout.
- Formulários compartilhados recebem `mode`, `form_action` e `read_only` por `{% set %}` antes do `{% include %}`. A consulta reaproveita o formulário em modo leitura; não duplique o formulário.
- Toda tela ou parcial começa com `{# ... #}`, dizendo o que mostra e quais variáveis a rota envia.
- Templates não consultam o banco nem decidem permissões: recebem flags prontas da rota (`read_only`, `can_edit`).
- Use macros só para repetições dentro do mesmo template, como em `user_menu.html`.

## 3. CSS

Ordem de carga: os temas e `layout-<n>.css` vêm de `layout/base.html`. Depois, o `{% block styles %}` dos layouts dos menus acrescenta `forms-<n>.css` e, na Consulta, `query-<n>.css`.

| Arquivo | Conteúdo | Alterar? |
|---|---|---|
| `tema_anatel.css`, `tema_desempenho.css` | Tema institucional exportado do OutSystems (tokens `--color-*`). | Não. Sobrescreva no `layout-<n>.css`. |
| `layout/static/css/layout-<n>.css` | Tudo o que é compartilhado entre as páginas, em seções numeradas: fontes, tokens (`--wf-*`, `--azul`), página, cabeçalho, menus, ícones (`icone-*`), moldura dos menus Cadastro, Consulta e Tickets (`modulo-*`), evento de trabalho, painéis, campos, botões (`.acoes`, `.botao-icone`, `.botao-linha`) e dicas (`data-dica`), diálogos, aviso (`aviso-*`) e utilitários (`.sr-only`). | Sim |
| `layout/static/css/forms-<n>.css` | Formulários do Cadastro e da Consulta. Comum aos formulários: `form-*`, `equipe-*`, `fiscal-*`; só de um: `evento-*` ou `teste-*`. | Sim |
| `layout/static/css/query-<n>.css` | O que só existe na Consulta: listas, selos e filtros (`consulta-*`). | Sim |

- O nome da classe diz a quem ela pertence. Um componente usado por mais de um menu (Cadastro e Consulta) ou por mais de um formulário leva um nome neutro (`modulo-opcao`, `acoes`, `equipe-lista`), nunca o de um deles (`cadastro-*`, `evento-*`).
- O compartilhado entre páginas vai para o `layout-<n>.css`; o dos formulários, para `forms-<n>.css`; o das listas da Consulta, para `query-<n>.css`. Um módulo só cria um CSS próprio (`<modulo>/static/css/`) para o que nenhum outro usa. Um seletor não aparece em dois arquivos.
- Quando um componente passa a ser usado em outro módulo, mova a regra para o CSS comum e renomeie a classe; não reaproveite a classe de outro módulo.
- Agrupe as regras por componente, na ordem em que ele aparece na tela. Coloque as `@media` logo após as regras do componente.
- Abra cada funcionalidade com `/* ===== Nome ===== */`. Explique em uma linha as regras que só existem para vencer o tema.

## 4. JavaScript

- `layout/static/js/app-<n>.js` reúne os comportamentos globais acionados por `data-*`: seletor de evento (`data-url`), `data-fecha-fora` e `data-abre-dialogo`, além do menu do usuário, do menu lateral, do aviso e do carregamento.
- Todo envio de formulário já abre o diálogo de carregamento (`layout/loading_dialog.html`): GET mostra "Pesquisando" e POST, "Salvando". O formulário que faz outra coisa troca o título com `data-carregando` ("Excluindo", "Carregando"). Não crie outro diálogo.
- Lista montada por campos e um botão de adicionar leva, em cada item, o lápis (`teste-editar`) e o X (`teste-remover`). O lápis vem de `layout/static/js/editable-list-<n>.js` (`window.EditableList`), carregado antes do script do formulário.
- Cada formulário tem um arquivo `<modulo>/static/js/<funcionalidade>-<n>.js`, carregado no fim do próprio template.
- Não escreva `<script>` inline. Os dados chegam ao JS por `data-*` ou campos ocultos.
- Abra o arquivo com um bloco que descreva a responsabilidade e liste as seções na ordem do preenchimento, como em `event-form-<n>.js`. Envolva o código em uma IIFE com `"use strict"` ou em um `DOMContentLoaded`.
- Bibliotecas externas, como o Leaflet, são carregadas com `integrity` só no template que as usa.

## 5. Cache

Ao alterar um CSS ou JS, o navegador precisa recebê-lo com outro endereço. O gateway público (`fiscalizacao.anatel.gov.br/rffusion`) guarda os estáticos ignorando o `?v=`; por isso os arquivos que mudam levam a versão no nome (`layout-20.css`, `forms-20.css`, `tagging-form-14.js`). Ao alterar um deles, renomeie-o com o número seguinte e atualize o template que o carrega e as menções no README.

## 6. Identidade visual

A aplicação segue o tema institucional da Anatel, herdado do OutSystems/RF.Fusion, e é usada em campo, no celular.

- **Cores:** use apenas tokens. Para texto e superfícies, `--wf-text`, `--wf-text-soft`, `--wf-border`, `--wf-surface` e `--wf-surface-soft`. Para destaque, `--wf-accent`, o azul dos títulos, links e seleção. Para estados, `--color-success`, `--color-warning` e `--color-error`. Para o azul institucional, `--color-primary` (botões) e `--azul`, azul-marinho (rótulos).
- **Tipografia:** Rawline nos pesos 500 (texto e dados), 600 (rótulos e botões) e 700 (títulos). O 400 é fino demais para texto; fica nos exemplos dentro dos campos.
- **Texto:** só os tokens `--fonte-pequena` (12px: dicas, selos), `--fonte-menu` (13px: só os links do cabeçalho), `--fonte-base` (14px: texto, rótulos, campos, botões, tabelas), `--fonte-subtitulo` (16px: títulos de painel e cartão), `--fonte-titulo` (20px: página e diálogo) e `--fonte-capa`. Não use `rem` em `font-size`: o tema muda a base para 12px.
- **Campos:** `.form-control` em texto, número, data, lista e observação; `.select-shell` em volta do `select` (é ela que mantém a lista aberta na largura do campo). A caixa (44px, `--raio`, borda) vem do `layout-<n>.css`; o módulo só muda largura e posição.
- **Situações:** `--cor-sucesso`, `--cor-alerta`, `--cor-erro` e `--cor-destaque`, cada uma com o seu `--fundo-*`.
- **Ícones:** FontAwesome, pelos tokens `--icone-*` do `layout-<n>.css`, que é o único arquivo com códigos de ícone: um significado, um desenho. Não digite sinais (×, +, ✎, ⚠) no lugar de ícones. Um estado é sempre comunicado com cor, ícone e texto juntos.
- **Botões:** ação da página (Editar, Excluir, Salvar, Cancelar) é `.btn` com texto, filho direto de `.acoes`; o ícone vem de uma classe `icone-*` no próprio botão. Cancelar e Salvar ficam no fim do formulário. Em listas, tabelas e na pesquisa, `.botao-icone` (só o ícone, com `aria-label` e `data-dica`); para remover ou corrigir um item na linha dele, `.botao-linha`.
- **Espaçamento:** `--wf-content-gutter` e `--wf-content-block-space`.
- **Responsividade:** projete primeiro para o celular e reutilize os pontos de quebra do componente. Tabelas largas rolam na horizontal, e listas longas rolam dentro da própria caixa.
- **Formulários:** organize em `fieldset` com a legenda como título do painel. Campos preenchidos pelo sistema ficam somente leitura. Erros aparecem no topo com `role="alert"`, e o resultado da gravação aparece no `notice_dialog`.
- **Reutilização:** antes de criar um componente, procure um equivalente, como os cartões da consulta, os chips de etiquetas, `.botao-icone` ou `.acoes`.

## 7. Antes de concluir

- O template e o estático estão na pasta do módulo certo, ou em `layout/` se forem comuns.
- Não há CSS ou JS inline nem alterações nos temas.
- A versão do estático alterado foi incrementada.
- A tela foi conferida na largura de celular e na de desktop.
- `uv run pytest -q` passou.
