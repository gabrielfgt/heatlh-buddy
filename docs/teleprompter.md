# Teleprompter — apresentação em vídeo do Health Buddy

Roteiro de ~12 minutos. Texto em **>** é para ler em voz alta; linhas em `[ ]` são
ações de tela e não devem ser lidas. As frases são curtas de propósito — cabem numa
respiração.

**Convenções**

- `[TELA: …]` → o que mostrar
- `[AÇÃO: …]` → o que clicar/digitar
- `[PAUSA]` → respire; deixe o número aparecer
- ⏱ tempo acumulado sugerido

---

## Preparação (antes de gravar)

```bash
# 1. Receptor de alertas local — para provar entrega de verdade
python - <<'PY' &
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        print("\n=== ALERTA RECEBIDO ===\n" + self.rfile.read(n).decode(), flush=True)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}')
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", 8899), H).serve_forever()
PY

# 2. Suba a UI com destino de alerta configurado
ALERT_WEBHOOK_URL=http://127.0.0.1:8899/alertas python -m health_buddy.cli web
```

**Checklist**

- [ ] Dois pacientes preparados: um para o CSV real, outro para o cenário de deterioração
- [ ] Terminal com fonte grande, tema claro, e o log do receptor de alertas visível
- [ ] `data/eicu_demo/synthetic.csv` à mão para arrastar
- [ ] Um arquivo `.txt` de prescrição com 6 linhas (3 em formato irregular, de propósito)
- [ ] Um `.mp4` qualquer à mão — para a cena da recusa de vídeo
- [ ] MediaPipe **não** instalado (é isso que torna a cena da recusa possível)
- [ ] Login: `medico@hospital.local` / `saude123`

**Números para ter na ponta da língua**

| | |
|---|---|
| Latência ingestão→alerta | ~0,01 ms por amostra |
| Escore do caso crítico | 14.519, banda vermelha |
| Entrega do webhook | 30,6 ms, 1 tentativa |
| Testes | 145, todos offline |
| Camadas de detecção nos vitais | 3 |

---

## 1. Abertura — o problema ⏱ 0:00–0:50

`[TELA: slide de título, ou a tela de login do sistema]`

> Deterioração clínica quase nunca é súbita.

> Ela costuma dar sinais por horas. O problema é que esses sinais ficam
> espalhados por canais que ninguém correlaciona em tempo útil.

> A enfermagem anota os sinais vitais.
> O fisioterapeuta observa a marcha.
> O médico ouve a queixa na consulta.
> O farmacêutico revisa a prescrição.

`[PAUSA]`

> Quatro pessoas, quatro pedaços do mesmo quadro, em sistemas que não conversam.

> O Health Buddy junta esses quatro canais num único escore de risco. E faz isso
> de um jeito que dá para auditar.

---

## 2. O que é ⏱ 0:50–1:35

`[TELA: dashboard de pacientes]`

> É um sistema de monitoramento clínico multimodal. Quatro entradas:

> Sinais vitais, em tempo real.
> Vídeo de cinesioterapia.
> Áudio de consulta.
> E a evolução da prescrição.

> Cada canal produz eventos no mesmo formato. Os eventos são fundidos num escore.
> O escore vira um alerta. E o alerta passa por revisão humana antes de acionar a
> equipe.

`[PAUSA]`

> É apoio à decisão. Não é diagnóstico. E isso não é uma ressalva jurídica no
> rodapé — está no comportamento do sistema, como eu vou mostrar.

---

## 3. O princípio que governa tudo ⏱ 1:35–3:05

`[TELA: terminal, limpo]`

> Antes da demonstração, preciso explicar a regra que decide todas as decisões de
> projeto aqui. Porque é ela que diferencia este sistema.

> A regra é: **nunca fabricar dado clínico.**

`[PAUSA]`

> E ela tem duas metades que parecem parecidas e são opostas.

> A primeira: **degradar é permitido.** Se eu não tenho o serviço clínico de NLP
> da Azure, eu processo a transcrição real com um léxico local mais pobre. Continua
> sendo o dado do paciente. É só uma análise mais fraca — e isso aparece na tela.

> A segunda: **substituir é proibido.** Eu nunca troco a waveform, os landmarks ou
> o CSV do paciente por dado sintético.

`[PAUSA]`

> A diferença importa muito. Se eu não consigo analisar um vídeo de verdade, o
> caminho fácil é gerar uma pose sintética, calcular a amplitude de movimento e
> mostrar o número na tela.

> Aquele número seria plausível. E seria falso. Sobre um paciente real.

> Esse é o pior modo de falha possível num sistema clínico — porque é invisível.
> Ninguém desconfia de um número que parece certo.

> Então o sistema recusa. E eu vou mostrar ele recusando, no final.

---

## 4. `doctor` — honestidade sobre o ambiente ⏱ 3:05–4:05

`[AÇÃO: rodar `python -m health_buddy.cli doctor`]`

> Este é o primeiro comando que se roda em qualquer ambiente novo. Ele responde uma
> pergunta simples: o que funciona de verdade nesta instalação?

`[TELA: saída do doctor, com os ✅ ⚠️ ❌ visíveis]`

> Verde é o que funciona. Amarelo é o que está degradado, mas ainda usa o dado real.
> Vermelho é o que impede o sistema de cumprir o propósito clínico.

`[AÇÃO: apontar a linha do vídeo]`

> Aqui: MediaPipe não está instalado. Então upload de vídeo vai ser rejeitado. O
> comando já avisa, e já diz o `pip install` que resolve.

`[AÇÃO: apontar a linha de alerta]`

> E esta linha é a minha favorita. Se não existe destino de alerta configurado, isso
> é reportado como **erro** — não como aviso.

> Porque detectar sem notificar não é meio-sucesso. É falha de propósito. O sistema
> trata assim.

---

## 5. Vitais em tempo real ⏱ 4:05–6:05

`[AÇÃO: abrir a aba de sinais vitais do primeiro paciente]`

> Vamos aos vitais. Este é o único canal com garantia de latência, e eu já explico
> por quê.

`[AÇÃO: subir `data/eicu_demo/synthetic.csv`]`

> Estou subindo um CSV real de UTI. Duzentas e quarenta amostras.

`[PAUSA — deixar processar]`

> Três camadas independentes rodam sobre cada amostra.

> A primeira é o NEWS2 — o escore de alerta precoce do Royal College of Physicians.
> Determinístico, validado clinicamente, e explicável parâmetro por parâmetro.

> A segunda é estatística robusta sobre o baseline **individual** do paciente.
> Mediana e MAD, não média e desvio-padrão. Porque média e desvio são contaminados
> exatamente pelos eventos que eu quero detectar.

> Isso pega o que o NEWS2 não pega. Uma frequência cardíaca subindo de 60 para 95
> pontua zero no NEWS2. Mas para quem tem baseline de 60, é um desvio importante.

> A terceira camada é machine learning online. HalfSpaceTrees, aprendizado
> incremental, sem treino prévio.

`[AÇÃO: apontar a proveniência na tela]`

> E olhem aqui. A proveniência diz: duzentas e quarenta linhas do CSV enviado,
> medido. O sistema declara de onde cada número veio.

`[AÇÃO: apontar a latência]`

> Latência ingestão até decisão: medida por amostra. Não é alegação de slide — é um
> campo do payload do alerta.

`[PAUSA]`

> E um detalhe que decide se um sistema desses sobrevive na prática: o alerta **não**
> dispara na primeira amostra anômala.

> Ele exige persistência — anomalia sustentada por três amostras. E aplica histerese
> — só limpa depois de três amostras calmas.

> Sem isso, um artefato de sensor aciona o time de resposta rápida, e em duas semanas
> a equipe ignora o sistema. Alarm fatigue é o que aposenta monitoramento clínico.

---

## 6. Prescrições — e o silêncio que o sistema recusa ⏱ 6:05–7:35

`[AÇÃO: abrir a aba de prescrições, subir o .txt de 6 linhas]`

> Prescrições agora. Quatro regras determinísticas sobre a linha do tempo: salto
> abrupto de dose, teto diário, duplicidade terapêutica, e interação medicamentosa.

`[PAUSA — deixar processar]`

`[AÇÃO: apontar a proveniência: "3 de 6 linhas reconhecidas"]`

> E aqui está a coisa mais importante desta tela inteira.

> Eu subi seis linhas. O extrator reconheceu três.

> O sistema diz isso. Em vez de analisar as três e apresentar o resultado como se
> fosse a prescrição completa.

`[AÇÃO: apontar o aviso sobre linhas não lidas]`

> E vai além: ele avisa que a ausência de achado numa linha que não foi lida **não
> é** ausência de risco.

`[PAUSA]`

> Parece um detalhe de interface. Não é. É a diferença entre um sistema que informa
> e um sistema que tranquiliza sem base.

> Se eu descartasse as três linhas ilegíveis em silêncio, a tela diria "nenhuma
> anomalia encontrada". E isso seria mentira.

---

## 7. Fusão, LLM e o guardrail ⏱ 7:35–9:35

`[AÇÃO: ir para o segundo paciente — o do cenário de deterioração — e abrir a aba de fusão]`

> Agora a fusão. É onde as modalidades se encontram.

`[AÇÃO: clicar em "Recalcular diagnóstico"]`

> Isso está rodando um grafo LangGraph. Ingestão, fan-out para as quatro
> modalidades, fan-in, fusão, triagem, guardrails, e roteamento por risco.

`[PAUSA — deixar completar]`

`[TELA: escore 14.519, banda Crítico]`

> Escore quatorze e meio. Banda vermelha.

`[AÇÃO: apontar as contribuições por modalidade]`

> E vejam: o escore é decomposto. Vitais contribuíram dez. Prescrições, quatro e
> meio.

> A fórmula é simples de propósito: gravidade vezes peso da modalidade vezes
> confiança. Cada ponto deste escore é rastreável até um evento específico.

> Eu poderia ter usado embeddings e um modelo treinado. Teria mais poder de
> representação — e nenhuma explicabilidade. Num contexto clínico, isso é troca ruim.

`[AÇÃO: apontar "Override de segurança: news2_red"]`

> E aqui tem um override. NEWS2 vermelho força banda crítica independentemente do
> agregado. Porque uma média ponderada pode diluir um sinal que, isolado, exige
> resposta imediata.

`[PAUSA]`

`[AÇÃO: rolar até o relatório clínico]`

> Este relatório foi escrito por GPT. E agora a decisão de arquitetura mais
> importante do projeto:

> **O modelo de linguagem é relator e triador. Nunca detector.**

> Ele não calcula o escore. Não decide a banda. Não dispara o alerta. Ele nunca vê a
> waveform, nem o vídeo, nem o CSV cru.

> Ele recebe eventos já estruturados e escreve o texto que o médico lê.

`[AÇÃO: apontar as citações do relatório]`

> As citações de protocolo passam por um guardrail. Qualquer referência que não exista
> nos documentos efetivamente recuperados pelo RAG é **removida**.

> Porque um modelo que inventa uma referência de protocolo cria autoridade falsa. E
> isso, num sistema clínico, é inaceitável.

`[PAUSA]`

> Vale dizer também: a transcrição de uma consulta é fala de outra pessoa passando
> por um reconhecedor de voz. É entrada de usuário, não instrução.

> Então ela entra cercada por um delimitador com nonce aleatório por chamada. Um
> delimitador fixo não serve — quem está falando pode simplesmente pronunciá-lo.

> Mas a contenção real é arquitetural: como o escore e o disparo não passam pelo
> modelo, uma injeção bem-sucedida corrompe o texto que o médico lê — já é grave —
> mas não muda a decisão do sistema.

---

## 8. Disparar não é notificar ⏱ 9:35–10:35

`[AÇÃO: apontar "notificação entregue via webhook" na tela]`

> Olhem esta linha: notificação entregue via webhook, uma tentativa, trinta
> milissegundos.

`[AÇÃO: alternar para o terminal com o log do receptor de alertas]`

> E aqui está o payload chegando do outro lado. Com o escore, a banda, os eventos que
> dispararam e as ações recomendadas.

`[PAUSA]`

> O sistema separa dois fatos que a maioria dos sistemas confunde:

> **O alerta foi disparado.** E: **a equipe foi avisada.**

> O primeiro é determinístico e local. O segundo depende de rede alheia — e falha.

> Cada tentativa de entrega vira uma linha no banco. Um webhook fora do ar aparece
> como falha vermelha na ficha do paciente. Não como silêncio.

`[AÇÃO: apontar o estado do alerta como "open" / os botões de decisão]`

> E o alerta continua **aberto**, esperando decisão humana. Aprovar, encaminhar ou
> descartar. Cada decisão vai para a trilha de auditoria.

> O sistema notifica. O sistema não decide sozinho.

---

## 9. A recusa — o momento que define o projeto ⏱ 10:35–11:20

`[AÇÃO: abrir a aba de vídeo e tentar subir o .mp4]`

> Última demonstração. E é a que eu mais gosto.

> Vou tentar subir um vídeo. Lembrem: MediaPipe não está instalado neste ambiente.

`[PAUSA — deixar o erro aparecer]`

`[TELA: mensagem de recusa com a remediação]`

> Recusado. Com a mensagem do que falta e o comando exato que resolve.

`[PAUSA]`

> Eu tinha tudo para fingir aqui. O sistema tem um gerador de pose sintética — ele
> está no repositório, é usado nos testes.

> Eu poderia ter analisado uma pose falsa e mostrado uma amplitude de movimento
> bonita na tela. A demonstração ficaria mais impressionante.

> E o número seria inventado.

> Então o sistema recusa. Essa é a decisão de engenharia da qual eu mais me orgulho
> neste projeto.

---

## 10. Arquitetura, em uma respiração ⏱ 11:20–12:05

`[TELA: diagrama de arquitetura, ou o README aberto]`

> Fechando com a estrutura.

> Um contrato canônico chamado `HealthEvent`. Toda modalidade emite o mesmo formato.
> É a fronteira única de fusão, e é o que faz o sistema ser extensível sem acoplar os
> domínios.

> O event store é append-only por contrato. Sem update, sem delete. Num sistema
> clínico, histórico de sinal é evidência.

> Um único schema roda em SQLite no laptop e em PostgreSQL em produção. Trocar é
> trocar uma variável de ambiente.

> E uma assimetria deliberada: tempo real só nos vitais. Vídeo, áudio e prescrições
> são batch.

> Isso não é dívida técnica. Latência é a função do produto nos vitais, porque
> deterioração fisiológica evolui em minutos. Nas outras modalidades, nada muda se a
> análise sai trinta segundos depois — e o custo de inferência é alto. Tornar tudo
> tempo real seria pagar caro por nada.

> Cento e quarenta e cinco testes, rodando offline, sem tocar em rede.

---

## 11. Limites e próximos passos ⏱ 12:05–12:50

`[TELA: seção de limitações do README]`

> E preciso ser honesto sobre o que **não** está pronto. Porque um sistema clínico que
> esconde os próprios limites é pior que um sistema limitado.

> Não há controle de acesso por papel. Qualquer usuário autenticado vê qualquer
> paciente.

> Vídeo roda dentro da requisição, sem fila. Sessão longa pode estourar timeout.

> Custo e consumo de tokens do modelo são invisíveis — falta instrumentação.

`[PAUSA]`

> E a lacuna mais importante: **nenhuma métrica de IA foi medida ainda.**

> Não sei a taxa de erro da transcrição. Não sei a sensibilidade nem a
> especificidade do alerta. Não medi a taxa de aterramento do relatório.

> Então eu não posso afirmar nada sobre desempenho clínico. O que este MVP demonstra
> é arquitetura, explicabilidade e latência medida. Não acurácia.

> Medir isso exige dataset anotado com desfecho. É a fase dois, e é o que separa isto
> de um piloto clínico de verdade.

---

## 12. Fechamento ⏱ 12:50–13:10

`[TELA: dashboard, ou slide final]`

> Resumindo o que eu quis mostrar:

> Detecção determinística e auditável. Modelo de linguagem só onde ele é seguro.
> Latência medida em vez de alegada. E um sistema que prefere recusar a inventar.

`[PAUSA]`

> Obrigado.

---

## Apêndice — perguntas prováveis

**"Por que não um modelo end-to-end treinado?"**
> Não existe dataset clínico rotulado multimodal para isto. E mesmo que existisse, eu
> perderia a explicabilidade evento a evento e a possibilidade de hard-override —
> as duas coisas que tornam o escore defensável à beira do leito.

**"O GPT pode errar o relatório?"**
> Pode. E se errar, ele erra o texto — não a decisão. Escore, banda e disparo são
> determinísticos e não passam por ele. O guardrail ainda remove citação inventada.
> O dano possível é limitado por arquitetura, não por confiança no modelo.

**"Isso funciona com dado real de hospital?"**
> O núcleo de vitais foi construído sobre o formato do eICU, e o NEWS2 parcial existe
> justamente porque dado real vem incompleto. Mas integração com prontuário
> eletrônico, controle de acesso e as métricas de IA são pré-requisitos que ainda não
> estão prontos.

**"Por que os vitais são tempo real e o resto não?"**
> Porque latência só tem valor clínico onde a janela de intervenção é curta.
> Deterioração fisiológica evolui em minutos, então ali latência é a função do
> produto. Uma sessão de fisioterapia analisada trinta segundos depois não muda
> conduta nenhuma, e a inferência de pose é caríssima. Simetria custaria fila,
> workers e backpressure sem ganho clínico.

**"Quanto disso é código seu e quanto é biblioteca?"**
> NEWS2, estatística robusta, biomarcadores acústicos, cinemática, regras de
> prescrição, fusão, política de alerta e o dispatcher são implementação própria. As
> bibliotecas entram na infraestrutura: LangGraph para o grafo, `river` para o ML
> online, MediaPipe para pose, FastAPI e SQLAlchemy para a plataforma.
