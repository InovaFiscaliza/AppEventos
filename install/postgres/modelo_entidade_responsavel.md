# Entidade, responsável e teste de etiquetagem

Modelo combinado em 2026-12-09. Ainda **não aplicado** ao `0001_novobd.sql`.

```mermaid
erDiagram
    TB_PERFIL_ENTIDADE ||--o{ TB_ENTIDADE : "classifica"
    TB_ENTIDADE ||--o{ TB_RESPONSAVEL_VINCULO : "é representada"
    TB_EVENTO ||--o{ TB_RESPONSAVEL_VINCULO : "no evento"
    TB_RESPONSAVEL ||--o{ TB_RESPONSAVEL_VINCULO : "representa"
    TB_EVENTO ||--o{ TB_TESTE_ETIQUETAGEM : "acontece em"
    TB_ENTIDADE ||--o{ TB_TESTE_ETIQUETAGEM : "dona dos equipamentos"

    TB_PERFIL_ENTIDADE {
        varchar CO_PERFIL PK "PF, PJ, ESTRANGEIRO"
        varchar DE_PERFIL
    }

    TB_ENTIDADE {
        int ID_ENTIDADE PK
        varchar CO_PERFIL FK
        varchar NO_ENTIDADE "nome fantasia, pode repetir"
        varchar CO_DOCUMENTO "CPF, CNPJ ou identificação estrangeira"
        text TX_INFORMACAO_ADICIONAL
        timestamptz DH_CRIACAO
    }

    TB_RESPONSAVEL {
        int ID_RESPONSAVEL PK
        varchar NO_RESPONSAVEL
        varchar CO_DOCUMENTO "CPF ou passaporte/outra identificação"
        smallint IC_ESTRANGEIRO "0 = CPF, 1 = documento estrangeiro"
        varchar CO_TELEFONE
        varchar ED_EMAIL
        timestamptz DH_CRIACAO
    }

    TB_RESPONSAVEL_VINCULO {
        int ID_RESPONSAVEL_VINCULO PK
        int ID_RESPONSAVEL FK "NOT NULL"
        int ID_ENTIDADE FK "NOT NULL"
        int ID_EVENTO FK "NOT NULL"
    }

    TB_EVENTO {
        int ID_EVENTO PK
        varchar NO_EVENTO "ex.: Copa do Mundo - Rio de Janeiro"
        numeric VR_LATITUDE "uma coordenada por evento"
        numeric VR_LONGITUDE
    }

    TB_TESTE_ETIQUETAGEM {
        int ID_TESTE_ETIQUETAGEM PK
        int ID_EVENTO FK
        int ID_ENTIDADE FK
        varchar CO_TIPO_EQUIPAMENTO FK
        int QT_EQUIPAMENTO
        varchar DE_LOCAL
    }
```

## Regras

| Regra | Onde |
|---|---|
| Entidade sem dados de pessoa: saem `NO_RESPONSAVEL_CONTATO`, `CO_TELEFONE` e `ED_EMAIL` | `TB_ENTIDADE` |
| `CO_CPF_CNPJ` passa a se chamar `CO_DOCUMENTO` (rename, sem perda de dados) | `TB_ENTIDADE` |
| CPF e CNPJ têm dígitos verificadores conferidos e não se repetem | aplicação + índice único parcial no banco |
| Documento estrangeiro é texto livre; repetição evitada pela busca da tela | aplicação |
| Nome fantasia pode repetir; a entidade se distingue pelo documento | busca mostra perfil e documento |
| Toda entidade, inclusive PF e estrangeiro pessoa, tem responsável pelo vínculo | `TB_RESPONSAVEL_VINCULO` |
| Mesmo responsável não se repete para a mesma entidade no mesmo evento | `UNIQUE (ID_RESPONSAVEL, ID_ENTIDADE, ID_EVENTO)` |
| Uma pessoa pode representar entidades diferentes, em eventos iguais ou diferentes | permitido pelo `UNIQUE` acima |
| Todo teste tem uma entidade e um evento | `NOT NULL` em `TB_TESTE_ETIQUETAGEM` |
| A entidade do teste precisa de ao menos um responsável naquele evento | aplicação, ao gravar o teste |

## Tela

- Caixa "o responsável é a própria pessoa" para PF e estrangeiro: copia nome e
  documento da entidade para o responsável.
- Busca de entidade mostra perfil e documento, não só o nome.
- "Trazer responsáveis de outro evento": lista os responsáveis que a entidade já
  teve e permite vinculá-los ao evento atual.

## Exemplos

Cada evento tem uma coordenada. Uma competição com várias sedes vira um evento
por sede (ex.: "Copa do Mundo - Rio de Janeiro", "Copa do Mundo - Salvador"),
com vários jogos e dias no mesmo evento.

| Vínculo | Responsável | Entidade | Evento |
|---|---|---|---|
| 1 | João da Silva (CPF) | Globo (PJ, CNPJ A) | São João RN |
| 2 | Carlos (CPF) | Globo (PJ, CNPJ A) | São João RN |
| 3 | João da Silva (CPF) | Vivo (PJ) | Carnaval BA |
| 4 | … | Globo (PJ, CNPJ B, emissora local) | Carnaval BA |
| 5 | técnico inglês (passaporte) | emissora inglesa (ESTRANGEIRO) | Copa do Mundo - Rio de Janeiro |
| 6 | técnico inglês (passaporte) | emissora inglesa (ESTRANGEIRO) | Copa do Mundo - Salvador |
| 7 | jornalista independente (CPF) | o próprio jornalista (PF, mesmo CPF) | Copa do Mundo - Salvador |

Os testes de microfones (etiquetas 1–30) e de câmeras wifi do São João apontam
para Globo (CNPJ A) + São João RN; os responsáveis de ambos são João e Carlos.

## Em aberto

- Período de atuação do responsável no evento (datas no vínculo): não
  necessário por ora; se for, entra como colunas no vínculo.
