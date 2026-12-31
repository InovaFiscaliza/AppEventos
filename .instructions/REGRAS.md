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

Um fiscal pode ter permissão elevada no sistema através da `TB_FISCAL_ROLE`. Existem apenas dois perfis disponíveis: `ADMIN`, `DEV`, além do acesso convencional de fiscal. Administradores e Desenvolvedores alteram esses perfis no menu Fiscais, inclusive os próprios. O sistema sempre mantém ao menos um administrador.

# CADASTRO

## GRUPO DE EVENTOS
Um grupo de eventos acontece quando temos vários eventos relacionados. Por exemplo: Copa do Mundo 2027. Esta se desdobrará em 8 eventos locais nas cidades sedes dos jogos, cada uma delas com uma entrada na `TB_EVENTO` e um `CO_ACAO_INSPECAO` validado pela `src/utils/efiscaliza_api.py`.

Falta prever um formulário de cadastro de Grupo de Eventos - disponível apenas aos Administradores e Desenvolvedores.

## EVENTO
Só Administradores e Desenvolvedores cadastram eventos e grupos de eventos, com o modo correspondente ativado no menu do usuário.

O teste de etiquetagem segue o grupo: se o grupo não tem teste, os eventos dele também não têm. O grupo não pode passar a "sem teste" enquanto houver evento ativo dele com teste.

Utilizamos o eFiscaliza para validar uma `acaoInspecao` através do módulo `src/utils/efiscaliza_api.py`. Após validado obtemos os campos de interesse para alimentar os dados de um evento da `TB_EVENTO`. A `src/utils/efiscaliza_api.py` valida a existência da `acaoInspecao` e pré-preenche o formulário de cadastro de eventos disponível em `src/web/events/templates/partials/event_form.html`. 

Um evento é cadastrado por default com `IC_ATIVO = 1`, ou seja, como ativo. Cada evento na `TB_EVENTO` terá uma `acaoInspecao` endereçada, informada no cadastro ou depois. Existe uma relação única entre `ID_EVENTO` e `CO_ACAO_INSPECAO` (`acaoInspecao`) quando `IC_ATIVO = 1`, somente um evento por `acaoInspecao`. Um evento pode ser recadastado com uma `CO_ACAO_INSPECAO` já utilizada desde que o evento a ele atrelado esteja com `IC_ATIVO=0`, ou seja, o evento está em cooldown. 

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

O evento pode ser cadastrado sem ação de inspeção, para preparar o ambiente antes de ela existir no eFiscaliza. Vários eventos podem estar sem ação ao mesmo tempo, e eles funcionam como os demais: aceitam equipe, etiquetas e registros. Quem pode editar o evento informa a ação depois, na edição, com a mesma verificação no eFiscaliza; o que já foi preenchido fica como está, e a ação só completa os campos vazios e acrescenta os fiscais dela à equipe. Depois de informada, a ação pode ser trocada, mas não retirada. Sem ação, a equipe só aceita fiscais já cadastrados, porque os novos vêm do eFiscaliza.

No cadastro e na edição, são obrigatórios o nome, as datas de início e de fim, a latitude e a longitude com um município identificado e o fiscal responsável. O formulário confere esses campos antes de salvar, e o backend os confere de novo. Observações e os demais fiscais da equipe são opcionais.

## TESTE E ETIQUETAGEM
Cada teste pertence ao evento de trabalho selecionado e grava na `TB_TESTE_ETIQUETAGEM`. A data e hora do registro é a `DH_CRIACAO`: o formulário mostra o momento em que foi aberto, no horário de Brasília, e grava esse momento (se a página tiver sido aberta há mais de 12 horas ou o valor não for plausível, vale o horário da gravação). Latitude, longitude e município vêm do evento; o teste guarda apenas a descrição do local dentro do evento em `DE_LOCAL` (por exemplo, "Cabine de apoio 01").

Os fiscais participantes de cada teste ficam na `TB_TESTE_ETIQUETAGEM_FISCAL`, precisam integrar a equipe do evento e o teste exige ao menos um. Quem cadastra já vem incluído.

Tipos de equipamento funciona como uma tabela de dimensão: o formulário sugere os valores já cadastrados com a opção "Outros", se o usuário selecionar esta última opção abre-se no tagging_form.html um campo para inserir o tipo do equipamento que é anexo ao jsonb `TX_OBSERVACAO`.

Entidades são reaproveitadas: a busca por nome, CNPJ ou CPF procura em todas e mostra primeiro as já registradas no evento (inclusive as das UTEs dele e do grupo); antes de digitar, o formulário lista as 5 mais recentes do evento. A escolhida é usada sem redigitar os dados, com os responsáveis que já tem no evento. Quem a representou em outros eventos aparece só como sugestão: nada é vinculado sozinho, pois o responsável pode mudar de um evento para outro. Os campos só aparecem para cadastrar uma nova. Na emissão suspeita, em que a entidade é opcional, o painel começa recolhido. Uma entidade nova não pode repetir o CPF/CNPJ de outra; nesse caso o usuário deve escolhê-la na busca. CPF (Pessoa Física) e CNPJ (Pessoa Jurídica) têm os dígitos verificadores conferidos e são gravados só com os números; o documento de estrangeiro é livre. **Temporário (desde 18/12/2026):** a conferência de formato e dígitos está desligada para os testes com dados fictícios (`VALIDATE_DOCUMENT_DIGITS` em `src/modules/common/entity_registration.py`); religue antes de usar dados reais. Ao salvar, o próximo teste já abre com a mesma entidade; "Trocar entidade" a muda.

Uma entidade possui um ou mais responsáveis através da tabela `TB_RESPONSAVEL_VINCULO`, neste caso, existe uma relação trilateral entre: `(ID_RESPONSAVEL, ID_ENTIDADE, ID_EVENTO )`. Ou seja, a entidade é reaproveitável em vários eventos onde pode ter responsáveis diferentes. Até os próprios responsáveis podem representar diferentes entidades. No caso de uma entidade da `TB_ENTIDADE` cujo `CO_PERFIL` é Pessoa Física (PF) o próprio representante será o `NO_ENTIDADE`, desta forma, o formulário fica mais simples no `tagging_form.html`.

Cada equipamento recebe uma etiqueta: o número de etiquetas afixadas deve ser igual à quantidade de equipamentos.

Diante de uma etiqueta em campo, "Etiqueta", no menu Consulta, diz de qual equipamento ela é. A busca é pelo número, com ou sem o prefixo, só nas etiquetas do evento escolhido e nas que valem em todo o grupo, e está aberta a qualquer usuário. O número é comparado pelo valor ("015" e "15" são a mesma etiqueta). A resposta traz o equipamento, a entidade, o local, a homologação, as fotos, a data, os fiscais e o link para o teste, e distingue: etiqueta registrada neste evento, registrada em outro evento do grupo (as que valem em todo ele), válida mas sem teste, de uso não permitido e fora das faixas do evento. A etiqueta de outra sede conta como não encontrada. A página lista as faixas que valem no evento. Sem número, a busca lista todas as etiquetas usadas que valem no evento, ou só as do prefixo escolhido, em ordem de número, com o equipamento, a entidade e o local; entram as que outro evento do grupo usou, com o nome dele. O teste de outro evento é aberto trocando o evento escolhido.

Documentos e evidências do teste (fotos, vídeos, laudos, manuais) são anexados no próprio formulário, no cadastro ou na edição. Cada anexo é uma linha de `TB_TESTE_ETIQUETAGEM_ANEXO` com o nome original, o tipo e o tamanho; o arquivo fica na pasta de anexos do servidor, fora do banco, `TX_REFERENCIA_ARQUIVO` aponta para ele (relativa à pasta de anexos) e `NO_PATH` registra o caminho absoluto no servidor da aplicação. São aceitos PDF, JPG, PNG, WEBP, HEIC, HEIF, MP4, MOV, DOCX e XLSX, com o conteúdo conferido contra a extensão; até 20 MB por arquivo, 90 MB por envio e 20 anexos por teste. Se o teste não for gravado, os arquivos do envio também não ficam. Na edição, um anexo marcado em "Excluir" sai do banco e da pasta ao salvar. Abrem os anexos os mesmos usuários que abrem o teste.

As etiquetas são elementos físicos que existem no mundo real, ou seja, não podemos propor valores aleatórios ao banco. A forma de lidar com isso é usando o relacionamento de `TB_ETIQUETA` e `TB_ETIQUETA_LOTE`. Sobre as etiquetas temos duas possibilidades:

1) Um evento convencional, avulso e geograficamente delimitado, por exemplo o Carnaval do RJ. Neste caso basta-se inserir na `TB_ETIQUETA_LOTE` uma ou mais faixas não sobrepostas de números de etiquetas relacionadas ao `ID_EVENTO`.

2) Grupos de eventos, onde temos uma coordenação nacional de vários eventos ocorrendo dentro de um mesmo contexto em locais diferentes. Exemplos desse tipo são: copa do mundo, olimpíadas. Ambos são grandes eventos e ocorrem em cidades e locais distintos. Para tal, temos etiquetas que valem em apenas um local ou seja associadas a `ID_EVENTO`e a um `ID_GRUPO_EVENTO` ao mesmo tempo, temos também casos mais amplos onde a etiqueta vale em todo o `ID_GRUPO_EVENTO`. Ressalto que a modelagem atual ainda não explica bem todos os detalhes, acho que ainda seria necessário inserir alguma espécie de prefixo da etiqueta 

| Modelo            | Quantidade | Numeração sequencial |
|-------------------|-----------:|----------------------|
| RIO               |      2.000 | 00001 a 02000        |
| BHZ               |      2.000 | 02001 a 04000        |
| BRS               |      1.500 | 04001 a 05500        |
| FTL               |      2.000 | 05501 a 07500        |
| PTA               |      1.500 | 07501 a 09000        |
| RCF               |      1.500 | 09001 a 10500        |
| SAL               |      1.500 | 10501 a 12000        |
| SAO               |      2.000 | 12001 a 14000        |
| IBC               |      2.000 | 14001 a 16000        |
| DRAW              |      1.000 | 16001 a 17000        |
| ALL               |      4.000 | 17001 a 21000        |
| DO NOT USE / NÃO USE |   4.000 | 21001 a 25000        |
| **Total**         | **25.000** | **00001 a 25000**    |

No exemplo acima: RIO, BHZ, BRS, FTL, PTA, SCF, SAL, SAO, IBC, DRAW são etiquetas disponibilizadas para locais específicos para uso, ou seja, um `ID_EVENTO` associado a um `ID_GRUPO_EVENTO`. Por outro lado `ALL`indica etiquetas que podem ser usadas em todos os eventos do `ID_GRUPO_EVENTOS` enquanto `DO NOT USE` não é permitido usar em nenhum evento do `ID_GRUPO_EVENTOS`.

As etiquetas são cadastradas num lugar só, no evento ou no grupo: escolhe-se a permissão (Permitido em todos, Permitido em um local ou Proibido) e depois o prefixo, a primeira e a última etiqueta. Podem entrar quantas faixas forem necessárias, de permissões diferentes, antes de salvar. Cada permissão tem o seu modelo de etiqueta. A faixa permitida em um local exige o prefixo da sede.

A faixa de um local cadastrada no grupo aguarda até ser ligada a um evento. O cadastro do evento lista as que ainda aguardam no grupo escolhido, e as marcadas passam a ser dele junto com a gravação. Digitar de novo uma faixa que já está no grupo é recusado, com a orientação de marcá-la.

A edição do evento funciona do mesmo jeito e tem um só botão de salvar. Ela mostra, marcadas, as etiquetas do grupo já ligadas ao evento e, desmarcadas, as que aguardam um; as que valem em todo o grupo e as de outros eventos não aparecem para edição. Desmarcar só desliga: a faixa volta a aguardar no grupo e nada é apagado do banco. A já usada em testes não pode ser desmarcada. A arte e a exclusão das etiquetas de um grupo ficam na página do grupo; só o evento fora de grupo muda a arte e exclui as próprias.

Seria também interessente acrescentar um campo opcional na `TB_ETIQUETA_LOTE` com um svg da etiqueta em base64 ou algum outro formato mais enxuto. A ideia é aparecer a etiqueta no formulário e a própria etiqueta ser editável e mostrar os números inseridos.

# CONSULTA

## EVENTO
As consultas são públicas, ou seja, todos os usuários podem abrir os registros de um evento qualquer. As demais ações dependem do vínculo com o evento (descrito na `TB_EVENTO_FISCAL`) e dos perfis mestres (descritos na `TB_FISCAL_ROLE`):

- Fiscais da equipe do evento podem cadastrar incidentes, emissões suspeitas e testes de etiquetagem nele.
- O coordenador do evento (`IC_COORDENACAO = 1`) e os administradores e desenvolvedores podem editar o evento. Os perfis mestres só valem com o modo correspondente ativado no menu do usuário.
- Fiscais não relacionados ao evento apenas o visualizam, com os registros e os tickets dele.
- A exclusão de um evento só poderá ser feita por acesso elevado: `ADMIN` ou `DEV`. Ao excluir um evento atualizamos o campo `IC_ATIVO = 0`; Também desabilitamos os cadastros de incidentes, tickets ou testes e etiquetagens.

## EVENTO ESCOLHIDO
O seletor do cabeçalho e a página de cada evento definem o evento em uso. Qualquer usuário identificado escolhe qualquer evento ativo e consulta os registros e os tickets dele. Cadastrar, editar e tratar tickets exige ser da equipe do evento ou usar um perfil mestre; para os demais, os botões e o menu Cadastro não aparecem, e o servidor recusa a gravação.

Cada página tem um papel só:

- **Início:** é o lugar de escolher o evento ou um grupo de eventos, mesmo com um já escolhido. Mostra primeiro os eventos do usuário, depois os outros e os grupos com algum evento ativo, com os encerrados recolhidos. A pesquisa de eventos (que inclui os desativados), os grupos de eventos e, nos modos Administrador e Desenvolvedor, o cadastro de evento e de grupo partem daqui.
- **Página do evento:** tem endereço próprio, para que o Voltar do navegador retorne à escolha. Abri-la torna o evento o escolhido. Traz só os dados dele: situação, período, local, equipe, etiquetas, grupo e um resumo em números: testes, dispositivos registrados (a soma dos equipamentos dos testes, homologados ou não), emissões suspeitas e incidentes (pendentes e concluídos), tickets (pendentes, em andamento, relatados e concluídos), atos de UTE, com a quantidade de faixas autorizadas por eles, e etiquetas em uso, como usadas/disponíveis (só do evento, de todo o grupo e proibidas). As usadas de uma faixa do grupo somam os testes de todos os eventos dele. Cada quadro do resumo abre a consulta do seu tipo; a página não tem atalhos de cadastro. "Trocar evento" volta à escolha. Editar e Excluir aparecem para quem pode.
- **Página do grupo de eventos:** período do primeiro início ao último fim, eventos e etiquetas com o uso de cada faixa, para qualquer usuário. Editar aparece nos modos Administrador e Desenvolvedor. O grupo não fica escolhido na sessão, porque todo registro pertence a um evento: dele se entra em um dos eventos.
- **Cadastro, Consulta e Tickets:** só os registros do evento escolhido. Sem um, pedem a escolha.

Escolher um evento em qualquer lista, inclusive na página do grupo, abre a página dele.


# TICKETS
O ticket é o tratamento de um problema do evento. Toda emissão suspeita e todo incidente cadastrado abre um ticket automaticamente, na mesma gravação, com prioridade Média e os fiscais do registro. Fiscais da equipe, o coordenador do evento e os perfis elevados também abrem tickets, que podem tratar várias emissões e incidentes do mesmo evento, ou nenhum, se houver descrição. O ticket exige ao menos um fiscal da equipe.

As prioridades são Baixa, Média e Alta. As situações (`TB_SITUACAO_TICKET`) seguem este fluxo:

1. `Pendente`: todo ticket começa aqui, aberto pelo sistema ou por uma pessoa. O primeiro comentário da equipe do evento o passa a `Em andamento`.
2. `Em andamento`: a equipe trata o problema e registra no histórico o que foi feito, com texto ou arquivos.
3. `Relatado`: o fiscal terminou e descreveu a providência tomada; pode relatar também direto de `Pendente`. Só o coordenador do evento ou um perfil elevado decide: conclui o ticket ou o devolve, informando o motivo.
4. `Concluído`: o problema está resolvido. O ticket não aceita mais comentários nem anexos, mas pode ser reaberto.

| De | Operação | Quem faz | Para |
| --- | --- | --- | --- |
| `Pendente` | Comentar | Equipe do evento | `Em andamento` |
| `Pendente` ou `Em andamento` | Relatar ao coordenador | Equipe do evento | `Relatado` |
| `Relatado` | Devolver aos fiscais | Coordenador ou perfil elevado | `Em andamento` |
| `Pendente`, `Em andamento` ou `Relatado` | Concluir | Coordenador ou perfil elevado | `Concluído` |
| `Concluído` | Reabrir | Equipe do evento | `Em andamento` |

A tela oferece só as operações que valem para a situação e para quem está usando, cada uma com a explicação do que acontece. Quem coordena conclui direto, sem relatar a si mesmo. O texto é obrigatório, com duas exceções: o comentário que só traz arquivos e a conclusão de um ticket já relatado.

O ticket só muda de situação por essas operações, e o servidor recusa qualquer outra passagem. A equipe edita o ticket enquanto ele está `Pendente` ou `Em andamento`; a edição não muda a situação. Um comentário no ticket `Em andamento` ou `Relatado` também não a muda.

O ticket devolvido ou reaberto volta a `Em andamento`, vem primeiro na lista, com destaque, e mostra o motivo.

**Situação das emissões e dos incidentes:** ninguém a escolhe; ela acompanha os tickets. O registro nasce `Pendente` e passa a `Concluída` quando todos os tickets dele estão concluídos. Volta a `Pendente` se um deles for reaberto ou se um novo ticket o incluir. Quando a edição retira o registro de um ticket, a situação é refeita com os que sobraram; sem nenhum, ela não muda.

**Anexos:** fotos, vídeos e documentos são enviados junto com qualquer operação do ticket aberto, com os mesmos tipos e limites dos outros registros (20 anexos por ticket). Cada um é uma linha de `TB_TICKET_ANEXO`, ligada à operação de `TL_TICKET` com que foi enviado, e aparece nela no histórico. A equipe pode excluir um anexo enquanto o ticket não estiver concluído; o nome do arquivo excluído fica no histórico. Quem consulta o evento abre os anexos.

Cada operação fica em `TL_TICKET`, com o autor e o horário: abertura, comentário, relato, devolução, conclusão, reabertura e cada campo editado, com o valor anterior e o novo. Comentários, providências e motivos ficam só no histórico, não no ticket.

Uma emissão só pode ser excluída enquanto o ticket aberto com ela não tiver outra operação; nesse caso, o ticket sai junto.

# LOCAL DOS REGISTROS
Na emissão suspeita, no incidente e nas estações da UTE, o município não é digitado: vem das coordenadas, digitadas ou marcadas no mapa, como no cadastro de evento, e sai quando o ponto muda. Na emissão e no incidente, o mapa sem ponto abre centralizado no local do evento. Neles o município é obrigatório: se a consulta ao Ibama falhar ou o ponto não tiver município, e só nesses casos, o formulário oferece a lista dos municípios da UF do evento.

# UTE
A UTE (Uso Temporário do Espectro) é a autorização que a Anatel publica num ato do SEI para uma entidade transmitir por um período. Ela vale para um evento ou, no máximo, para um grupo de eventos, e o mesmo ato não é cadastrado duas vezes.

As frequências autorizadas ficam em `TB_UTE_FREQUENCIA`, por estação do ato, separadas das medidas em campo (`TB_FREQ_EMITIDA`).

O cadastro pode começar pelo link do ato: o sistema lê o documento e preenche o formulário, mas nada é gravado sem que uma pessoa confira e aprove. O formato do ato não é garantido. O que não for reconhecido fica vazio e vira um aviso, e a soma dos valores das linhas lidas é comparada com o total impresso, para mostrar se faltou alguma. Sem o link, ou com um formato desconhecido, o preenchimento é manual. O servidor só acessa endereços de `https://sei.anatel.gov.br`.

- O cadastro da UTE escolhe uma entidade já cadastrada ou cria a nova junto com a UTE, com as regras dos outros registros: o CNPJ ou CPF é obrigatório e não se repete no mesmo perfil. A UTE não tem responsáveis.
- Na leitura do ato, a entidade que já existe com o documento vem escolhida, com o nome do cadastro; se o nome no ato for outro, a tela mostra os dois. Se não existir, a tela avisa que ela será criada.
- O município da estação é opcional e segue a regra do [local dos registros](#local-dos-registros). O lido no ato fica até o ponto mudar.
- Excluir a UTE não exclui a entidade.
- A equipe do evento cadastra a UTE do evento. Só o coordenador do evento e os perfis elevados cadastram a do grupo e excluem uma UTE.
- A equipe também edita a UTE do evento; a do grupo, só quem pode cadastrá-la. Quem cadastrou e a data do cadastro não mudam.
- Uma UTE indicada em testes ou emissões suspeitas não é excluída, e só deixa de valer para o grupo se nenhum outro evento a usar.

A UTE é indicada nos registros sempre pela mesma chave, `ID_UTE`, escolhida entre as que valem no evento:

- **Teste e etiquetagem:** só com a licença "UTE" (`TB_LICENCA`), que diz o enquadramento; `ID_UTE` diz qual é a autorização. Se o ato ainda não foi cadastrado, o teste é gravado sem ela e aparece como "UTE não informada" na consulta, até alguém editá-lo. Com outra licença, não há UTE.
- **Emissão suspeita:** opcional, quando o responsável apresenta uma autorização.

No teste e etiquetagem, a emissão digitada também é comparada com as frequências das UTEs do evento e do grupo, de qualquer período ou município. Se as faixas se sobrepõem, a linha mostra "UTE", a empresa e a faixa autorizada. A UTE indicada no próprio teste não gera aviso, e o aviso nunca impede o cadastro.

Na consulta da emissão suspeita e do teste com licença UTE, o sistema mostra as UTEs cuja faixa toca a das frequências medidas, marca as que estão fora do período ou em outro município e avisa se a indicada não autoriza alguma frequência. É só informação: quem decide se a emissão é regular é o fiscal.

# PLANEJADO
Regras herdadas do AppGrandesEventos que ainda não têm implementação neste repositório. Confirme com o desenvolvedor antes de implementá-las.

## AUDITORIA
Toda inclusão, edição ou exclusão relevante registra origem, registro afetado, usuário, campo alterado, valor anterior e valor novo. Inclusões e exclusões de imagens, registros e vínculos geram auditoria específica. Antes de gravar uma edição, os valores `NULL`, vazio, `NaN`, `none` e `null` são normalizados, e não se registra alteração quando o valor anterior e o novo forem equivalentes.

## VALIDAÇÃO DE FREQUÊNCIAS
No teste e etiquetagem e no cadastro de emissões, toda frequência incluída ou alterada é consultada no banco, tanto no registro novo quanto na edição (desconsiderando o próprio registro). No teste e etiquetagem, a frequência central e a banda ocupada também são comparadas com as emissões do mesmo evento e localidade, considerando a sobreposição entre frequência central e largura de banda.

As frequências do teste e etiquetagem e as da emissão suspeita ficam na mesma tabela, `TB_FREQ_EMITIDA`. Cada frequência pertence a um só registro (um teste ou uma emissão suspeita) e ao mesmo evento dele; uma emissão suspeita pode ter várias frequências.

O conflito apenas alerta o fiscal, já durante a inclusão ou alteração, com a entidade, o tipo, a etiqueta e o local disponíveis; nunca impede a gravação. O backend repete a consulta ao salvar, inclusive em fluxos offline ou por API.
