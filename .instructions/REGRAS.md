# CADASTRO

## EVENTO
Utilizamos o eFiscaliza para validar uma `acaoInspecao` através do módulo `src/utils/efiscaliza_api.py`. Após validado obtemos os campos de interesse para alimentar os dados de um evento da `TB_EVENTO`. A `src/utils/efiscaliza_api.py` valida a existência da `acaoInspecao` e pré-preenche o formulário de cadastro de eventos disponível em HTML `src/web/templates/cadastro`. 

Não é possível cadastrar um evento na `TB_EVENTO` sem uma `acaoInspecao` endereçada. Existe uma relação única entre `ID_EVENTO` e `CO_ACAO_INSPECAO` (`acaoInspecao`), somente um evento por `acaoInspecao`.

O local do evento deve ser validado no mapa do formulário de cadastro: pode ser pela inserção aproximada das coordenadas de Latitude e Longitude; O local é validado através do `src/utils/municipalities_api.py` que utiliza a API `pamgia` disponibilizada pelo IBAMA.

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
- O coordenador do evento (`IC_COORDENACAO = 1`) e os administradores e desenvolvedores podem editar e excluir o evento. Os perfis mestres só valem com o modo correspondente ativado no menu do usuário.
- Fiscais não relacionados ao evento apenas o visualizam.

A exclusão apaga o evento e sua equipe, e é bloqueada se houver registros vinculados ao evento.

## EVENTO DE TRABALHO
O seletor do cabeçalho define o evento de trabalho, no qual são cadastrados incidentes, emissões suspeitas e testes de etiquetagem. Ele lista apenas os eventos em que o usuário pode cadastrar esses registros, e essas páginas exigem um evento selecionado. A criação de um novo evento fica no menu de cadastro.

