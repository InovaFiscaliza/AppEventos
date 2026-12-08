# FISCAIS
Os fiscais são os usuários do sistema. No caso mais geral um fiscal acessa à pagina através de uma URL que passa pelo F5 e pela sequência de NGINXs. O F5 coloca na passagem para o NGINX os campos abaixo no Header da página HTML:

``
"x-user-name"
"x-user-email"
"x-user-job-title"
"x-user-department"
"x-user-location"
``

E futuramente planejamos inserir também o campo "x-user-avatar-url". 
O módulo `src/modules/fiscais/user_profile.py` captura as informações inseridas pelo F5. Quando um fiscal utilza a página em seu navegador. De forma automática, o `src/modules/fiscais/fiscal_handler.py` analisa as chamadas e insere na tabela `TB_FISCAL` os novos usuários cadastrados e atualizações de lotação, cargo, etc.

Uma outra opção é a obtenção de um usuário mínimo através da plataforma `eFiscaliza`. Ao checar uma `acaoInspecao` através do `src/utils/efiscaliza_api.py` o método `_read_participants` obtém da API_REST o `eFiscaliza`os nomes dos participantes. Isto por sua vez deverá gerar um cadastro mínimo na `TB_FISCAL` de um novo `ID_FISCAL` com apenas seu nome na coluna `NO_FISCAL`.

Um fiscal pode ter permissão elevada no sistema através da `TB_FISCAL_ROLE`. Existem apenas dois perfis disponíveis: `ADMIN`, `DEV`, além do acesso convencional de fiscal.

# CADASTRO

## EVENTO
Utilizamos o eFiscaliza para validar uma `acaoInspecao` através do módulo `src/utils/efiscaliza_api.py`. Após validado obtemos os campos de interesse para alimentar os dados de um evento da `TB_EVENTO`. A `src/utils/efiscaliza_api.py` valida a existência da `acaoInspecao` e pré-preenche o formulário de cadastro de eventos disponível em `src/web/forms/templates/event_form.html`. 

Um evento é cadastrado por default com `IC_ATIVO = 1`, ou seja, como ativo. Para cada evento na 
na `TB_EVENTO` teremos uma `acaoInspecao` endereçada. Existe uma relação única entre `ID_EVENTO` e `CO_ACAO_INSPECAO` (`acaoInspecao`) quando `IC_ATIVO = 1`, somente um evento por `acaoInspecao`. Um evento pode ser recadastado com uma `CO_ACAO_INSPECAO` já utilizada desde que o evento a ele atrelado esteja com `IC_ATIVO=0`, ou seja, o evento está em cooldown. 

Ao checar o evento pela `src/utils/efiscaliza_api.py` já pré preenchemos os campos de `TB_EVENTO`: 

`
NO_EVENTO
CO_ACAO_INSPECAO
TX_ACAO_INSPECAO
ID_FISCAL_RESPONSAVEL
IC_COORDENACAO_RESPONSAVEL
DT_INICIO
DT_FIM
`

A `DH_CRIACAO` é o momento de criação do evento. Além disso obtendo a equipe de trabalho atualizamos também o vínculo entre fiscal e evento através da `TB_EVENTO_FISCAL`.

O local do evento deve ser validado no mapa do formulário de cadastro: pode ser pela inserção aproximada das coordenadas de Latitude e Longitude; O local é validado através do `src/utils/municipalities_api.py` que utiliza a API `pamgia` disponibilizada pelo IBAMA.

No cadastro e na edição, são obrigatórios o nome, a ação de inspeção, as datas de início e de fim, a latitude e a longitude com um município identificado e o fiscal responsável. O formulário confere esses campos antes de salvar, e o backend os confere de novo. Observações e os demais fiscais da equipe são opcionais.

## TESTE E ETIQUETAGEM
Cada teste pertence ao evento de trabalho selecionado e grava na `TB_TESTE_ETIQUETAGEM`. A data e hora do registro é a `DH_CRIACAO`: o formulário mostra o momento em que foi aberto, no horário de Brasília, e grava esse momento (se a página tiver sido aberta há mais de 12 horas ou o valor não for plausível, vale o horário da gravação). Latitude, longitude e município vêm do evento; o teste guarda apenas a descrição do local dentro do evento em `DE_LOCAL` (por exemplo, "Cabine de apoio 01").

Os fiscais participantes de cada teste ficam na `TB_TESTE_ETIQUETAGEM_FISCAL`, precisam integrar a equipe do evento e o teste exige ao menos um. Quem cadastra já vem incluído.

Tipos de equipamento e classificações funcionam como tabelas de dimensão que crescem com o uso: o formulário sugere os valores já cadastrados e aceita um novo, gravado ao salvar o teste. Uma descrição igual a uma existente, sem diferenciar maiúsculas, reaproveita o mesmo código; o código novo é gerado do texto ("Rádio portátil" → `RADIO_PORTATIL`). Licenças, permissões e perfis de entidade são escolhidos entre os valores cadastrados.

Entidades são reaproveitadas: o formulário busca as já cadastradas por nome, CNPJ ou CPF, e a escolhida é usada sem redigitar os dados. Uma entidade nova não pode repetir o CPF/CNPJ de outra; nesse caso o usuário deve escolhê-la na busca. CPF (Pessoa Física) e CNPJ (Pessoa Jurídica) têm os dígitos verificadores conferidos e são gravados só com os números; o documento de estrangeiro é livre. Ao salvar, o próximo teste já abre com a mesma entidade; "Cadastrar outra entidade" a troca.

Cada equipamento recebe uma etiqueta: o número de etiquetas afixadas deve ser igual à quantidade de equipamentos.

Podem criar valores novos os fiscais da equipe do evento, o coordenador e os perfis Administrador e Desenvolvedor; fiscais fora da equipe e usuários não identificados não podem.

# CONSULTA

## EVENTO
As consultas são públicas, ou seja, todos os usuários podem abrir os registros de um evento qualquer. As demais ações dependem do vínculo com o evento (descrito na `TB_EVENTO_FISCAL`) e dos perfis mestres (descritos na `TB_FISCAL_ROLE`):

- Fiscais da equipe do evento podem cadastrar incidentes, emissões suspeitas e testes de etiquetagem nele.
- O coordenador do evento (`IC_COORDENACAO = 1`) e os administradores e desenvolvedores podem editar o evento. Os perfis mestres só valem com o modo correspondente ativado no menu do usuário.
- Fiscais não relacionados ao evento apenas o visualizam.
- A exclusão de um evento só poderá ser feita por acesso elevado: `ADMIN` ou `DEV`. Ao excluir um evento atualizamos o campo `IC_ATIVO = 0`; Também desabilitamos os cadastros de incidentes, tickets ou testes e etiquetagens.

## EVENTO DE TRABALHO
O seletor do cabeçalho define o evento de trabalho, no qual são cadastrados incidentes, emissões suspeitas e testes de etiquetagem. Ele lista apenas os eventos em que o usuário pode cadastrar esses registros, e essas páginas exigem um evento selecionado. A criação de um novo evento fica no menu de cadastro.


# PLANEJADO
Regras herdadas do AppGrandesEventos que ainda não têm implementação neste repositório. Confirme com o desenvolvedor antes de implementá-las.

## AUDITORIA
Toda inclusão, edição ou exclusão relevante registra origem, registro afetado, usuário, campo alterado, valor anterior e valor novo. Inclusões e exclusões de imagens, registros e vínculos geram auditoria específica. Antes de gravar uma edição, os valores `NULL`, vazio, `NaN`, `none` e `null` são normalizados, e não se registra alteração quando o valor anterior e o novo forem equivalentes.

## VALIDAÇÃO DE FREQUÊNCIAS
No teste e etiquetagem e no cadastro de emissões, toda frequência incluída ou alterada é consultada no banco, tanto no registro novo quanto na edição (desconsiderando o próprio registro). No teste e etiquetagem, a frequência central e a banda ocupada também são comparadas com as emissões do mesmo evento e localidade, considerando a sobreposição entre frequência central e largura de banda.

O conflito apenas alerta o fiscal, já durante a inclusão ou alteração, com a entidade, o tipo, a etiqueta e o local disponíveis; nunca impede a gravação. O backend repete a consulta ao salvar, inclusive em fluxos offline ou por API.

## TICKETS
Emissões e incidentes podem ser vinculados a tickets pela coordenação e compartilham os status `Pendente`, `Concluída Pelo Fiscal` e `Concluída Pelo Coordenador`. Para devolver um ticket concluído pelo fiscal, o coordenador informa o motivo, que é exibido ao fiscal e registrado na auditoria com o estado anterior. Tickets devolvidos são destacados na lista do fiscal.
