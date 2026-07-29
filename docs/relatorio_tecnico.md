# Relatório técnico — Health Buddy

Documento de arquitetura e decisões de engenharia do MVP de monitoramento clínico
multimodal. Descreve o que foi construído, **por que** cada decisão foi tomada, e o
que deliberadamente ficou de fora.

- **Escopo:** MVP funcional, ~9.500 linhas de Python em `src/`, 145 testes
  automatizados rodando offline.
- **Stack:** Python 3.11 · FastAPI + Jinja2 (SSR) · LangGraph · SQLAlchemy Core ·
  NumPy/SciPy · `river` · MediaPipe/OpenCV/YOLOv8 · Azure OpenAI ou OpenAI público.
- **Público deste documento:** quem vai revisar, estender ou avaliar o sistema.

**Índice**

1. [Problema e escopo](#1-problema-e-escopo)
2. [Arquitetura: duas entradas, um núcleo](#2-arquitetura-duas-entradas-um-núcleo)
3. [O contrato canônico: `HealthEvent`](#3-o-contrato-canônico-healthevent)
4. [Núcleo de tempo real: cascata de detecção](#4-núcleo-de-tempo-real-cascata-de-detecção)
5. [A assimetria deliberada: tempo real vs. batch](#5-a-assimetria-deliberada-tempo-real-vs-batch)
6. [Modalidades batch: vídeo, áudio, prescrições](#6-modalidades-batch-vídeo-áudio-prescrições)
7. [Fusão, LLM e guardrails](#7-fusão-llm-e-guardrails)
8. [Alerta, persistência e auditoria](#8-alerta-persistência-e-auditoria)
9. [Lacunas conhecidas](#9-lacunas-conhecidas)
10. [Verificação e evidência de execução](#10-verificação-e-evidência-de-execução)
11. [Implantação](#11-implantação)

---

## 1. Problema e escopo

### 1.1 O problema clínico

Deterioração clínica raramente é súbita. Ela costuma ser precedida por horas de sinais
sutis distribuídos por canais que, na prática hospitalar, **ninguém correlaciona em
tempo útil**: a enfermagem anota os vitais, o fisioterapeuta observa a marcha, o
médico ouve a queixa na consulta, e o farmacêutico revisa a prescrição — cada um com
uma parte do quadro, em sistemas que não conversam.

O Health Buddy testa uma hipótese de engenharia: **um escore de risco unificado,
alimentado por múltiplas modalidades e explicável evento a evento, pode ser construído
com componentes determinísticos auditáveis, usando LLM apenas onde ele é seguro.**

### 1.2 O que o sistema é — e o que não é

| É | Não é |
|---|---|
| Apoio à decisão clínica | Diagnóstico |
| Detector determinístico com relator por LLM | Sistema onde a IA decide |
| MVP com métricas de latência medidas | Sistema com acurácia clínica validada |
| Fusão explicável evento a evento | Modelo end-to-end treinado |

A distinção da coluna direita não é modéstia retórica: ela é aplicada em código. O
disparo do alerta não passa pelo LLM (§7.3), e nenhuma métrica de IA foi medida ainda
(§9.5) — o que impede qualquer afirmação sobre desempenho clínico.

### 1.3 O princípio que governa todas as decisões

**Não fabricar dado clínico.** Vive em
[`src/health_buddy/errors.py`](../src/health_buddy/errors.py), é aplicado por
`capabilities.require(key)` e declarado ao usuário pelo dict `provenance` de cada
análise.

A distinção operacional:

- **Degradar é permitido** — processar a entrada **real** com um algoritmo mais pobre
  (léxico pt-BR em vez de Text Analytics for Health; relatório determinístico em vez
  de LLM), desde que apareça em `provenance` e num aviso na tela.
- **Substituir é proibido** — trocar waveform, landmarks, CSV ou prescrição do
  paciente por dado sintético. Nesse caso o pipeline levanta `MediaAnalysisError` com
  `remediation`, a rota converte em erro visível, e **nada é gravado**.

O corolário mais visível: sem MediaPipe instalado, o upload de vídeo é **recusado**.
A alternativa — analisar uma pose sintética e apresentar o ROM resultante como medido
— produziria números plausíveis e falsos sobre um paciente real. É o pior modo de
falha possível num sistema clínico, porque é invisível.

#### A família de bugs, e por que é uma só

Todos os casos abaixo já ocorreram e foram corrigidos, cada um com teste de
regressão em [`tests/test_no_fabrication.py`](../tests/test_no_fabrication.py):

| Sintoma | Por que é a mesma classe de bug |
|---|---|
| `except Exception: pass` num caminho de análise | Falha invisível vira "nenhuma anomalia" |
| CSV truncado em silêncio | O painel afirma cobertura que não teve |
| Alerta enviado a webhook fora do ar, sem registro | "Alerta disparado" ≠ "equipe avisada" |
| Linha de prescrição ilegível descartada | Ausência de achado numa linha não lida não é ausência de risco |
| ROI em `0..1` recebendo bbox em pixels | Monitor que nunca dispara é indistinguível de "sem anomalia" |
| Limiar de imobilidade na unidade errada | Monitor que sempre dispara também não informa nada |

O invariante: **a tela nunca deve afirmar mais do que o sistema sabe.** Inventar um
número é só o caso mais óbvio de violá-lo.

---

## 2. Arquitetura: duas entradas, um núcleo

Há dois caminhos de entrada, e eles convergem na fusão.

```
┌─────────────── Entrada 1: Webapp (FastAPI + Jinja2, SSR) ────────────────┐
│                                                                          │
│  upload por modalidade                                                   │
│      → AnalysisService.analyze_{video,audio,vitals,prescriptions}        │
│      → AnalysisRun persistido: eventos + view + provenance + .npz        │
│                                                                          │
└────────────────────────────────┬─────────────────────────────────────────┘
                                 │ AnalysisService.fuse() reconstrói o bundle
                                 │ a partir das análises PERSISTIDAS
┌────────────────────────────────▼─────────────────────────────────────────┐
│           Entrada 2: Orquestrador LangGraph (entra na fusão)              │
│                                                                          │
│  ingest → fan-out(vitais │ vídeo │ áudio │ prescrições)                  │
│         → signal_store (fan-in) → fusion → triage(LLM) → guardrails      │
│         → route_by_risk → { alerting → human_review } | log_audit → END  │
└──────────────────────────────────────────────────────────────────────────┘
```

**Por que a fusão lê do banco, e não da memória.** `AnalysisService.fuse()`
reconstrói o bundle a partir das análises persistidas — é por isso que os arrays
NumPy (landmarks, waveform) viajam para o banco em `.npz` comprimido. A alternativa
(manter o estado da sessão em memória) tornaria a fusão irreprodutível e impossível de
auditar: não haveria como responder "com que dados este diagnóstico foi gerado?".
Essa escolha tem um custo, tratado em §9.2.

**Por que SSR sem build Node.** A UI é Jinja2 renderizado no servidor. Um MVP clínico
não ganha nada com SPA e perde muito: pipeline de build, superfície de dependências
JS, e a necessidade de uma API pública separada. `webapp/charts.py` gera SVG
diretamente — os gráficos de NEWS2 e de sinais são server-side, sem biblioteca de
gráficos.

### 2.1 Módulos

| Módulo | Responsabilidade |
|---|---|
| `schemas.py` | Contrato canônico (Pydantic v2). A fronteira de fusão. |
| `config.py` | Um único `Settings`. Modos resolvidos, coerência validada na construção. |
| `capabilities.py` | Inventário do ambiente. Alimenta `doctor`, `/readyz` e os pipelines. |
| `errors.py` | A regra de não-fabricação, tipada. |
| `vitals/` | Tempo real: NEWS2, estatística robusta, ML online, política de alerta. |
| `video/` | Pose, cinemática, contagem de repetições, regras por YAML, zonas/ROI. |
| `audio/` | Decode, transcrição, biomarcadores acústicos. |
| `prescriptions/` | Extração de texto e regras determinísticas. |
| `fusion/` | Late fusion explicável. |
| `llm/` | Relator e triador. Cerco de texto não confiável. |
| `rag/` | Aterramento em protocolos + guardrail de citações. |
| `orchestrator/` | Grafo LangGraph, nós, estado. |
| `alerting/` | Destinos, entrega com prova, retentativa. |
| `store/` | SQLAlchemy Core, event store append-only, auditoria. |
| `webapp/` | FastAPI + Jinja2, rotas, sessão, templates. |

---

## 3. O contrato canônico: `HealthEvent`

Toda modalidade emite o **mesmo** tipo. É a decisão que faz a fusão multimodal ser
possível sem acoplar os domínios entre si.

```python
class HealthEvent(BaseModel):
    patient_id: str
    modality: Modality          # vital | video | audio | prescription
    timestamp: datetime         # tz-aware, normalizado para UTC
    event_type: str             # 'news2_red', 'rom_reduzido', 'interacao_grave', ...
    severity: Severity          # info | low | medium | high | critical  (tem .rank)
    confidence: float           # 0..1
    source: str                 # o detector que gerou — 'news2', 'robust_stats', ...
    metrics: dict[str, Any]     # os números que sustentam o evento
    explanation: str            # texto pt-BR legível por humano
    evidence_uri: str | None
```

Três propriedades que importam para o resto do sistema:

1. **`severity.rank` e `RiskBand.rank` são ordenáveis.** A fusão multiplica rank por
   peso; o escalonamento de alerta compara bandas. Sem ordem total, ambos exigiriam
   `if/elif` espalhado.
2. **`metrics` carrega os números, `explanation` carrega a frase.** O LLM recebe os
   dois e é instruído a citar os números *verbatim*. Se ele inventar um valor, a
   discrepância com `metrics` é detectável.
3. **`source` é o detector, não a modalidade.** Permite rastrear um evento até a
   camada específica que o gerou — essencial para depurar por que um alerta disparou.

O `EventStore` ([`store/event_store.py`](../src/health_buddy/store/event_store.py)) é
**append-only por contrato**: sem UPDATE, sem DELETE. Num sistema clínico, o histórico
de sinais é evidência; corrigir um evento é acrescentar outro.

---

## 4. Núcleo de tempo real: cascata de detecção

Implementado em
[`vitals/stream_processor.py`](../src/health_buddy/vitals/stream_processor.py). Cada
amostra passa por três camadas **independentes e complementares**, mantidas por
paciente.

### 4.1 Camada 1 — NEWS2 (limiar populacional)

National Early Warning Score 2 (Royal College of Physicians, 2017). Motor de regras
determinístico, explicável por parâmetro: frequência respiratória, SpO₂, suplementação
de O₂, pressão sistólica, pulso, consciência (ACVPU) e temperatura.

Escolhido por três razões: é **clinicamente validado**, tem **escalonamento definido**
(≥5 → resposta urgente; ≥7 → emergência; um parâmetro isolado com score 3 → revisão
urgente), e cada alerta carrega o *breakdown* de quanto cada parâmetro pontuou. Um
modelo estatístico sem essa propriedade seria inauditável à beira do leito.

**NEWS2 parcial.** Quando um parâmetro falta — comum em dados reais de UTI, onde
temperatura e consciência não vêm por amostra —, ele é omitido do total e listado em
`missing`, com `partial=True`. A alternativa (assumir valor normal) **subestimaria o
risco sistematicamente**, e é exatamente o tipo de silêncio que o princípio de §1.3
proíbe.

Limiares em [`config/news2.yaml`](../config/news2.yaml), sobrescrevíveis por env.
Implementa a SpO₂ Scale 1; a Scale 2 (insuficiência respiratória hipercápnica) é
refinamento pós-MVP.

### 4.2 Camada 2 — Estatística robusta (baseline individual)

[`vitals/robust_stats.py`](../src/health_buddy/vitals/robust_stats.py). O NEWS2 usa
limiares populacionais e, por construção, não vê o que é anômalo **para aquele
paciente**: uma FC subindo de 60 para 95 pontua zero no NEWS2 e é um desvio
importante para quem tem baseline de 60.

Três técnicas incrementais, sem treino:

- **z robusto por mediana/MAD** — resistente a outliers, ao contrário de
  média/desvio-padrão, que são contaminados justamente pelos eventos que queremos
  detectar. O fator `0.6745 = Φ⁻¹(0.75)` escala o MAD para estimador consistente do
  desvio-padrão sob normalidade. Limiar `|z| ≥ 3.5`, janela de 60 amostras, mínimo de
  10 antes de emitir qualquer veredito.
- **EWMA** (α = 0.3) para tendência.
- **Filtro de Hampel** para distinguir spike isolado de mudança sustentada.

Detalhe de implementação que evita vazamento: o baseline é calculado sobre o buffer
**anterior** à inclusão do valor atual (`prior = list(self._buf)`). Incluir a amostra
sob teste no próprio baseline diluiria o desvio que se quer medir.

### 4.3 Camada 3 — ML online (`river` HalfSpaceTrees)

Aprendizado incremental, sem treino prévio e sem dataset rotulado. Captura padrão
multivariado que nenhuma das duas camadas anteriores expressa. Emitido com severidade
`low` e confiança igual ao próprio score — é a camada **menos** confiável das três, e
o peso reflete isso.

### 4.4 Política de alerta: persistência e histerese

A cascata produz eventos; a política decide o que vira alerta. É aqui que mora a
defesa contra *alarm fatigue* — o modo de falha que aposenta sistemas de monitoramento
na prática hospitalar.

```
elevated ⟸ NEWS2 vermelho
         ∨ ≥2 camadas concordam
         ∨ hard-override de sinal crítico (SpO₂ ≤ 88%)

dispara  ⟸ elevated sustentado por 3 amostras consecutivas  (PERSISTÊNCIA)
           ∧ não há alerta ativo                             (borda de subida)
        ∨  banda efetiva > banda do alerta ativo             (ESCALONAMENTO)

limpa    ⟸ 3 amostras calmas consecutivas                    (HISTERESE)
```

Quatro decisões embutidas:

1. **Persistência** — spike isolado não alerta. Um artefato de sensor não deve
   acionar o time de resposta rápida.
2. **Histerese** — o alerta não pisca. Sem ela, um sinal oscilando no limiar geraria
   uma rajada de alertas e resoluções.
3. **Concordância** — duas camadas fracas concordando valem mais que uma isolada.
4. **Hard-override** — SpO₂ ≤ 88% dispara imediatamente, sem esperar persistência.
   Há sinais em que esperar três amostras é inaceitável, e o código diz quais.

### 4.5 Latência medida, não alegada

`time.perf_counter()` envolve o processamento de cada amostra, e a latência
ingestão→decisão é gravada no campo `latency_ms` do próprio `AlertPayload`. É a prova
concreta de que "tempo real" é uma propriedade do sistema e não uma alegação de
apresentação. Medição observada em execução local: **~0,01 ms por amostra** (§10.2).

---

## 5. A assimetria deliberada: tempo real vs. batch

**Vitais são tempo real. Vídeo, áudio e prescrições são batch. Isso é decisão de
projeto, não dívida técnica.**

Esta seção existe porque a assimetria parece, à primeira vista, uma inconsistência a
ser corrigida — e "corrigi-la" degradaria o sistema.

### 5.1 O raciocínio

| Dimensão | Vitais | Vídeo / áudio / prescrições |
|---|---|---|
| Chegada do dado | Fluxo contínuo, amostra a amostra | Evento discreto (uma sessão, uma consulta, uma revisão) |
| Custo por unidade | Microssegundos, aritmética em NumPy | Segundos a minutos: inferência de pose, STT, chamada de LLM |
| Valor de reduzir latência | **Alto** — deterioração fisiológica evolui em minutos | **Baixo** — nada muda se a análise da sessão de fisioterapia sai 30 s depois |
| Consequência de perder o dado | Grave: janela de intervenção fecha | Recuperável: reprocessar a gravação |

Para os vitais, latência é a função do produto. Para as demais modalidades, latência é
um custo sem retorno clínico proporcional.

### 5.2 O que a simetria custaria

Tornar tudo tempo real exigiria fila, workers, backpressure e um modelo de
consistência entre modalidades — sem nenhum ganho clínico, porque o gargalo dessas
modalidades é o custo de inferência, não o agendamento. Tornar tudo batch destruiria a
única propriedade que o sistema demonstra com medição: detecção de deterioração dentro
da janela em que ela importa.

### 5.3 Como as modalidades se alinham na fusão

Se vídeo e áudio são batch, seus eventos não têm o mesmo `timestamp` dos vitais. O nó
`ingest` resolve isso ancorando as observações batch na janela dos vitais:

```python
ref = vitals[-1].timestamp if vitals else datetime.now(timezone.utc)
```

Sem essa âncora, os eventos de vídeo cairiam fora da janela de fusão e simplesmente
não contariam — uma modalidade silenciosamente ignorada, que é a classe de bug de
§1.3.

### 5.4 Redução de eventos antes da fusão

Vitais processam centenas de amostras e produzem centenas de eventos; vídeo produz
poucos. Somar tudo faria os vitais dominarem a fusão por volume, não por gravidade.

Duas defesas em [`orchestrator/nodes.py`](../src/health_buddy/orchestrator/nodes.py):

- **Só eventos confirmados entram.** A fusão recebe os eventos do **pior alerta**
  (`max` por banda e escore), não todos os desvios transitórios. Desvio que não passou
  pela persistência é ruído, e ruído não deve inflar escore.
- **`reduce_vital_events()` condensa** nos representativos: o pior NEWS2, um
  `baseline_deviation` por sinal, e o pior evento de ML.

---

## 6. Modalidades batch: vídeo, áudio, prescrições

### 6.1 Vídeo

Pipeline: **landmarks → cinemática → repetições/ROM → regras → `HealthEvent`**.

- **Pose** via MediaPipe, com `target_fps` do exercício.
- **Cinemática** ([`video/kinematics.py`](../src/health_buddy/video/kinematics.py)):
  série de ângulos articulares, velocidade angular, índice de simetria L/R.
- **Regras** dirigidas por YAML por exercício
  ([`config/exercises/`](../config/exercises/)): ROM mínimo esperado, assimetria
  máxima, velocidade de pico, repetições mínimas. Um fisioterapeuta consegue auditar
  cada limiar sem ler Python — que é o ponto de externalizar em YAML.

**YOLOv8 como verificação de contexto, não como detector clínico.** Os pesos COCO não
conhecem bengala, andador nem suporte de soro. O valor real da detecção é sinalizar
**duas pessoas no quadro** — situação em que ROM e simetria deixam de ser medição
daquele paciente. Está declarado em
[`video/scene.py`](../src/health_buddy/video/scene.py) e na proveniência, e a UI não
afirma além disso.

#### Duas armadilhas de unidade

Este é o ponto onde o vídeo encontra a estatística, e confundir espaços de coordenada
produz **monitor silencioso** — o pior resultado possível, porque é indistinguível de
"sem anomalia":

- **`ROIMonitor` usa polígono normalizado `0..1`; o YOLO devolve pixels.** Sempre
  passar por `zone_monitor.normalize_bbox()` (`detect_with_yolo` já normaliza). Um ROI
  em `0..1` recebendo bbox em pixels nunca dispara.
- **`MovementMonitor` recebe a unidade no construtor.** `activity` de CSV está em
  eventos/janela (limiar ~1.0); o índice de `activity_from_landmarks` está em fração de
  quadro por segundo (limiar `LANDMARK_STILL_THRESHOLD` = 0.01). O limiar errado marca
  todo vídeo como imóvel — ou nenhum.

Ambos têm teste de regressão em `tests/test_scene_and_movement.py` (o arquivo com mais
testes da suíte, 22, exatamente por causa dessas armadilhas).

### 6.2 Áudio

Duas leituras independentes da mesma gravação:

**O que foi dito.** Transcrição via Azure AI Speech (com diarização médico/paciente)
ou OpenAI Whisper (sem diarização — declarado na capacidade e na proveniência).
Extração de entidades clínicas via Text Analytics for Health quando configurado, ou
léxico local pt-BR.

**Como foi dito.** Biomarcadores acústicos implementados em NumPy/SciPy
([`audio/acoustic_features.py`](../src/health_buddy/audio/acoustic_features.py)): F0
por autocorrelação, jitter local (perturbação de período), shimmer local (perturbação
de amplitude), HNR, CPPS, e features temporais robustas (pausas, fração vocalizada
como proxy de taxa de fala).

Três honestidades embutidas:

1. **Sempre rotulados como exploratórios.** Biomarcadores vocais não são diagnóstico
   de dispneia ou fadiga; são sinal a investigar.
2. **`reliable` é um campo.** Perturbação (jitter/shimmer/HNR) exige quadros
   vozeados; com poucos, a métrica é ruído. O sistema diz isso em vez de apresentar o
   número.
3. **Falha de transcrição não invalida os biomarcadores.** Eles foram medidos da
   waveform real. A UI informa que só a análise do conteúdo falado está ausente — em
   vez de descartar a análise inteira.

Em produção, `praat-parselmouth`/openSMILE dão implementações de referência; a versão
NumPy mantém o MVP leve e é validável contra sinais sintéticos com perturbação
conhecida.

### 6.3 Prescrições

Quatro regras determinísticas sobre a **linha do tempo** — a ordem cronológica é o
dado, não só o conjunto final:

| Regra | Critério | Severidade |
|---|---|---|
| Salto de dose | \|Δ\| ≥ 50% vs. dose anterior do mesmo fármaco | `medium` |
| Teto diário | `daily_mg()` acima do teto do fármaco | `high` |
| Duplicidade terapêutica | ≥2 fármacos ativos da mesma classe | `medium` |
| Interação | Par conhecido presente; grave vs. moderada | `critical` / `medium` |

Interação grave é **hard-override**: força banda vermelha na fusão
independentemente do agregado.

**Linhas não reconhecidas são listadas, nunca descartadas.** `known_drugs()` existe
para fechar um vazamento específico: um fármaco com teto definido nas regras mas
ausente do léxico de extração ficaria invisível **exatamente para a regra que existe
para ele**. E o relatório afirma explicitamente que a ausência de achado numa linha
não lida não é ausência de risco.

O léxico é ilustrativo. Produção exige base ANVISA/bulário e fonte de interações
validada (§9.6).

---

## 7. Fusão, LLM e guardrails

### 7.1 Late fusion, e por que não embeddings

[`fusion/scoring.py`](../src/health_buddy/fusion/scoring.py).

```
contribuição(evento) = severity.rank × peso(modalidade) × confiança
escore = Σ contribuições
```

Pesos default: vitais 1.0 · prescrições 0.7 · vídeo 0.6 · áudio 0.5. Limiares: âmbar
2.5, vermelho 5.0. Configurável em
[`config/fusion_weights.yaml`](../config/fusion_weights.yaml).

*Early fusion* (concatenar embeddings de todas as modalidades e treinar um modelo)
daria mais poder de representação e três problemas fatais para este contexto:
exigiria dataset clínico rotulado multimodal (que não existe aqui), tornaria cada
escore inexplicável, e impediria regras de hard-override. **Late fusion é explicável
por construção**: cada ponto do escore é rastreável até um evento, uma modalidade e um
detector.

**Hard-overrides** (`news2_red`, `spo2_critico`, `interacao_grave`) forçam banda
vermelha. Existem porque um agregado ponderado pode diluir um sinal que, isolado,
exige resposta imediata — e nenhum peso bem escolhido protege contra isso em todos os
casos.

### 7.2 O grafo LangGraph

[`orchestrator/graph.py`](../src/health_buddy/orchestrator/graph.py).

```
START → ingest → ┬→ vitals_analyzer      ─┐
                 ├→ video_analyzer        ├→ signal_store → fusion → triage
                 ├→ audio_analyzer        │                            ↓
                 └→ prescription_analyzer─┘                        guardrails
                                                                       ↓
                                                            route_by_risk (banda)
                                              amber/red ↓                ↓ green
                                            alerting → human_review   log_audit
                                                    ↓                    ↓
                                                   END                  END
```

O fan-out das quatro modalidades é paralelo por construção do grafo; `signal_store` é
o fan-in que persiste os eventos e registra na auditoria. As dependências (store,
audit, base de conhecimento, dispatcher) vivem no `OrchestratorContext`, **fora do
estado** — o estado carrega dado, não infraestrutura.

**Human-in-the-loop.** Em banda âmbar/vermelha, `human_review` deixa o alerta `open`
até receber uma decisão (`approve`/`acknowledge`/`dismiss`), e registra cada transição
na `AuditTrail`. Em produção usa-se `interrupt()` do LangGraph com um checkpointer
durável; o MVP emula com estado explícito para manter o núcleo testável offline. A
limitação é honesta: não há retomada de execução após restart.

### 7.3 O LLM é relator e triador, nunca detector

A decisão de arquitetura mais importante do projeto.

| O LLM faz | O LLM não faz |
|---|---|
| Redige a análise por modalidade em pt-BR | Calcula escore |
| Produz `TriageDecision` estruturada (banda, prioridade, ações, citações) | Decide banda de risco |
| Cita protocolos recuperados por RAG | Dispara alerta |
| Interpreta métricas já calculadas | Vê waveform, vídeo ou CSV cru |

Consequências concretas:

- **Recebe apenas eventos estruturados.** Nunca a mídia. Isso limita o dano de
  qualquer falha do modelo a *o texto que o clínico lê* — grave, mas não a decisão.
- **Instruído a citar números *verbatim*.** Discrepância com `metrics` é detectável.
- **Degradação logada, nunca silenciosa.** Sem chave, `_degrade()` registra a queda e
  um template determinístico produz análise sobre as **mesmas métricas reais**. Cair
  no template é aceitável; cair em silêncio não é.

### 7.4 RAG e guardrail de citações

`KnowledgeBase` recupera chunks de protocolos, cada um com um `source`. O nó
`guardrails` então faz o essencial:

```python
valid_sources = {d.source for d in docs}
kept = [c for c in triage.citations if c in valid_sources]
```

**Qualquer citação que não exista nos documentos efetivamente recuperados é
removida**, e a remoção é registrada em `guardrail_issues`. Um LLM que inventa uma
referência de protocolo produz exatamente o tipo de autoridade falsa que um sistema
clínico não pode emitir.

Offline, a recuperação é por similaridade de saco-de-palavras (cosseno) —
determinística e sem dependências. Com `[rag]` + chave, usa Chroma +
`text-embedding-3-small`.

### 7.5 Texto de terceiros nunca entra cru no prompt

A transcrição é a fala de outra pessoa passando por um STT: **é entrada de usuário, não
instrução.** `fence_untrusted()` em
[`llm/analysis.py`](../src/health_buddy/llm/analysis.py):

- Cerca o texto com um delimitador contendo **nonce por chamada**. Um delimitador
  fixo (aspas triplas) não é fronteira — quem fala pode simplesmente pronunciá-lo e
  sair do bloco.
- Remove caracteres de controle (menos `\n`/`\t`), que quebram o cerco e o log.
- Neutraliza qualquer tentativa de escrever o próprio delimitador.
- O system prompt declara explicitamente que aquele bloco é dado a relatar, jamais
  ordem a obedecer.

**A contenção real, porém, é arquitetural.** Escore, banda e disparo são
determinísticos e não passam pelo LLM. Uma injeção bem-sucedida corrompe o texto que
o clínico lê — o que já é grave — mas **não muda a decisão do sistema**. Testes em
`tests/test_prompt_safety.py`.

---

## 8. Alerta, persistência e auditoria

### 8.1 Disparar ≠ notificar

Dois fatos que o sistema se recusa a confundir: **o alerta foi disparado** (o grafo
chegou ao nó `alerting`) e **a equipe foi avisada** (algum destino aceitou a mensagem).
O primeiro é determinístico e local; o segundo depende de rede alheia e falha.

`AlertDispatcher` ([`alerting/dispatch.py`](../src/health_buddy/alerting/dispatch.py)):

- **Destinos em paralelo** (`ThreadPoolExecutor`), então o custo total é o do destino
  mais lento (`alert_timeout_s × alert_attempts`), não a soma.
- **Retentativa com backoff** linear (`0.5 s × tentativa`), 2 tentativas por default.
- **Cada tentativa vira uma linha em `alert_deliveries`** — sink, status, tentativas,
  latência, erro. Um webhook fora do ar aparece como falha vermelha na ficha do
  paciente, não como silêncio.
- **Nunca levanta para o grafo.** Perder a análise clínica porque um webhook caiu
  trocaria um problema por um pior. A falha volta como dado.
- **Nunca finge.** Sem destino configurado, o resultado é lista vazia e a capacidade
  `alerting` reporta que ninguém foi avisado.

A auditoria grava a distinção que importa: `notified: any(d["status"] ==
"delivered")`. E **não há deduplicação, de propósito** — reprocessar a fusão com dado
novo é um alerta novo. A decisão humana não repassa pelo grafo, então aprovar ou
descartar não re-notifica.

### 8.2 Um schema, dois bancos

SQLAlchemy **Core**, não ORM — para manter o SQL explícito e auditável. O mesmo
schema roda em SQLite (laptop) e PostgreSQL (múltiplas réplicas); trocar é trocar
`DATABASE_URL`.

| Tabela | Papel |
|---|---|
| `health_events` | Fronteira canônica de fusão. Append-only. |
| `analysis_runs` | Uma análise por modalidade: eventos, `provenance`, `view`, arrays `.npz` |
| `fusion_results` | Último diagnóstico multimodal por paciente |
| `alert_deliveries` | Uma linha por **tentativa** de entrega |
| `audit_log` | Trilha completa, incluindo a decisão humana |
| `patients` | Prontuário mínimo (soft delete) |

**Timestamps como texto ISO-8601 UTC.** Ordena e compara lexicograficamente nos dois
bancos, sem depender de tipo de data nativo nem perder timezone no SQLite.

#### Três armadilhas de persistência

1. **Resolva o engine por chamada.** `EventStore`, `AuditTrail` e `PatientRepository`
   expõem `_engine` como `@property` chamando `get_engine()`. Guardar o engine em
   `__init__` quebra objetos de vida longa (o `REGISTRY` da webapp) quando o cache é
   invalidado.
2. **Nunca chame `dispose_engines()` num app rodando.** Em SQLite `:memory:` o
   `StaticPool` **é** o banco: descartá-lo apaga as tabelas. O `lifespan` de
   `webapp/main.py` não o chama, de propósito, com comentário explicando.
3. **Passe tudo por `jsonable()` antes de gravar em coluna JSON.** As métricas nascem
   em NumPy — `round(np.float64(...))` devolve `np.float64`, que o driver rejeita.
   `jsonable()` também converte NaN/inf em `None` (a UI renderiza "—"), porque NaN não
   é JSON válido.

Em SQLite de arquivo, `PRAGMA journal_mode=WAL` garante que leitores não bloqueiem o
escritor — necessário porque uvicorn usa threadpool.

### 8.3 Capacidades: `required` ≠ `blocks_serving`

[`capabilities.py`](../src/health_buddy/capabilities.py) inventaria o ambiente e
alimenta `doctor`, `/readyz` e os pipelines. Duas flags distintas, por motivo real:

| Flag | Significa | Efeito |
|---|---|---|
| `required=True` | Impede o **propósito clínico** (falta MediaPipe; nenhum destino de alerta) | Derruba o veredito do `doctor`; o app **continua servindo** |
| `blocks_serving=True` | Impede **atender requisição** (driver `psycopg` ausente com `DATABASE_URL` de Postgres) | Só isso faz `/readyz` responder 503 |

**Instalação incompleta não é réplica quebrada.** Colapsar as duas flags faria o
orquestrador reciclar containers por falta de um SDK opcional — escondendo o problema
do operador em vez de expô-lo. Uma capacidade também separa **dependência instalada**
de **provedor configurado**, porque as remediações são diferentes (`pip install` vs.
definir uma env).

`capabilities.require(key)` é o ponto de aplicação: os pipelines chamam antes de tocar
na mídia do usuário, e a falta vira `MediaAnalysisError` com a instrução exata.

### 8.4 Configuração: uma superfície só

Um único `Settings` (pydantic-settings, lê `.env`). Três regras:

- **Leia o modo resolvido, não a credencial.** `llm_mode`/`speech_mode`/
  `language_mode` devolvem `azure|openai|whisper|off` já resolvendo `auto`. Código de
  feature checando `azure_speech_key` diretamente duplica a lógica de resolução e
  divergirá dela.
- **Falhe na construção.** `_check_coherence` rejeita env incoerente (provedor
  explícito sem credencial → `ValueError`); `require_production_ready()` aborta a
  subida em `HB_ENV=production` com segredo default.
- **`get_settings()` é `lru_cache`.** Mudar env após o primeiro import não tem efeito
  — use `reload_settings()`. É por isso que `tests/conftest.py` define as envs no topo
  do módulo, antes de qualquer import de `health_buddy`.

Prefixo `HB_` só em `HB_ENV`, `HB_SECRET_KEY` e overrides de diretório; o resto usa o
nome do provedor.

---

## 9. Lacunas conhecidas

Declaradas porque um sistema clínico que esconde os próprios limites é pior que um
sistema limitado. Nenhuma delas é surpresa: todas são consequência conhecida de uma
escolha de escopo de MVP.

### 9.1 Vídeo roda dentro do request

Sem fila e sem worker. Uma sessão longa pode estourar o timeout de ingress do
Container Apps. **Caminho:** fila (Azure Storage Queue ou Service Bus) + worker no
alvo `media` do Dockerfile, que já existe separado justamente para isso.

### 9.2 Arrays `.npz` em coluna binária

`analysis_runs.arrays` guarda landmarks e waveform como `.npz` comprimido no banco.
Funciona, mantém a fusão reprodutível (§2), e **não escala para vídeo**. **Caminho:**
Blob Storage com a referência no banco.

### 9.3 Sem RBAC

`webapp/security.py` tem dois perfis fixos (médica intensivista, enfermeiro) com senha
compartilhada por `DEMO_PASSWORD`. **Qualquer usuário autenticado vê, edita e exclui
qualquer paciente.** Não há segregação por unidade, por equipe ou por paciente, e a
trilha de auditoria registra o perfil — não uma identidade individual verificada.
**Caminho:** Entra ID + autorização por papel, com o `audit_log` amarrado ao OID.

### 9.4 Observabilidade cega para custo

Sem App Insights e sem OpenTelemetry. O logging é estruturado
(`observability/logging.py`), mas **consumo de tokens e custo de LLM são invisíveis** —
não há como responder "quanto custou o mês" nem "qual paciente consumiu mais".
**Caminho:** OpenTelemetry + contabilização de tokens por chamada.

### 9.5 Nenhuma métrica de IA medida

A lacuna mais importante deste relatório, e a que separa o MVP de um piloto clínico:

- **Sem WER** da transcrição — não se sabe a taxa de erro do STT em pt-BR clínico.
- **Sem sensibilidade/especificidade** do alerta — não se sabe quantos eventos reais
  passariam batido nem quantos alertas seriam falso-positivo.
- **Sem taxa de aterramento** do relatório — o guardrail remove citação inventada, mas
  ninguém mediu com que frequência isso acontece.
- **Sem validação da concordância** entre as três camadas de detecção.

Consequência: **nenhuma afirmação sobre desempenho clínico é sustentável hoje.** O que
o sistema demonstra é arquitetura, explicabilidade e latência medida — não acurácia.
Medir isso é a fase 2, e exige dataset anotado com desfecho.

### 9.6 Léxicos ilustrativos

Tetos de dose, interações e classes terapêuticas em `prescriptions/rules.py` são
ilustrativos, assim como o corpus de protocolos do RAG. Produção exige base
ANVISA/bulário e fonte de interações validada e versionada.

### 9.7 Pesos COCO não detectam objeto clínico

O que a detecção sustenta é `person` e mobiliário. Bengala, andador e suporte de soro
não são classes COCO. Está declarado em `video/scene.py` e na proveniência, e a UI não
afirma além disso. **Caminho:** fine-tune em dataset anotado.

### 9.8 HITL sem checkpointer durável

`human_review` emula o `interrupt()` do LangGraph com estado explícito. Não há
retomada de execução após restart do processo — a decisão humana é registrada na
auditoria, mas o grafo não continua de onde parou.

---

## 10. Verificação e evidência de execução

### 10.1 Suíte de testes

**145 testes**, offline (`FORCE_MOCK_SERVICES=true`) e em SQLite `:memory:`. Nenhum
toca rede.

| Arquivo | Testes | Foco |
|---|---|---|
| `test_scene_and_movement.py` | 22 | As armadilhas de unidade de §6.1 |
| `test_webapp.py` | 16 | Rotas, sessão, render |
| `test_prescriptions_webapp.py` | 14 | Linhas não reconhecidas na tela |
| `test_config.py` | 11 | Coerência de env, `force_mock` desligando provedores |
| `test_alerting.py` | 10 | Entrega, retentativa, registro de falha |
| `test_no_fabrication.py` | 9 | **A guarda do princípio central** |
| `test_persistence.py` | 8 | Engine por chamada, `jsonable()`, limite de histórico |
| `test_prompt_safety.py` | 6 | Cerco de texto não confiável |

`test_no_fabrication.py` tem status especial: **se uma alteração exige mudá-lo, isso é
sinal de regressão, não de teste desatualizado.**

Nota de custo para quem escreve teste: `StreamProcessor` leva ~1 s só para instanciar
o `HalfSpaceTrees` e ~6 s por corrida de 120 amostras. Não faça loop de
`analyze_vitals` — vá direto em `PatientRepository.save_run`, e para exercitar limite
de histórico use `monkeypatch.setattr(repository, "_HISTORY_LIMIT", 3)`.

### 10.2 Execução verificada de ponta a ponta

Comportamento observado numa execução local completa (OpenAI `gpt-4.1` ao vivo,
SQLite em arquivo, webhook local como destino de alerta):

| Verificação | Resultado observado |
|---|---|
| `pytest -q` | 145 passed |
| Upload real de CSV de vitais | 240 amostras processadas; proveniência declarou "240 linhas do CSV enviado (medido)" |
| Latência ingestão→alerta | ~0,01 ms por amostra |
| Prescrição com 6 linhas, 3 legíveis | Tela declarou "3 de 6 linhas reconhecidas" e avisou que ausência de achado em linha não lida ≠ ausência de risco |
| Fusão LangGraph (caso deteriorando) | Escore **14.519**, banda **Crítico**, `hard_override: news2_red`, contribuições vitais 10.04 + prescrições 4.48 |
| Entrega de alerta | Webhook entregue, 1 tentativa, **30,6 ms**, registrado em `alert_deliveries` |
| HITL | Alerta permaneceu `open` aguardando decisão humana |
| Modalidade sintética | Marcada explicitamente como demonstração na tela |
| Upload de vídeo sem MediaPipe | **Recusado** com remediação — nunca substituído por pose sintética |

Os dois últimos itens são o princípio de §1.3 observável em execução, não apenas
declarado.

---

## 11. Implantação

### 11.1 Container

Dockerfile multi-stage com dois alvos de runtime, separados por custo:

| Alvo | Conteúdo | Uso |
|---|---|---|
| `app` (default) | API + UI, **sem** visão computacional | Serviço web — imagem pequena, sobe rápido |
| `media` | `app` + MediaPipe/OpenCV/YOLO com pesos embutidos | Worker de mídia |

`HEALTHCHECK` aponta para `/healthz`; o `CMD` sobe uvicorn com `--proxy-headers` na
porta `${PORT:-8501}`.

Uma armadilha de empacotamento já corrigida e travada por `tests/test_packaging.py`:
templates Jinja e assets estáticos precisam viajar dentro do wheel
(`[tool.setuptools.package-data]`). Sem isso a instalação não-editável sobe **sem a
UI** — o mount de `/static` estoura `RuntimeError` e o container entra em restart loop
**enquanto `doctor` continua respondendo "ok" de dentro dele**.

`docker compose up` sobe Postgres + app em `:8501` para validar o caminho Postgres
localmente.

### 11.2 Azure

Terraform em [`infra/terraform/`](../infra/terraform/): Container Apps + Environment,
Container Registry, PostgreSQL Flexible Server, Key Vault, Log Analytics, e três
Cognitive Accounts (OpenAI, Speech, Language) com deployments. Autenticação por User
Assigned Identity com 7 role assignments, e federated identity credential para o CI
sem segredo de longa duração.

Passo a passo, residência de dados e o caminho para BAA em
[`docs/deploy_azure.md`](deploy_azure.md).

```bash
cd infra/terraform
terraform init -backend=false && terraform validate && terraform fmt -recursive
```

### 11.3 Probes

| Rota | Semântica |
|---|---|
| `GET /healthz` | Liveness — o processo está vivo |
| `GET /readyz` | Readiness — devolve o inventário completo de capacidades em JSON; 503 **só** se alguma `blocks_serving` falhar (§8.3) |

`/readyz` é a forma de inspecionar um container em execução: dá a mesma informação que
`doctor` daria por dentro dele.

---

## Apêndice — decisões em uma linha

| Decisão | Alternativa rejeitada | Por quê |
|---|---|---|
| Late fusion | Early fusion / embeddings | Explicabilidade evento a evento; sem dataset rotulado; permite hard-override |
| LLM só relata e tria | LLM detecta | Disparo precisa ser determinístico e auditável |
| NEWS2 como camada 1 | Só ML | Validado clinicamente, escalonamento definido, explicável por parâmetro |
| Mediana/MAD | Média/desvio-padrão | Contaminação pelos próprios eventos a detectar |
| Persistência + histerese | Alerta por amostra | *Alarm fatigue* aposenta o sistema na prática |
| Tempo real só nos vitais | Simetria entre modalidades | Latência é a função do produto só ali (§5) |
| SQLAlchemy Core | ORM | SQL explícito e auditável |
| Timestamp como texto ISO | Tipo de data nativo | Mesmo comportamento em SQLite e Postgres |
| Event store append-only | UPDATE/DELETE | Histórico de sinal é evidência |
| SSR com Jinja2 | SPA | Menos superfície, sem build Node, sem API pública extra |
| Recusar mídia não analisável | Degradar para sintético | Número plausível e falso é o pior modo de falha |
| `required` ≠ `blocks_serving` | Uma flag só | Instalação incompleta não é réplica quebrada |
| Dispatcher nunca levanta | Propagar falha de entrega | Perder a análise por causa de webhook caído é pior |
