# Lotes de etiqueta e grupos de eventos

Modelo combinado em 2026-12-09 e aplicado ao `0001_novobd.sql`. Revisto no mesmo dia:
como as etiquetas são definidas antes de os eventos das sedes existirem, a Copa
usa só lotes do grupo inteiro (sem evento), um por permissão.

A etiqueta é um item físico, impresso em rolos com numeração sequencial. A
numeração é única dentro de um evento isolado ou de um grupo de eventos
(conglomerado, ex.: as sedes da Copa); eventos separados podem repetir números.

```mermaid
erDiagram
    TB_GRUPO_EVENTO |o--o{ TB_EVENTO : "agrupa sedes"
    TB_GRUPO_EVENTO |o--o{ TB_LOTE_ETIQUETA : "dono da numeração"
    TB_EVENTO |o--o{ TB_LOTE_ETIQUETA : "onde o lote vale"
    TB_PERMISSAO_ETIQUETA ||--o{ TB_LOTE_ETIQUETA : "define"
    TB_EVENTO ||--o{ TB_TESTE_ETIQUETAGEM : "acontece em"
    TB_TESTE_ETIQUETAGEM ||--o{ TB_TESTE_ETIQUETAGEM_ETIQUETA : "cola"
    TB_LOTE_ETIQUETA ||--o{ TB_TESTE_ETIQUETAGEM_ETIQUETA : "vem do lote"

    TB_GRUPO_EVENTO {
        int ID_GRUPO_EVENTO PK
        varchar NO_GRUPO_EVENTO "Copa do Mundo Feminina 2027"
    }

    TB_EVENTO {
        int ID_EVENTO PK
        int ID_GRUPO_EVENTO FK "nulo = evento isolado"
    }

    TB_LOTE_ETIQUETA {
        int ID_LOTE_ETIQUETA PK
        int ID_GRUPO_EVENTO FK "dono da numeração; nulo se evento isolado"
        int ID_EVENTO FK "onde o lote vale; nulo = vale no grupo inteiro"
        varchar CO_PERMISSAO FK "UM_LOCAL, TODOS, NAO_PERMITIDO"
        int NU_INICIAL "10501"
        int NU_FINAL "12000"
    }

    TB_PERMISSAO_ETIQUETA {
        varchar CO_PERMISSAO PK
        varchar DE_PERMISSAO
    }

    TB_TESTE_ETIQUETAGEM {
        int ID_TESTE_ETIQUETAGEM PK
        int ID_EVENTO FK
    }

    TB_TESTE_ETIQUETAGEM_ETIQUETA {
        int ID_TESTE_ETIQUETAGEM_ETIQUETA PK
        int ID_TESTE_ETIQUETAGEM FK
        int ID_LOTE_ETIQUETA FK "nova"
        varchar CO_ETIQUETA "como impressa: 00015"
    }
```

## Os tipos de lote

| Tipo | `ID_GRUPO_EVENTO` | `ID_EVENTO` | Exemplo |
|---|---|---|---|
| Lote do grupo inteiro | grupo | nulo | os três lotes da Copa |
| Lote de sede | grupo | sede | possível, mas não usado na Copa |
| Lote de evento isolado | nulo | evento | Carnaval RJ |

Um lote do grupo vale em qualquer evento do grupo, qualquer que seja a
permissão. Na permissão `UM_LOCAL`, a etiqueta fica no evento em que for usada
primeiro: como não se repete no grupo, não pode ir para outra sede.

## Regras

| Regra | Onde |
|---|---|
| O lote tem grupo, evento ou os dois | CHECK |
| `NU_INICIAL` ≤ `NU_FINAL` | CHECK |
| Se o lote tem grupo e evento, o evento é desse grupo | FK composta `(ID_EVENTO, ID_GRUPO_EVENTO)` → `TB_EVENTO` |
| Lotes do mesmo grupo (ou do mesmo evento isolado) não se sobrepõem | aplicação, ao cadastrar o lote (só admin/dev) |
| A etiqueta não se repete | `UNIQUE (ID_LOTE_ETIQUETA, CO_ETIQUETA)`; como os lotes não se sobrepõem, vale para o grupo inteiro |
| A etiqueta é gravada como impressa e cai dentro do intervalo do lote | aplicação |
| A etiqueta vale no evento E se o lote é de E, ou é do grupo inteiro de E | aplicação, ao gravar o teste |
| A permissão do teste é a do lote das etiquetas | aplicação |
| Grupos e lotes são cadastrados só por admin/dev | aplicação |
| Evento não muda de grupo | aplicação (não previsto na tela) |

## Copa do Mundo Feminina 2027

| Numeração | Siglas impressas | Permissão | Grupo | Evento |
|---|---|---|---|---|
| 00001–17000 | RIO, BHZ, BRS, FTL, PTA, RCF, SAL, SAO, IBC, DRAW | UM_LOCAL | Copa 2027 | — |
| 17001–21000 | ALL | TODOS | Copa 2027 | — |
| 21001–25000 | NÃO USE | NAO_PERMITIDO | Copa 2027 | — |

Carga: [carga_lotes_copa_2027.sql](carga_lotes_copa_2027.sql). Não depende dos
eventos das sedes.

A etiqueta `10600` (impressa SAL) cai no lote UM_LOCAL: vale na primeira sede
em que for usada. O sistema não confere se ela foi usada em Salvador. A etiqueta
`17500` cai em ALL: vale em qualquer evento da Copa. O Carnaval RJ, com lotes
próprios, pode ter outra etiqueta `00001`.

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
- `TB_TESTE_ETIQUETAGEM_ETIQUETA` ganha `ID_LOTE_ETIQUETA`; `CO_ETIQUETA` continua.
  Etiquetas já gravadas precisam ser associadas a um lote na migração.
- A permissão do teste passa a vir do lote; a tela deixa de pedi-la.

## Em aberto

- Registrar a origem de um lote de sobra (de qual evento veio): não previsto.

- Etiquetas antigas sem lote correspondente: como migrar.
- Etiqueta danificada ou inutilizada: registrar ou não.
- Conferir que a etiqueta UM_LOCAL foi usada na sede da sigla impressa (ex.: SAL
  só em Salvador): hoje não é conferido.
