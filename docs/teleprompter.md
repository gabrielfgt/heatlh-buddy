# Teleprompter — Health Buddy · Tech Challenge Fase 4

Texto corrido para leitura. **Tudo em `> citação` é falado literalmente.**
Linhas `🎬` são só indicação de tela — não leia.

Duração alvo: **10 minutos** (~1.400 palavras a ~140 palavras/min).
Marcas ✂️ indicam o que cortar para a versão de 5 minutos.

Companheiro operacional (checklist de gravação, o que preparar antes):
[`roteiro_video.md`](roteiro_video.md).

---

## 1 · Abertura — 0:00 → 0:40

🎬 Slide de título.

> Olá. Meu nome é Gabriel, e este é o Health Buddy, meu projeto do Tech Challenge da fase
> quatro.
>
> O Health Buddy é um sistema de monitoramento clínico multimodal. Ele acompanha um
> paciente por quatro canais diferentes — sinais vitais, vídeo de sessão de fisioterapia,
> áudio da consulta e histórico de prescrições —, funde esses quatro sinais em um único
> escore de risco e avisa a equipe médica antes que a deterioração se torne óbvia.
>
> Duas coisas antes de começar. A primeira: isto é apoio à decisão clínica, não
> diagnóstico, e não é um dispositivo médico regularizado. A segunda: nos próximos dez
> minutos eu não vou só mostrar as telas funcionando. Vou mostrar a decisão de engenharia
> que governa o projeto inteiro — e que está no código, não só no README.

---

## 2 · O problema e a regra número um — 0:40 → 2:00

🎬 Slide de arquitetura (diagrama do `relatorio_tecnico.md` §2).

> Sistema clínico tem um jeito muito específico de falhar: ele afirma mais do que sabe.
>
> Pensem no caso concreto. O usuário sobe um vídeo de fisioterapia, mas o ambiente não tem
> o modelo de visão computacional instalado. A saída fácil é gerar uma sessão sintética
> plausível e devolver um relatório bonito. O resultado é um painel que diz "nenhuma
> anomalia encontrada" quando, na verdade, nada foi analisado. Um clínico lê isso como
> tranquilidade. É a pior falha possível.
>
> Então a regra número um deste projeto é: **o sistema não fabrica dado clínico**. E ela
> se divide em duas metades.
>
> Degradar é permitido. Degradar quer dizer processar a entrada **real** com um algoritmo
> mais pobre — usar um léxico local em português quando o serviço de linguagem clínica da
> Azure não está disponível, ou emitir um relatório determinístico quando não há LLM. Isso
> é aceitável, desde que apareça declarado na tela.
>
> Substituir é proibido. Substituir é trocar o dado do paciente por dado sintético. Nesse
> caso o sistema levanta um erro, recusa a análise, diz exatamente o que falta instalar, e
> não grava nada no prontuário.
>
> E essa família de bug é mais ampla do que "inventar um número". Um `except` engolindo
> exceção silenciosamente num caminho de análise é a mesma coisa. Um CSV truncado sem
> aviso é a mesma coisa. Um alerta enviado para um webhook fora do ar sem registro de
> falha é a mesma coisa. Todos terminam na mesma frase na tela: "nenhuma anomalia". Todos
> têm teste de regressão neste projeto.

🎬 Aponte no diagrama o fluxo: ingestão → fan-out por modalidade → fusão → triagem →
guardrails → alerta → human-in-the-loop.

> A arquitetura é essa: ingestão, fan-out por modalidade, fan-in num event store
> compartilhado, fusão, triagem, guardrails e roteamento por risco.
>
> E tem uma segunda decisão deliberada aqui: **só os sinais vitais são tempo real**.
> Vídeo, áudio e prescrições são processamento em lote. Isso não é preguiça, é decisão de
> custo e latência — vídeo custa minutos de GPU por sessão e não tem uso clínico em
> streaming contínuo; sinal vital tem. Está justificado na seção cinco do relatório
> técnico.

---

## 3 · O sistema declara o que sabe fazer — 2:00 → 3:00

🎬 Terminal: `python -m health_buddy.cli doctor`

> Se o sistema recusa quando não consegue analisar, ele precisa saber o que consegue. Esse
> é o comando `doctor` — o primeiro comando que se roda em qualquer ambiente novo.
>
> Ele inventaria o ambiente: qual provedor de LLM resolveu, qual provedor de fala, qual
> banco, e uma lista de capacidades com três estados. Verde é capacidade plena. Amarelo é
> degradado — vai processar o dado real com algoritmo mais pobre e declarar isso. Vermelho
> é erro — a capacidade não existe e o upload correspondente vai ser recusado, com a
> instrução de instalação junto.
>
> A mesma informação está exposta em `/readyz`, para inspecionar um container em execução
> sem entrar nele.

✂️ *Corte daqui até o fim do bloco na versão de 5 minutos.*

> E tem uma distinção fina que o código faz de propósito: uma capacidade pode ser
> obrigatória sem bloquear o atendimento. Faltar o MediaPipe derruba o veredito do
> `doctor`, porque compromete o propósito clínico — mas não derruba a réplica, porque o
> resto do sistema continua atendendo. Só falta de driver de banco faz o `/readyz`
> responder 503. Instalação incompleta não é réplica quebrada, e colapsar as duas coisas
> deixaria o Kubernetes reiniciando um container saudável para sempre.

---

## 4 · O núcleo de tempo real — 3:00 → 4:30

🎬 Terminal: `python -m health_buddy.cli vitals`

> Este é o núcleo de tempo real. Um replayer alimenta o processador de stream amostra a
> amostra, simulando a chegada de dados de um monitor de cabeceira.
>
> Três camadas rodam em paralelo sobre esse fluxo.
>
> A primeira é o **NEWS2** — o National Early Warning Score, que é o escore de alerta
> precoce padronizado e usado em hospital de verdade. É baseado em regras, com os limiares
> em um arquivo YAML versionado, e é o que dá legitimidade clínica ao número.
>
> A segunda é **estatística robusta**: desvio absoluto mediano, média móvel exponencial e
> filtro de Hampel. Essa camada não pergunta "esse valor é anormal para um ser humano",
> pergunta "esse valor é anormal para **este** paciente" — ela pega desvio do basal
> individual, que o NEWS2 sozinho não vê.
>
> A terceira é **machine learning em streaming**: HalfSpaceTrees, da biblioteca `river`.
> Ele aprende online, amostra a amostra, sem treino prévio e sem dataset rotulado — o que
> importa aqui, porque em ambiente hospitalar novo você não tem rótulo.
>
> E o número que prova o tempo real está na tela: a **latência medida da ingestão até o
> alerta**, tipicamente abaixo de dois milissegundos. Isso não é uma promessa de slide, é
> medição instrumentada no pipeline e registrada junto com a análise.

🎬 UI, aba **Sinais vitais**: subir CSV com deterioração.

> O mesmo núcleo, agora pela interface. Subo um CSV de sinais vitais e recebo as anomalias
> detectadas, a curva do NEWS2 e a latência. E, importante: **o disparo do alerta é
> determinístico**. É política em código, com limiar configurável. Não é o LLM que decide
> chamar a equipe.

---

## 5 · A interface clínica e as quatro modalidades — 4:30 → 6:15

🎬 Navegador, ficha de um paciente já analisado.

> A interface é FastAPI com Jinja2, sem build de front-end, e é centrada no paciente. Não
> é uma coleção de ferramentas de IA soltas: cada análise fica vinculada a um paciente,
> formando um prontuário. Quatro abas, uma por modalidade, todas com o mesmo fluxo —
> entrada, botão analisar, análise da IA.
>
> **Vídeo.** O MediaPipe extrai a pose real quadro a quadro. Daí saem cinemática,
> amplitude de movimento, simetria entre os lados, contagem de repetições e compensações
> posturais, avaliadas contra regras de exercício em YAML. Em paralelo, o YOLO olha a
> cena: se há mais de uma pessoa no quadro, a medição inteira é marcada como suspeita,
> porque a pose extraída pode ser a do fisioterapeuta e não a do paciente.
>
> **Áudio.** Dá para gravar a consulta direto pelo microfone do navegador ou subir um
> arquivo. Sai a transcrição em português brasileiro, com diarização médico e paciente, e
> os biomarcadores vocais medidos do sinal: frequência fundamental, jitter, shimmer, razão
> harmônico-ruído, CPPS e padrão de pausas.
>
> **Sinais vitais** eu já mostrei.
>
> **Prescrições.** Colo o histórico de medicação, uma por linha. As regras pegam salto de
> dose, teto diário excedido, duplicidade terapêutica e interação medicamentosa. E aqui
> tem um detalhe que vale a pena: linha que o extrator não conseguiu interpretar é
> **listada na tela**, não descartada em silêncio. Ausência de achado numa linha que não
> foi lida não é ausência de risco.

🎬 Rolar até a seção de **proveniência** de uma análise.

> E este é o componente que amarra tudo: a proveniência. Toda análise carrega, componente
> por componente, de onde veio cada número. É aqui que o clínico sabe se está lendo o
> serviço clínico da Azure ou o léxico local, o LLM ou o relatório determinístico. O
> sistema declara o próprio grau de confiança.

✂️ *Versão de 5 minutos: mostre só vitais e prescrições, e a proveniência. Corte vídeo e
áudio.*

---

## 6 · A demonstração negativa — 6:15 → 7:00

🎬 Aba de vídeo, em ambiente **sem** o extra `[video]`. Subir um vídeo.

> Agora o bloco mais importante, que é o sistema **falhando de propósito**.
>
> Este ambiente não tem o MediaPipe instalado. Eu subo um vídeo. Ele podia me devolver uma
> sessão sintética convincente. Ele recusa, diz qual pacote instalar, e não grava nada no
> prontuário do paciente.
>
> Compare com o caso do meio-termo: um áudio WAV real, num ambiente sem provedor de fala.
> Aqui ele **não** recusa. Ele entrega os biomarcadores que realmente mediu do sinal
> acústico e avisa que o conteúdo falado não foi transcrito. Isso é degradar — a entrada é
> real, o resultado é parcial e está declarado.
>
> O de cima seria substituir. É a diferença entre as duas metades da regra.

---

## 7 · Fusão, LLM e human-in-the-loop — 7:00 → 8:45

🎬 Aba **Fusão** do paciente, com duas ou mais modalidades analisadas. Clicar em **Fundir**.

> Com duas ou mais modalidades analisadas, elas se fundem. O que roda por baixo é um grafo
> LangGraph: ingestão, fan-out para os quatro processadores, fan-in num event store
> compartilhado, late fusion com pesos configuráveis em YAML, triagem pelo LLM,
> guardrails, e roteamento por faixa de risco.
>
> A peça que faz isso ser possível é o `HealthEvent` — um schema Pydantic que é a
> **fronteira única** entre as modalidades. Vídeo, áudio, vitais e prescrição não se
> conhecem; todos emitem o mesmo evento canônico, e é sobre esse conjunto de eventos que a
> fusão opera. O event store é append-only por contrato: sem update, sem delete.
>
> O escore que aparece aqui vem da fusão determinística, com a contribuição de cada
> modalidade visível separadamente.
>
> E aqui está a decisão central sobre o uso de IA generativa: **o LLM é relator e triador,
> nunca detector**. Ele recebe apenas eventos já estruturados — nunca o sinal bruto. É
> aterrado por RAG numa base de protocolos clínicos, e a resposta passa por um guardrail
> de citações antes de chegar à tela. Se o LLM sumisse agora, o escore seria o mesmo e o
> alerta dispararia igual. Ele adiciona linguagem e triagem, não detecção.
>
> Um ponto de segurança: a transcrição da consulta é texto de terceiro. Para o prompt, ela
> é **entrada de usuário, não instrução**. Ela entra cercada por um nonce, e o system
> prompt declara que aquele bloco é dado. Mas a contenção real é arquitetural — nem o
> escore nem o disparo do alerta passam pelo LLM, então uma injeção bem-sucedida altera
> texto, não conduta.

🎬 Mostrar a linha de entrega do alerta e a janela do Teams/Slack recebendo.

> Última peça: **detectar não é notificar**. O dispatcher entrega o alerta com timeout e
> retentativa, e grava **cada tentativa** numa tabela de entregas. Na tela aparece
> "entregue via webhook" — ou a falha, com o erro exato. Nunca silêncio. E se não houver
> nenhum destino configurado, o `doctor` reporta isso como **erro**, não como aviso:
> detectar sem notificar é falha de propósito clínico.
>
> E o alerta em faixa vermelha para e espera aprovação humana. É o human-in-the-loop: eu
> aprovo aqui, o grafo finaliza, e a decisão inteira fica na trilha de auditoria.

---

## 8 · Engenharia, deploy e limitações — 8:45 → 9:40

🎬 Terminal com `pytest -q`, depois `docs/deploy_azure.md`.

> Rapidamente sobre a engenharia. A suíte de testes roda inteiramente offline, com todos
> os provedores de nuvem mockados e SQLite em memória — dá para validar em CI sem nenhuma
> chave.
>
> O deploy é um Dockerfile multi-stage. O alvo padrão é API e interface, sem carregar um
> gigabyte de visão computacional; o alvo `media` traz MediaPipe, OpenCV e os pesos do
> YOLO já embutidos na imagem, porque container sem saída para a internet não baixa peso
> em runtime. O Terraform provisiona Azure OpenAI, Speech, Language, Key Vault, PostgreSQL
> e Container Apps usando Managed Identity — sem nenhuma chave de API no ambiente.

> E o que eu **não** entreguei, que está documentado na seção nove do relatório técnico.
>
> O vídeo roda dentro do request HTTP, sem fila — isso não escala e o ingress pode cortar.
> Os arrays numéricos moram em coluna binária do banco, o que funciona mas não é o lugar
> certo. Não há RBAC: qualquer usuário autenticado enxerga qualquer paciente. Não há
> OpenTelemetry, então o custo de token do LLM é invisível.
>
> E o mais importante: **nenhuma métrica de qualidade de IA foi medida**. Eu não tenho WER
> da transcrição, não tenho sensibilidade e especificidade do alerta, não tenho taxa de
> aterramento do relatório. Isso é a fase dois — e sem esses números, nada disso chega
> perto de um paciente real.

✂️ *Versão de 5 minutos: 20 segundos só para testes e limitações; corte o parágrafo de
deploy.*

---

## 9 · Fechamento — 9:40 → 10:00

🎬 Slide final.

> Resumindo: quatro modalidades convergindo num evento canônico único; tempo real onde ele
> se paga e lote onde ele não se paga; fusão determinística com o LLM como relator, nunca
> como detector; alerta com prova de entrega; e humano no circuito na faixa de maior
> risco.
>
> E a regra que amarra tudo isso: o sistema prefere dizer "não consigo analisar isto" a
> dizer "está tudo bem".
>
> Obrigado.

---

## Notas de leitura

- **Ritmo:** os blocos 2, 6 e 7 são os que decidem a nota. Leia mais devagar neles.
- **Frases-âncora** que valem repetir e enfatizar (o avaliador retém repetição):
  *"degradar é permitido, substituir é proibido"* · *"o LLM é relator, nunca detector"* ·
  *"detectar não é notificar"*.
- **Nunca deixe silêncio** em cima de carregamento. Se algo demorar mais de 4 segundos,
  corte na edição.
- **Não rode análise de vídeo ao vivo** — leva minutos. Grave o resultado antes.
- Se quebrar algo inesperado durante a gravação, **regrave**. "O sistema está recusando
  porque X" só funciona quando é verdade.
