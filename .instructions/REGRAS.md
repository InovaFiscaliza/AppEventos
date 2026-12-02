# CADASTRO

## EVENTO
Utilizamos o eFiscaliza para validar uma `acaoInspecao` através do módulo `src/utils/efiscaliza_api.py`. Após validado obtemos os campos de interesse para alimentar os dados de um evento da `TB_EVENTO`. A `src/utils/efiscaliza_api.py` valida a existência da `acaoInspecao` e pré-preenche o formulário de cadastro de eventos disponível em HTML `src/web/templates/cadastro`. 

Não é possível cadastrar um evento na `TB_EVENTO` sem uma `acaoInspecao` endereçada. Existe uma relação única entre `ID_EVENTO` e `CO_ACAO_INSPECAO` (`acaoInspecao`), somente um evento por `acaoInspecao`.

O local do evento deve ser validado no mapa do formulário de cadastro: pode ser pela inserção aproximada das coordenadas de Latitude e Longitude; O local é validado através do `src/utils/municipalities_api.py` que utiliza a API `pamgia` disponibilizada pelo IBAMA.

# CONSULTA

## EVENTO
As consultas são públicas, ou seja, todos os usuários podem abrir os registros de um evento qualquer. Porém, apenas fiscais e coordenadores participantes dos eventos (descritos na `TB_EVENTO_FISCAL`), além dos perfis mestres de administradores e desenvolvedores (descritos na `TB_FISCAL_ROLE`) podem editar um evento.

