# Lotes de etiqueta e grupos de eventos

Modelo combinado em 2026-12-09 e aplicado ao `0001_novobd.sql`. Revisto em
2026-12-11: cada modelo impresso (RIO, BHZ... ALL, NÃO USE) é um lote, com sigla e
cor para o desenho da etiqueta. Os lotes de sede são cadastrados antes de os
eventos das sedes existirem e aguardam ser ligados ao evento da sede.

A etiqueta é um item físico, impresso em rolos com numeração sequencial. Dentro de
um evento, o número não se repete, porque o teste acha a etiqueta só por ele. Num
grupo de eventos (ex.: as sedes da Copa), duas sedes podem repetir números se os
prefixos forem diferentes; eventos separados sempre podem.

```mermaid
erDiagram
    TB_GRUPO_EVENTO |o--o{ TB_EVENTO : "agrupa sedes"
    TB_GRUPO_EVENTO |o--o{ TB_ETIQUETA_LOTE : "dono da numeração"
    TB_EVENTO |o--o{ TB_ETIQUETA_LOTE : "onde o lote vale"
    TB_PERMISSAO_ETIQUETA ||--o{ TB_ETIQUETA_LOTE : "define"
    TB_EVENTO ||--o{ TB_TESTE_ETIQUETAGEM : "acontece em"
    TB_TESTE_ETIQUETAGEM ||--o{ TB_ETIQUETA : "cola"
    TB_ETIQUETA_LOTE ||--o{ TB_ETIQUETA : "vem do lote"

    TB_GRUPO_EVENTO {
        int ID_GRUPO_EVENTO PK
        varchar NO_GRUPO_EVENTO "Copa do Mundo Feminina 2027"
    }

    TB_EVENTO {
        int ID_EVENTO PK
        int ID_GRUPO_EVENTO FK "nulo = evento isolado"
    }

    TB_ETIQUETA_LOTE {
        int ID_LOTE_ETIQUETA PK
        int ID_GRUPO_EVENTO FK "dono da numeração; nulo se evento isolado"
        int ID_EVENTO FK "onde o lote vale; nulo = vale no grupo inteiro"
        varchar CO_PERMISSAO FK "UM_LOCAL, TODOS, NAO_PERMITIDO"
        int NU_INICIAL "10501"
        int NU_FINAL "12000"
        varchar SG_LOTE "prefixo: SAL (opcional)"
        char CO_COR "cor de fundo: #0150AE (opcional)"
    }

    TB_PERMISSAO_ETIQUETA {
        varchar CO_PERMISSAO PK
        varchar DE_PERMISSAO
    }

    TB_TESTE_ETIQUETAGEM {
        int ID_TESTE_ETIQUETAGEM PK
        int ID_EVENTO FK
    }

    TB_ETIQUETA {
        int ID_TESTE_ETIQUETAGEM_ETIQUETA PK
        int ID_TESTE_ETIQUETAGEM FK
        int ID_LOTE_ETIQUETA FK "nova"
        varchar CO_ETIQUETA "como impressa: 00015"
    }
```

## Os tipos de lote

| Tipo | `ID_GRUPO_EVENTO` | `ID_EVENTO` | `CO_PERMISSAO` | Exemplo |
|---|---|---|---|---|
| Lote do grupo inteiro | grupo | nulo | `TODOS` ou `NAO_PERMITIDO` | ALL e NÃO USE da Copa |
| Lote de sede aguardando o evento | grupo | nulo | `UM_LOCAL` | RIO antes de o evento do Rio existir |
| Lote de sede | grupo | sede | `UM_LOCAL` | RIO ligado ao evento do Rio |
| Lote de evento isolado | nulo | evento | qualquer | Carnaval RJ |

O lote de sede nasce aguardando: as etiquetas dele não podem ser usadas até o
lote ser ligado ao evento da sede, na página do evento (Consulta). Depois disso, valem só
nesse evento: a etiqueta SAL só pode ser usada em Salvador.

## Desenho da etiqueta

A aplicação desenha a etiqueta em SVG, em
`src/web/events/templates/partials/label_svg.html`, de três formas:

- **Arte própria**, no lote que tem uma: a imagem de `TB_ETIQUETA_ARTE`, com o
  número escrito no lugar marcado.
- **Genérica**, no lote sem arte: cartão neutro com "PERMITIDO" (verde) ou "NÃO
  PERMITIDO" (vermelho) e o número, com o prefixo na frente (`RIO00001`).
- **Molde da Copa**, no lote com sigla e cor, que só a carga da Copa grava: o número
  no alto, o logo da Anatel e a sigla na vertical, sobre a cor do lote. O modelo
  `NAO_PERMITIDO` é mais largo (5,0 × 1,8 cm, em vez de 2,5 × 1,8 cm), com a sigla
  na horizontal.

O molde da Copa é provisório, até os lotes dela receberem a arte própria.

### Onde a aparência é escolhida

Os cadastros de evento e de grupo têm um bloco para as etiquetas permitidas e outro
para as de uso não permitido. Em cada um se escolhe um cartão: **Padrão** (a genérica),
um dos modelos (**Lateral**, **Tarja** ou **Larga**) ou **Minha arte** (arquivo). A
mesma tela abre no botão **Arte** de cada lote, na página do evento, e lá a mudança
vale para os lotes do mesmo modelo: mesmo dono, permissão e prefixo. Um lote novo do
mesmo modelo herda a arte, e a arte que nenhum lote usa é apagada.

### Arquivo enviado

A aplicação recebe um SVG, PNG ou JPG de até 1 MB (o limite de envio do NGINX, que
vale para a soma dos dois blocos), e:

1. converte o arquivo em PNG, sem as margens transparentes, com no máximo
   1060 × 560 pixels e a proporção original;
2. recusa o SVG que tenha textos (devem virar curvas) ou imagens de fora do arquivo.

No arquivo, a pessoa clica onde o número deve ficar e escolhe o tamanho e a cor dele,
gravados em porcentagem da arte.

### Modelos da aplicação

Nos modelos só se escolhem a cor e o texto; sem texto, vale o prefixo de cada faixa. A
escolha é gravada em JSON em `TX_DESENHO` (`{"model": "side", "color": "#0150AE",
"text": ""}`) e validada em `src/modules/arts/label_design.py`, que também define o
tamanho e o lugar do número. Cada arte tem a imagem ou o modelo, nunca os dois (CHECK).

## Faixas e prefixo

As faixas são adicionadas uma a uma: prefixo (opcional, gravado em `SG_LOTE`), primeira
e última etiqueta. Cada faixa vira um lote; uma numeração não sequencial são várias
faixas. Nos cadastros, as faixas são opcionais e podem ser informadas depois, na página
do evento.

## Regras

| Regra | Onde |
|---|---|
| O lote tem grupo, evento ou os dois | CHECK |
| Num grupo, só o lote `UM_LOCAL` se liga a um evento | CHECK |
| A cor é `#` seguido de seis dígitos hexadecimais maiúsculos | CHECK |
| `NU_INICIAL` ≤ `NU_FINAL` | CHECK |
| Se o lote tem grupo e evento, o evento é desse grupo | FK composta `(ID_EVENTO, ID_GRUPO_EVENTO)` → `TB_EVENTO` |
| Lotes que valem no mesmo evento não se sobrepõem, qualquer que seja o prefixo | aplicação, ao cadastrar o lote ou ligá-lo à sede |
| Lotes de sedes diferentes do grupo só repetem números com prefixos diferentes | aplicação, ao cadastrar o lote |
| A etiqueta não se repete | `UNIQUE (ID_LOTE_ETIQUETA, CO_ETIQUETA)`; como os lotes de um evento não se sobrepõem, vale para o evento inteiro |
| A etiqueta é gravada como impressa e cai dentro do intervalo do lote | aplicação |
| A etiqueta vale no evento E se o lote é de E, ou é do grupo inteiro de E; lote de sede aguardando não vale | aplicação, ao gravar o teste |
| A permissão do teste é a do lote das etiquetas | aplicação |
| Grupos e lotes são cadastrados só por admin/dev | aplicação |
| Evento com lote ou etiquetas não muda de grupo | aplicação, ao editar o evento |
| Lote com etiquetas usadas não é desligado nem excluído | aplicação e FK |

## Copa do Mundo Feminina 2027

| Numeração | Sigla | Cor | Permissão | Evento |
|---|---|---|---|---|
| 00001–02000 | RIO | `#FB7405` | UM_LOCAL | sede do Rio (a ligar) |
| 02001–04000 | BHZ | `#009AB4` | UM_LOCAL | sede de Belo Horizonte (a ligar) |
| 04001–05500 | BRS | `#CF307B` | UM_LOCAL | sede de Brasília (a ligar) |
| 05501–07500 | FTL | `#6A2694` | UM_LOCAL | sede de Fortaleza (a ligar) |
| 07501–09000 | PTA | `#76880A` | UM_LOCAL | sede de Porto Alegre (a ligar) |
| 09001–10500 | RCF | `#047B21` | UM_LOCAL | sede do Recife (a ligar) |
| 10501–12000 | SAL | `#0150AE` | UM_LOCAL | sede de Salvador (a ligar) |
| 12001–14000 | SAO | `#87411E` | UM_LOCAL | sede de São Paulo (a ligar) |
| 14001–16000 | IBC | `#D39E04` | UM_LOCAL | centro de mídia (a ligar) |
| 16001–17000 | DRAW | `#5C5C5D` | UM_LOCAL | sorteio (a ligar) |
| 17001–21000 | ALL | `#B57D02` | TODOS | — |
| 21001–25000 | DO NOT USE / NÃO USE | `#D50100` | NAO_PERMITIDO | — |

Todos os lotes são do grupo Copa do Mundo Feminina 2027. Carga:
[carga_lotes_copa_2027.sql](carga_lotes_copa_2027.sql). Ela não depende dos
eventos das sedes: os lotes de sede entram aguardando e são ligados depois.

A etiqueta `10600` (SAL) só pode ser usada depois que o lote SAL for ligado ao
evento de Salvador, e então só nele. A etiqueta `17500` cai em ALL: vale em
qualquer evento da Copa. O Carnaval RJ, com lotes próprios, pode ter outra
etiqueta `00001`.

## Sobras de etiquetas

Etiquetas não usadas num evento são guardadas e podem ser usadas em outro. O
lote representa a numeração **destinada a um evento (ou grupo)**, não a
impressão: reaproveitar uma sobra é cadastrar um lote novo no evento que vai
usá-la.

Exemplo: no São João RN entram as sobras 03000–03999 do Carnaval BA e
00001–02999 guardadas de outro evento. São dois lotes do São João; como não se
sobrepõem, cada número continua único no evento. Duas sobras com números
repetidos não podem ir para o mesmo evento: a regra de não sobreposição recusa.

O lote do Carnaval BA não muda: as etiquetas que ele usou continuam ligadas a
ele, e as que sobraram nunca foram gravadas lá.

## O que muda no que já existe

- `TB_EVENTO` ganha `ID_GRUPO_EVENTO` (opcional) e um `UNIQUE (ID_EVENTO, ID_GRUPO_EVENTO)`
  para receber a FK composta.
- `TB_ETIQUETA` ganha `ID_LOTE_ETIQUETA`; `CO_ETIQUETA` continua.
  Etiquetas já gravadas precisam ser associadas a um lote na migração.
- A permissão do teste passa a vir do lote; a tela deixa de pedi-la.

## Em aberto

- Registrar a origem de um lote de sobra (de qual evento veio): não previsto.

- Etiquetas antigas sem lote correspondente: como migrar.
- Etiqueta danificada ou inutilizada: registrar ou não.
- Cores das etiquetas da Copa: medidas na imagem da arte; trocar pelas oficiais, se houver.
