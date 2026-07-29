# Relatório Técnico — Health Buddy (Monitoramento Clínico Multimodal)

> **Apoio à decisão clínica — não é diagnóstico.** Os dados de demonstração são
> **sintéticos/públicos desidentificados**. Nenhum PHI real foi utilizado.

## 0. Invariante de integridade

Antes de qualquer detalhe de modelo, a propriedade que governa o sistema:

> **Mídia enviada por um clínico é analisada de verdade ou recusada com instrução.
> Nunca é substituída por dado sintético.**

A distinção operacional está em `src/health_buddy/errors.py`:

| Tipo de fallback | Permitido? | Exemplo |
|---|---|---|
| Processar a entrada **real** com algoritmo mais pobre | ✅ sim, **declarado** | léxico pt-BR em vez de TA4H; relatório determinístico em vez de LLM |
| Substituir a entrada real por sinal sintético | ❌ nunca | gerar voz e medir jitter dela; gerar pose e reportar ROM |
| Dado sintético pedido explicitamente ("analisar exemplo") | ✅ sim, **rotulado** | badge `Dados sintéticos` na tela + `demo=True` no registro |

Cada análise gravada carrega um dicionário `provenance` — origem do sinal, motor de
transcrição, provedor de NLP, redator da narrativa — exibido na interface e registrado
na trilha de auditoria. `tests/test_no_fabrication.py` trava esse contrato.

**A invariante é mais ampla do que "não inventar número".** O que ela proíbe é a tela
afirmar mais do que o sistema sabe. Cinco variantes da mesma falha, todas encontradas
neste código e corrigidas com teste de regressão:

| Sintoma | Por que é a mesma classe de problema |
|---|---|
| `except Exception: pass` num caminho de análise | Falha invisível é lida como "nenhuma anomalia" |
| CSV truncado em silêncio no limite de linhas | O painel afirma cobertura que não teve |
| Alerta enviado a um webhook fora do ar, sem registro | "Alerta disparado" ≠ "equipe avisada" |
| Linha de prescrição ilegível descartada em silêncio | Ausência de achado numa linha não lida não é ausência de risco |
| Monitor com unidade errada (ROI em pixels; limiar de imobilidade na escala do sensor) | Detector que nunca dispara — ou que sempre dispara — não informa nada |

## 1. Objetivo e escopo

Monitorar pacientes de forma contínua a partir de dados **multimodais** — sinais vitais,
vídeo de fisioterapia, áudio de consulta e prescrições — para **detecção precoce de
risco**, com **fusão multimodal**, **detecção de anomalias** e **alertas** para a equipe.

Decisão central de arquitetura (assimétrica): o **tempo real** vive apenas no domínio de
**sinais vitais** (streaming barato + mensurável); **vídeo e áudio são batch**. Isso
cumpre o requisito de monitoramento contínuo de forma honesta, sem GPU nem streaming de
mídia, e mantém o LLM fora do caminho crítico do alerta.

## 2. Fluxo multimodal

```
Fontes (sintéticas/públicas)
  ├─ vitais (eICU-like)  ─▶ replayer ─▶ fila (Ingestor) ─▶ StreamProcessor
  │                                        ├─ NEWS2 (regras)
  │                                        ├─ estatística robusta (MAD/EWMA/Hampel)
  │                                        └─ HalfSpaceTrees (river)   ─▶ alerta (persistência+histerese)
  ├─ vídeo (pose)        ─▶ cinemática ─▶ ROM/repetições/simetria ─▶ regras YAML
  │                      ├─ YOLOv8 (cena) ─▶ contagem de sujeitos ─▶ INVALIDA a medição
  │                      └─ índice de atividade ─▶ MovementMonitor (imobilidade/agitação)
  ├─ áudio (voz)         ─▶ Azure STT + biomarcadores acústicos
  └─ prescrições (texto) ─▶ regras + Text Analytics for Health

   Todos emitem HealthEvent ─▶ [ Event Store SQLite | PostgreSQL ]  (fronteira única de fusão)

Orquestração LangGraph:
  ingest ─▶ (fan-out) vitals | video | audio | prescription ─▶ (fan-in) signal_store
        ─▶ late fusion (pesos YAML + hard-override) ─▶ PatientRiskScore
        ─▶ GPT triagem/relatório (structured output + RAG) ─▶ guardrails de citação
        ─▶ route_by_risk ─▶ { alerting ─▶ dispatcher (webhook/e-mail, com registro
                              em alert_deliveries) ─▶ human_review (interrupt) } | log_audit
```

O contrato canônico `HealthEvent` (Pydantic v2) `{patient_id, modality, timestamp,
event_type, severity, confidence, source, metrics, explanation, evidence_uri}` é o que
atravessa todas as fronteiras. É também o `response_format` estruturado do GPT.

## 3. Modelos e técnicas por tipo de dado

### 3.1 Sinais vitais (núcleo de tempo real)
- **NEWS2** (National Early Warning Score 2, RCP UK): motor de regras determinístico,
  explicável por parâmetro, com escalonamento validado (agregado ≥5 → amarelo; ≥7 →
  vermelho; qualquer parâmetro isolado = 3 → revisão urgente). Implementa **NEWS2 parcial**
  com LOCF quando faltam parâmetros (o eICU não traz AVPU/temperatura por amostra).
- **Estatística robusta**: z-score por mediana/MAD (resistente a outliers), EWMA (tendência)
  e filtro de Hampel (spikes) — captura desvios do **baseline individual** do paciente.
- **HalfSpaceTrees** (`river`): score de anomalia one-class online (0–1), complementar.
- **Política de alerta**: escala apenas quando NEWS2 vermelho, **≥2 camadas concordam** ou
  há **hard-override** (SpO₂ crítica), com **persistência** (anomalia sustentada, não spike)
  e **histerese** — as defesas centrais contra *alarm fatigue*.

### 3.2 Vídeo (fisioterapia, batch)
- **Estimação de pose**: **MediaPipe Pose Landmarker** (Apache-2.0, 33 landmarks 3D, CPU).
  Substitui o OpenPose (ver §5).
- **Cinemática** (NumPy/SciPy): ângulos articulares, velocidade angular, índice de simetria
  L/R, suavização Savitzky-Golay.
- **Repetições/ROM**: `scipy.signal.find_peaks` sobre a série do ângulo-alvo.
- **Regras de desvio** (YAML por exercício): ROM reduzido, assimetria, velocidade angular
  anômala (tremor/compensação), repetições insuficientes.
- **Zona crítica** (substituto do vídeo cirúrgico): geometria pura (`ROIMonitor`) +
  YOLOv8 opcional (ver §5).

### 3.3 Áudio (consulta, batch)
- **Transcrição**: **Azure AI Speech** (pt-BR + diarização) atrás de adapter mockável, com
  etapa explícita de atribuição de papel médico/paciente.
- **Biomarcadores acústicos** (NumPy/SciPy, determinísticos): F0 (autocorrelação), jitter,
  shimmer, HNR (harmonicidade), **CPPS** (cepstral peak prominence), RMS, fração vocalizada
  e pausas.
- **NLP clínico**: **Text Analytics for Health** (entidades/medicações) + sentimento, com
  fallback por léxico pt-BR.

### 3.4 Prescrições (texto, batch)
- Regras determinísticas: salto abrupto de dose (Δ%), duplicidade terapêutica, dose acima do
  teto, **interações medicamentosas** (interação grave = hard-override).
- Extração de medicação via Text Analytics for Health, ou léxico local pt-BR unido ao
  vocabulário que o motor de regras conhece (`prescriptions/rules.known_drugs()`) — sem
  essa união, um fármaco com teto definido ficaria invisível para a regra que existe
  para ele.
- A **ordem das linhas é a ordem temporal**; um prefixo de data (`2026-07-01 furosemida
  40mg 1x/dia`) é reconhecido e usado para ordenar. É o que dá sentido a "evolução".
- **O que não foi entendido é reportado.** `ParsedPrescriptions.unparsed` e `.notes` sobem
  para a tela: linha ilegível fica fora da análise e é listada, porque ausência de achado
  numa linha não lida não é ausência de risco. Dose em mL sem concentração **não** é
  convertida em massa por chute — o fármaco segue contando para duplicidade e interação.

### 3.4b Movimentação e cena (vídeo, batch)
- **Padrões de movimentação** (`vitals/movement.py`) reusam o baseline robusto dos vitais
  sobre duas fontes medidas: a coluna `activity` do CSV (sensor de leito/actigrafia) e o
  **índice de atividade derivado dos landmarks reais** — deslocamento médio dos pontos
  visíveis, em fração de quadro por segundo. Landmark de baixa visibilidade entra com peso
  zero: ponto que o MediaPipe não viu não é ponto que ficou parado.
- **Unidade é parte do contrato.** O limiar de imobilidade vive em escalas diferentes nas
  duas fontes; o construtor exige a unidade. O default histórico (1.0, pensado para
  contagem de eventos) marcaria *todo* vídeo como imóvel.
- **Detecção de objetos** (`video/scene.py`, YOLOv8 sobre quadros amostrados) serve
  sobretudo para **invalidar a medição**: o MediaPipe acompanha um único sujeito em
  silêncio, então duas pessoas no quadro tornam ROM e simetria suspeitos, e a tela diz
  isso em vez de exibir um número plausível. Bbox é normalizada antes do `ROIMonitor` —
  pixels contra polígono `0..1` produziriam um monitor que nunca dispara.
- **Limite declarado**: pesos COCO não detectam objeto clínico (bengala, andador, suporte
  de soro). O que se afirma é `person` e mobiliário; o caminho é fine-tune com dataset
  anotado. Sem `ultralytics`, a checagem de cena não roda e a pose segue válida, com aviso.

### 3.5 Fusão + LLM
- **Late fusion** (`fusion/scoring.py`): contribuição de cada evento = `severity.rank ×
  peso(modalidade) × confiança`, com hard-override para sinais críticos. Explicável e
  rastreável — escolhido sobre early fusion por embeddings.
- **LLM** (família GPT-4.1, structured output): triagem e relatório em pt-BR, aterrados
  por **RAG** (protocolos NEWS2/sepse/etc.). Recebe **só eventos estruturados**; nunca
  calcula o score nem dispara o alerta. Um **guardrail** rejeita citações que não existam
  no contexto recuperado. Sem provedor, um **fallback determinístico** produz a mesma
  estrutura sobre as mesmas métricas reais — o sistema nunca depende do LLM para funcionar.
- **Provedor** resolvido por configuração (`llm/client.py`): **Azure OpenAI** (recomendado
  para dado de saúde — BAA e residência de dados), autenticado por chave ou por **Managed
  Identity** (`DefaultAzureCredential` + escopo `cognitiveservices`), ou OpenAI pública
  como atalho de desenvolvimento. O cliente é memoizado por processo.
- **Texto de terceiros não entra cru no prompt.** A transcrição é fala de outra pessoa
  passando por um STT — entrada de usuário. `llm/analysis.fence_untrusted()` a cerca com
  um nonce por chamada (delimitador fixo não é fronteira: quem fala pode pronunciá-lo),
  remove caracteres de controle e o system declara que o bloco é dado, jamais instrução.
  A contenção principal, porém, é **arquitetural**: escore, banda e disparo do alerta são
  determinísticos e não passam pelo LLM, então uma injeção bem-sucedida corromperia o
  texto que o clínico lê — já grave — sem mudar a decisão do sistema.

### 3.6 Alerta à equipe médica
Disparar o alerta e **avisar alguém** são fatos diferentes, e o segundo depende de rede
alheia. `alerting/factory.build_sinks()` monta os destinos da configuração (`ALERT_*`) e
`alerting/dispatch.AlertDispatcher` entrega com timeout, retentativa e registro de cada
tentativa na tabela `alert_deliveries` — que sobe até a ficha do paciente como
`✅ notificação entregue via webhook` ou a falha com o erro.

Três garantias: o dispatcher **nunca levanta** para o grafo (perder a análise clínica
porque um webhook caiu troca um problema por um pior); os destinos são tentados em
paralelo, então o custo é o do mais lento, não a soma; e **sem destino configurado a
capacidade `alerting` é reportada como erro** — o sistema detecta, audita, mostra na tela
e não notifica ninguém, o que precisa ser visível e não silencioso.

## 4. Resultados e exemplos de anomalias detectadas

Execução de referência (100% sintética, reproduzível, `python -m health_buddy.cli demo`):

**Núcleo de tempo real** (coorte de 3 pacientes de UTI, 360 amostras):
- Apenas **UTI-001** (deteriorando) alertou; UTI-002/003 (estáveis) não geraram alerta.
- NEWS2 escalou até **13** (banda vermelha); alerta **`open` (amarelo, aviso precoce) →
  `escalated` (vermelho)**.
- **Latência ingestão→alerta**: mediana **~0,2 ms**, p95 **~1,9 ms** (o 1º evento sofre
  warm-up de import). Prova concreta e mensurável do "tempo real".

**Caso multimodal** (UTI-001, `HealthBuddyOrchestrator`):
- **Vídeo**: agachamento com **ROM do joelho = 43°** (esperado ≥ 70°) na repetição 6.
- **Áudio**: **jitter 0,78%** (vs 0,26% normal), **HNR 3,2 dB** (vs 6,1), **CPPS 1,08**
  (vs 1,7), **pausas 27%** do tempo; termo crítico "falta de ar" na fala do paciente.
- **Prescrição**: salto de dose de furosemida **+200%** e **interação grave**
  (dipirona + varfarina, risco de sangramento) → hard-override.
- **Fusão**: banda **VERMELHA**, escore ~23,5, contribuições `vital`, `video`, `audio`,
  `prescription` — correlacionadas por `patient_id` + janela temporal.
- **Guardrail**: 3 protocolos citados (NEWS2-RCP-2017, RespFailure-Guide,
  DrugInteractions-Bull), todos verificados no contexto recuperado.
- **HITL**: alerta `open` → `acknowledged` após aprovação do clínico; decisão registrada na
  trilha de auditoria.

Cobertura: a suíte roda **offline** (`pytest -q`) e inclui o grafo LangGraph de ponta a
ponta, o CRUD de pacientes com análises vinculadas (upload/gravação/exemplo → análise →
fusão multimodal + HITL), os contratos de cada analisador e três blocos de garantia
operacional:

- `tests/test_no_fabrication.py` — mídia real indecodificável **erra** em vez de virar
  dado sintético; vídeo sem MediaPipe é recusado; transcrição ausente vira aviso, não
  texto inventado; CSV acima do limite erra em vez de truncar em silêncio.
- `tests/test_persistence.py` — pacientes, análises, arrays e fusão são lidos por uma
  **segunda instância do serviço** (simulando outra réplica/restart); IDs não colidem
  entre repositórios concorrentes; histórico é limitado.
- `tests/test_config.py` — resolução de provedor, rejeição de env incoerente e
  bloqueio de `HB_ENV=production` com defaults inseguros.

## 5. Decisões e cortes (com justificativa)

- **OpenPose → MediaPipe**: OpenPose tem licença CMU **não-comercial** e build Caffe/CUDA
  penoso. MediaPipe (Apache-2.0) entrega 33 landmarks 3D em CPU via pip.
- **Vídeo cirúrgico → zona crítica (ROI)**: classes COCO não detectam instrumentos
  cirúrgicos reais. Implementamos o **mecanismo** de zona crítica (geometria + tracking);
  o caminho de produção é fine-tune em dataset anotado (ex.: m2cai16-tool-locations) ou
  GPT-4.1 vision como fallback.
- **Tempo real só nos vitais**: vídeo/áudio são batch por custo/latência; o "tempo real" é
  provado onde é barato e medível.
- **LangGraph para orquestração, LangChain para pipelines**: o grafo modela fan-out/fan-in,
  estado tipado e HITL; as pipelines de modalidade são Python simples.
- **Um schema, dois bancos** (`store/db.py`): SQLAlchemy Core (não ORM, para manter o SQL
  explícito e auditável) roda o mesmo código em **SQLite** (laptop) e **PostgreSQL**
  (Azure Container Apps com múltiplas réplicas). Trocar é trocar `DATABASE_URL`.
  Timestamps gravados como texto ISO-8601 UTC, que ordena igual nos dois bancos e não
  perde timezone no SQLite.
- **Arrays no banco, não em disco local** (`store/repository.py`): `landmarks` e `waveform`
  vão como `.npz` comprimido numa coluna binária. Disco local não é compartilhado entre
  réplicas, e a fusão precisa desses insumos; Blob Storage é o próximo passo para mídia
  grande. O histórico é limitado a 24 análises por paciente para os blobs não crescerem
  sem teto.
- **Fila em memória**: prova o tempo real sem infra; a interface `Ingestor` permite trocar
  por Redis Streams/Event Hubs sem tocar no motor de scoring.

## 6. Limitações honestas (verificação adversarial incorporada)

1. **GPT-4o foi aposentado no Azure OpenAI (2026)** — o sistema usa a família **GPT-4.1**;
   `LLM_MODEL` é configurável.
2. **Jitter/shimmer/HNR só são estáveis em vogal sustentada** — em fala corrente são
   enganosos. O pipeline separa a tarefa de vogal sustentada (perturbação) da fala corrente
   (features prosódicas/temporais robustas: pausas, CPPS). Todos os achados vocais são
   **exploratórios**, com disclaimer em cada evento.
3. **ROM por pose 2D não é robusto a ângulo de câmera** (foreshortening) — exige
   enquadramento estrito; ROM é reportado como **tendência relativa intra-paciente**, não
   acurácia goniométrica. A **contagem de repetições** tolera ângulo.
4. **Text Analytics for Health em `pt` é PREVIEW** (só inglês é GA) — daí a estratégia
   **híbrida** (TA4H + extração via LLM) e um **gate de validação empírica** antes de
   depender do serviço. Sem TA4H, o léxico local pt-BR processa a **transcrição real**
   com recall menor, e isso aparece na proveniência da análise.
5. **Diarização do Azure** funde falantes em fala sobreposta e atribui Guest-N
   aleatoriamente — mitigar na captura (microfones separados) + atribuição de papel + HITL.
6. **Não existe dataset público com as 3 modalidades alinhadas para o mesmo paciente** — a
   fusão é demonstrada com um **case bundle sintético alinhado**, declarado como prova de
   conceito da mecânica de fusão, **não** validação clínica.
7. **Limiares** (NEWS2 populacional é validado; os de áudio/vídeo são calibrados em dados
   sintéticos) — requerem calibração clínica antes de uso real.

## 7. Datasets

- **eICU-CRD Demo v2.0.1** (PhysioNet, open access) — sinais vitais (tabela vitalPeriodic).
  O `Replayer` lê esse formato; `scripts/gen_synthetic_vitals.py` gera um CSV equivalente
  para rodar offline.
- **UI-PRMD** — referência de ângulos de reabilitação (calibração de limiares).
- **Saarbruecken Voice Database** — validação das métricas acústicas (voz patológica).
- **AudioSet**: **não adequado** para voz clínica (rejeitado; no máximo ruído ambiental).
- Escada de produção (credenciados, CITI+DUA): MIMIC-IV, eICU completo, Cholec80.

## 8. Configuração e operação

A configuração é **uma superfície única e validada na subida** (`config.py`). Cada
provedor resolve por `auto`: usa Azure se estiver configurado, senão OpenAI, senão
desliga — e a decisão é observável.

**Provedores.** `LLM_PROVIDER`, `SPEECH_PROVIDER`, `LANGUAGE_PROVIDER` aceitam
`auto | azure | openai | whisper | off`. Combinação incoerente (ex.: `SPEECH_PROVIDER=azure`
sem chave) é rejeitada na **construção** das settings, não no meio de uma consulta.

**Identidade.** `AZURE_USE_MANAGED_IDENTITY=true` autentica Azure OpenAI e AI Language por
`DefaultAzureCredential` — nenhuma chave no ambiente. `AZURE_KEY_VAULT_URL` preenche
segredos ausentes a partir do Key Vault antes de as settings serem construídas.

**Autodiagnóstico** (`capabilities.py`). O inventário separa *dependência instalada* de
*provedor configurado*, porque as remediações são diferentes:

```bash
python -m health_buddy.cli doctor          # relatório no terminal
python -m health_buddy.cli doctor --json   # para CI/monitoração
curl localhost:8501/readyz                 # mesma informação, sem entrar no container
```

Isso fecha a falha operacional mais grave da versão anterior: **chave do Azure Speech
presente sem o SDK instalado** só era descoberta como erro 500 durante uma análise de
áudio. Agora é reportado como capacidade bloqueada antes do primeiro request.

**Sondas.** `/healthz` é liveness (o processo responde). `/readyz` é readiness (o banco
responde) e devolve o inventário de capacidades. A readiness é deliberadamente mais
frouxa que a integridade clínica: uma instalação sem Azure Speech continua servindo —
entrega biomarcadores medidos e recusa transcrição com instrução — porque derrubar a
réplica só esconderia o problema.

**Endurecimento.** Com `HB_ENV=production`, segredo default, senha de demonstração pública
ou seed de pacientes fictícios **abortam a subida** (`require_production_ready()`). O
cookie de sessão passa a exigir HTTPS e as credenciais de demonstração desaparecem da
tela de login.

**Imagem.** Dois alvos no Dockerfile (multi-stage, usuário sem privilégio, versões com
teto): `app` (API + UI + Azure + Postgres + codecs de áudio) e `media` (`app` +
MediaPipe/OpenCV). A separação existe porque visão computacional soma ~1 GB; a imagem
`app` recusa vídeo com instrução em vez de fingir analisá-lo.

## 9. Conformidade e caminho de produção

- **LGPD**: dado de saúde é sensível (Art. 11). A demonstração usa apenas dados sintéticos.
  A LGPD não exige residência no Brasil, mas manter em **Brazil South** simplifica a
  conformidade; o ponto crítico de residência é o **Azure OpenAI** (Global Standard, sem
  Data Zone BR).
- **SaMD/ANVISA**: enquadramento como apoio à decisão com human-in-the-loop, **não**
  diagnóstico autônomo. Regularização é trabalho futuro documentado, não implementado.
- **Implementado**: Azure OpenAI (chave ou Managed Identity), Key Vault, PostgreSQL com
  auditoria durável, imagem não-root, fail-fast de configuração, limites de upload,
  proveniência por análise, **alertas entregues com prova de entrega**, **prescrições como
  modalidade ponta a ponta**, **detecção de objetos e movimentação no pipeline de vídeo**,
  **cerco de prompt para texto não confiável** e **IaC em Terraform** para East US 2
  (`infra/terraform/`, runbook em [`deploy_azure.md`](deploy_azure.md)) com CI por OIDC.
- **Residência de dados**: a infraestrutura provisionada usa **East US 2**, escolhida pelo
  catálogo de modelos e pela quota de Azure OpenAI. É decisão consciente que faz dado
  clínico sair do Brasil e precisa constar da avaliação de privacidade. Para residência
  brasileira, trocar `location` e revalidar a disponibilidade do modelo — Brazil South tem
  catálogo menor.
- **Pendente**: fila de análise assíncrona (vídeo longo ainda roda no request), Blob
  Storage para mídia (arrays vivem em coluna binária do banco), RBAC/OIDC por paciente,
  App Insights/OpenTelemetry, VNet + Private Endpoint no Postgres, opt-out de abuse
  monitoring do Azure OpenAI, blur de rosto e política de retenção, integração
  EHR/HL7-FHIR, e — a lacuna mais relevante para a qualidade — **nenhuma métrica de IA
  medida**: sem WER de STT em pt-BR, sem sensibilidade/especificidade do alerta contra
  deterioração rotulada, sem erro do estimador de jitter/shimmer, sem taxa de aterramento
  do relatório. Enquanto isso não existir, as afirmações de qualidade deste relatório são
  qualitativas.

## 10. Como reproduzir

```bash
docker compose up                    # Postgres + app (topologia de produção) em :8501

# ou sem Docker:
pip install -e ".[stream,llm,web,dev]"
python -m health_buddy.cli doctor    # o que funciona neste ambiente, e como consertar
python -m health_buddy.cli demo      # caso multimodal + relatório + HITL
python -m health_buddy.cli vitals    # tempo real + latência
python -m health_buddy.cli web       # CRUD de pacientes + análises de IA
pytest -q                            # suíte offline
```
