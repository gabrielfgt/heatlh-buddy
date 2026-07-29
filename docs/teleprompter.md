# Teleprompter — Health Buddy

Texto para ler em voz alta. Explica o problema, a arquitetura e a tecnologia, em nível
alto. Cerca de 6 minutos de leitura. Frases curtas de propósito — cabem numa respiração.

---

## O problema

Deterioração clínica quase nunca é súbita. Ela costuma dar sinais por horas.

O problema é que esses sinais ficam espalhados por canais que ninguém correlaciona em
tempo útil. A enfermagem anota os sinais vitais. O fisioterapeuta observa a marcha. O
médico ouve a queixa na consulta. O farmacêutico revisa a prescrição.

Quatro pessoas, quatro pedaços do mesmo quadro, em sistemas que não conversam.

O Health Buddy junta esses quatro canais num único escore de risco — e faz isso de um
jeito que dá para auditar.

---

## O que o sistema faz

É um sistema de monitoramento clínico multimodal, com quatro entradas: sinais vitais,
vídeo de cinesioterapia, áudio de consulta e a evolução da prescrição.

Cada canal produz eventos no mesmo formato. Os eventos são fundidos num escore. O escore
vira um alerta. E o alerta passa por revisão humana antes de acionar a equipe.

É apoio à decisão, não diagnóstico. E isso não é uma ressalva no rodapé — está no
comportamento do sistema.

---

## O princípio que governa o projeto

Antes da arquitetura, a regra que decide todas as escolhas de projeto aqui: **nunca
fabricar dado clínico.**

Ela tem duas metades que parecem iguais e são opostas.

A primeira: **degradar é permitido.** Se o serviço de NLP clínico da Azure não está
disponível, eu processo a transcrição real com um léxico local mais pobre. Continua sendo
o dado do paciente — a análise é só mais fraca, e isso aparece na tela.

A segunda: **substituir é proibido.** Eu nunca troco a waveform, os landmarks ou o CSV do
paciente por dado sintético. Se não consigo analisar de verdade, o sistema recusa a
análise e explica o que falta.

A diferença importa. Se eu não consigo processar um vídeo, o caminho fácil é gerar uma
pose sintética, calcular a amplitude de movimento e mostrar o número na tela. Aquele
número seria plausível — e seria falso, sobre um paciente real.

Esse é o pior modo de falha num sistema clínico, porque é invisível. Ninguém desconfia de
um número que parece certo.

Todo resultado de análise carrega um campo de proveniência dizendo de onde cada número
veio e em qual modo o sistema estava operando.

---

## Arquitetura

O sistema tem duas entradas e um núcleo.

A primeira entrada é a aplicação web: uma análise por modalidade, cada uma gravando seus
eventos e sua proveniência no banco.

A segunda é o orquestrador, que entra na **fusão**: ele reconstrói o quadro do paciente a
partir das análises já persistidas e roda o grafo de decisão. Ingestão, fan-out para as
quatro modalidades, fan-in, fusão, triagem, guardrails e roteamento por risco. Risco alto
vai para alerta e revisão humana; o resto vai para a trilha de auditoria.

No centro existe um contrato único chamado `HealthEvent`. Toda modalidade emite o mesmo
formato — é a fronteira única de fusão, e é o que permite acrescentar um canal novo sem
acoplar os domínios.

O armazenamento de eventos é append-only por contrato: sem update, sem delete. Num sistema
clínico, histórico de sinal é evidência.

---

## Uma assimetria deliberada

Só os sinais vitais são tempo real. Vídeo, áudio e prescrições são batch.

Isso não é dívida técnica, é decisão de custo e latência. Deterioração fisiológica evolui
em minutos, então ali a latência é a função do produto. Uma sessão de fisioterapia
analisada trinta segundos depois não muda conduta nenhuma — e inferência de pose é caríssima.

Tornar tudo tempo real seria pagar fila, workers e backpressure sem ganho clínico.

---

## Como a detecção funciona

Nos vitais, três camadas independentes rodam sobre cada amostra.

A primeira é o NEWS2, o escore de alerta precoce do Royal College of Physicians.
Determinístico, validado clinicamente, explicável parâmetro por parâmetro.

A segunda é estatística robusta sobre o baseline **individual** do paciente — mediana e
desvio absoluto mediano, não média e desvio-padrão, porque média e desvio são contaminados
exatamente pelos eventos que eu quero detectar. Isso pega o que o NEWS2 não pega: uma
frequência cardíaca subindo de 60 para 95 pontua zero no NEWS2, mas para quem tem baseline
de 60 é um desvio importante.

A terceira é machine learning online, com aprendizado incremental e sem treino prévio.

E o alerta não dispara na primeira amostra anômala. Ele exige persistência, e aplica
histerese para limpar. Sem isso, um artefato de sensor aciona o time de resposta rápida — e
em duas semanas a equipe ignora o sistema. Alarm fatigue é o que aposenta monitoramento
clínico.

Nas outras modalidades a lógica é a mesma em espírito: regras determinísticas e
explicáveis. Nas prescrições, por exemplo, salto abrupto de dose, teto diário,
duplicidade terapêutica e interação medicamentosa. E se o extrator não conseguiu ler todas
as linhas, o sistema declara isso — porque ausência de achado numa linha que não foi lida
não é ausência de risco.

---

## O papel do LLM

A fusão soma as modalidades numa fórmula simples de propósito: gravidade, vezes peso da
modalidade, vezes confiança. Cada ponto do escore é rastreável até um evento específico.
Existem overrides de segurança: um NEWS2 vermelho força banda crítica, porque uma média
ponderada pode diluir um sinal que, isolado, exige resposta imediata.

Eu poderia ter usado embeddings e um modelo treinado. Teria mais poder de representação e
nenhuma explicabilidade — em contexto clínico, é troca ruim.

O relatório clínico é escrito por um modelo de linguagem. E aqui está a decisão de
arquitetura mais importante do projeto: **o modelo é relator e triador, nunca detector.**

Ele não calcula o escore, não decide a banda, não dispara o alerta. Ele nunca vê a
waveform, nem o vídeo, nem o CSV cru. Recebe eventos já estruturados e escreve o texto que
o médico lê.

As citações de protocolo passam por um guardrail: qualquer referência que não exista nos
documentos efetivamente recuperados é removida. Um modelo que inventa referência cria
autoridade falsa.

E a transcrição de uma consulta é fala de outra pessoa passando por um reconhecedor de
voz — é entrada de usuário, não instrução. Ela entra cercada por um delimitador com nonce
aleatório por chamada. Mas a contenção real é arquitetural: como o escore e o disparo não
passam pelo modelo, uma injeção bem-sucedida corrompe o texto que o médico lê — já é
grave — mas não muda a decisão do sistema.

---

## Disparar não é notificar

O sistema separa dois fatos que a maioria dos sistemas confunde: **o alerta foi
disparado** e **a equipe foi avisada.**

O primeiro é determinístico e local. O segundo depende de rede alheia — e falha.

Então cada tentativa de entrega vira uma linha no banco, com tempo e resultado. Um webhook
fora do ar aparece como falha na ficha do paciente, não como silêncio. E o despachante
nunca derruba a análise: perder o quadro clínico porque um webhook caiu troca um problema
por um pior.

Se não existe nenhum destino de alerta configurado, o sistema reporta isso como **erro**,
não como aviso. Detectar sem notificar não é meio-sucesso; é falha de propósito.

Depois de entregue, o alerta continua aberto, esperando decisão humana: aprovar,
encaminhar ou descartar. Cada decisão vai para a auditoria. O sistema notifica; o sistema
não decide sozinho.

---

## Tecnologia

Python, com FastAPI e templates server-side na aplicação web. SQLAlchemy Core sobre um
schema único que roda em SQLite no laptop e em PostgreSQL em produção — trocar é trocar
uma variável de ambiente.

LangGraph para o grafo de orquestração. GPT via Azure OpenAI para relatório e triagem, com
RAG para aterrar as citações. Reconhecimento de fala e NLP clínico pelos serviços da Azure,
com fallback local quando não há credencial.

Na visão, MediaPipe para pose e YOLO para cena. Nos vitais, `river` para o modelo online, e
NumPy e SciPy para a estatística e os biomarcadores acústicos.

Um comando de diagnóstico inventaria o ambiente e diz, antes de qualquer uso, o que
funciona de verdade nesta instalação, o que está degradado e o que está indisponível. A
mesma informação é exposta pelo endpoint de readiness, para inspecionar um container
rodando.

Empacotado em Docker, com duas imagens: uma leve com API e UI, outra com o stack de visão.
Infraestrutura descrita em Terraform, com deploy em Azure Container Apps.

A suíte de testes roda inteiramente offline, sem tocar em rede — e inclui testes de
regressão específicos para a regra de não fabricar dado.

---

## Limites

Preciso ser honesto sobre o que não está pronto, porque um sistema clínico que esconde os
próprios limites é pior que um sistema limitado.

Não há controle de acesso por papel: qualquer usuário autenticado vê qualquer paciente.
Vídeo roda dentro da requisição, sem fila, então sessão longa pode estourar timeout. Custo
e consumo de tokens do modelo são invisíveis — falta instrumentação.

E a lacuna mais importante: **nenhuma métrica de IA foi medida ainda.** Não sei a taxa de
erro da transcrição, nem a sensibilidade e especificidade do alerta, nem a taxa de
aterramento do relatório.

Então eu não afirmo nada sobre desempenho clínico. O que este MVP demonstra é arquitetura,
explicabilidade e latência medida — não acurácia. Medir acurácia exige dataset anotado com
desfecho, e é o que separa isto de um piloto clínico de verdade.

---

## Fechamento

Resumindo: detecção determinística e auditável, modelo de linguagem só onde ele é seguro,
latência medida em vez de alegada, e um sistema que prefere recusar a inventar.

Obrigado.
