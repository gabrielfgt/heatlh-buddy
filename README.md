# 🩺 Health Buddy — Monitoramento Clínico Multimodal

Sistema de IA que monitora pacientes a partir de **dados multimodais** (sinais vitais,
vídeo de fisioterapia e áudio de consulta) para **detecção precoce de risco**, com
**fusão multimodal**, **detecção de anomalias em tempo real** e **orquestração LangGraph**
com human-in-the-loop.

> ⚠️ **Apoio à decisão clínica — não é diagnóstico.** Não regularizado como dispositivo
> médico. Ver [limitações](docs/relatorio_tecnico.md#6-limitações-honestas).

---

## Regra número um: o sistema não inventa dado clínico

Se a mídia enviada não pode ser analisada de verdade neste ambiente, o sistema
**recusa com instrução** em vez de produzir um resultado plausível a partir de sinal
sintético. Toda análise carrega uma seção de **proveniência** dizendo, componente por
componente, de onde veio cada número.

| Situação | Comportamento |
|---|---|
| Vídeo enviado, sem MediaPipe instalado | ❌ recusa e diz qual extra instalar |
| Áudio `.mp3` enviado, sem codecs | ❌ recusa e diz qual extra instalar |
| Prescrição colada sem fármaco reconhecível | ❌ recusa; linhas ilegíveis do resto são **listadas**, não descartadas |
| Duas pessoas no quadro do vídeo | ⚠️ ROM e simetria marcados como **medição suspeita** |
| Áudio WAV real, sem provedor de fala | ⚠️ entrega os **biomarcadores medidos** + aviso de que o conteúdo falado não foi transcrito |
| TA4H ausente | ⚠️ léxico local pt-BR sobre a **transcrição real**, declarado na proveniência |
| Sem LLM | ⚠️ relatório determinístico sobre as **métricas reais**, declarado |
| Alerta com webhook fora do ar | ⚠️ falha de entrega **na tela**, com o erro — nunca silêncio |
| Botão "analisar exemplo" | ✅ dado sintético, sempre marcado `Dados sintéticos` na tela |

Degradar processando a entrada real com um algoritmo mais pobre é aceitável e fica
visível. Substituir a entrada real por dado sintético não acontece.

## Decisão de arquitetura (assimétrica, por design)

| Domínio | Modo | Núcleo |
|---|---|---|
| **Sinais vitais** | 🔴 Tempo real | NEWS2 (regras) + estatística robusta (MAD/EWMA/Hampel) + `river` HalfSpaceTrees |
| **Vídeo** (fisioterapia) | 🟠 Batch | MediaPipe Pose → cinemática → ROM/repetições/simetria → regras YAML; YOLOv8 na cena; índice de atividade → imobilidade/agitação |
| **Áudio** (consulta) | 🟠 Batch | Azure Speech pt-BR + biomarcadores (F0, jitter, shimmer, HNR, CPPS, pausas) |
| **Prescrições** | 🟠 Batch | regras (salto de dose, teto, duplicidade, interações) + Text Analytics for Health |
| **Fusão + relatório** | Orquestração | LangGraph → late fusion → **LLM** (triagem/relatório) → guardrails → HITL → **alerta entregue** |

O **LLM é relator/triager, nunca detector**: recebe só eventos estruturados, é aterrado
por RAG e passa por um guardrail de citações. O disparo do alerta é **determinístico**.

O **tempo real** é comprovado por **latência ingestão→alerta medida** (tipicamente < 2 ms)
no domínio de vitais. Vídeo/áudio são batch por decisão consciente de custo/latência.

Todos os domínios emitem um `HealthEvent` canônico (Pydantic) num **event store
compartilhado** (SQLite ou PostgreSQL) — a fronteira única de fusão.

---

## Começar

### 1. Subir local

```bash
docker compose up          # Postgres + app em http://localhost:8501
```

O compose já sobe **Postgres**, e não SQLite, para que o ambiente local tenha a mesma
topologia da produção. Login de demonstração: `medico@hospital.local` / `saude123`
(configurável por `DEMO_PASSWORD`; as credenciais desaparecem da tela em produção).

### 2. Descobrir o que está funcionando

O comando mais útil do projeto:

```bash
python -m health_buddy.cli doctor
```

```
Health Buddy · ambiente: development
banco: postgresql+psycopg://healthbuddy:***@db:5432/healthbuddy

Provedores
  LLM     : azure
  Fala    : azure
  Idioma  : off

Capacidades
  ✅ Persistência (Postgres)
       Postgres configurado — estado compartilhado entre réplicas.
  ✅ LLM (Azure OpenAI)
       deployment 'gpt41' · api 2024-10-21 · auth por Managed Identity.
  ❌ Análise de vídeo (pose real)
       MediaPipe/OpenCV ausentes: upload de vídeo será REJEITADO (nunca substituído
       por sessão sintética).
       → pip install "health-buddy[video]"
  ⚠️  NLP clínico
       Léxico local pt-BR sobre a transcrição real (extração mais pobre, sem dado inventado).
       → Defina AZURE_LANGUAGE_ENDPOINT + AZURE_LANGUAGE_KEY para entidades clínicas.
```

A mesma informação está em `GET /readyz`, para o operador inspecionar sem entrar no
container. `--json` serve para CI/monitoração.

### 3. Instalar sem Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[stream,llm,web,dev]"     # núcleo + orquestração + UI + testes

python -m health_buddy.cli doctor          # o que funciona neste ambiente
python -m health_buddy.cli web             # UI em http://127.0.0.1:8000
python -m health_buddy.cli demo            # caso multimodal completo (terminal) + HITL
python -m health_buddy.cli vitals          # núcleo de tempo real (replay) + latência
pytest -q
```

Extras conforme a necessidade:

```bash
pip install -e ".[video]"      # MediaPipe + OpenCV — OBRIGATÓRIO para vídeo real
pip install -e ".[audio]"      # librosa/soundfile — mp3/m4a/webm (WAV já funciona)
pip install -e ".[azure]"      # Speech + AI Language + Identity + Key Vault
pip install -e ".[postgres]"   # driver psycopg
pip install -e ".[prod]"       # perfil de produção completo (sem visão)
```

---

## Configurar

Toda a configuração está em `.env` (copie de [`.env.example`](.env.example)) ou em
variáveis de ambiente. Cada provedor resolve por `auto`: usa Azure se estiver
configurado, senão OpenAI, senão desliga — e `doctor` mostra a decisão.

### Azure OpenAI (recomendado para dado de saúde: BAA + residência)

```bash
LLM_PROVIDER=auto                 # ou 'azure' para exigir
AZURE_OPENAI_ENDPOINT=https://meu-aoai.openai.azure.com/
AZURE_OPENAI_DEPLOYMENT=gpt41     # nome do DEPLOYMENT, não do modelo
AZURE_OPENAI_API_VERSION=2024-10-21
AZURE_USE_MANAGED_IDENTITY=true   # sem chave nenhuma no ambiente
```

Com Managed Identity, atribua à identidade do app a role **Cognitive Services OpenAI
User** no recurso do Azure OpenAI. Sem MI, use `AZURE_OPENAI_API_KEY`.

> Não usar `gpt-4o` — aposentado no Azure OpenAI em 2026. O padrão é a família GPT-4.1.

### Azure AI Speech e AI Language

```bash
AZURE_SPEECH_KEY=...
AZURE_SPEECH_REGION=brazilsouth   # pt-BR com diarização médico/paciente
AZURE_LANGUAGE_ENDPOINT=https://meu-lang.cognitiveservices.azure.com/
AZURE_LANGUAGE_KEY=...            # ou AZURE_USE_MANAGED_IDENTITY=true
```

Estes exigem o extra `[azure]` — que já vem na imagem Docker. Chave presente **sem** o
SDK instalado é reportado como erro por `doctor` e `/readyz`, não descoberto no meio de
uma consulta.

### Segredos no Key Vault

```bash
AZURE_KEY_VAULT_URL=https://meu-kv.vault.azure.net/
```

Segredos ausentes no ambiente são buscados no vault por nome em kebab-case:
`azure-openai-api-key`, `azure-speech-key`, `azure-language-key`, `database-url`,
`hb-secret-key`, `demo-password`.

### Alerta para a equipe médica

Sem nenhum destino aqui, o sistema **detecta, audita, mostra na tela e não avisa ninguém**
— e `doctor` reporta isso como erro, não como aviso.

```bash
ALERT_WEBHOOK_URL=https://<tenant>.webhook.office.com/webhookb2/...   # Teams/Slack
# ou por e-mail:
ALERT_SMTP_HOST=smtp.exemplo.com:587
ALERT_EMAIL_TO=uti@hospital.local
ALERT_MIN_BAND=amber          # amber | red
```

Cada tentativa de entrega vai para a tabela `alert_deliveries` e aparece na aba **Fusão**
do paciente: `✅ notificação entregue via webhook` ou a falha com o erro exato.

### Persistência

```bash
# Produção (Azure Database for PostgreSQL Flexible Server):
DATABASE_URL=postgresql+psycopg://user:pw@srv.postgres.database.azure.com:5432/healthbuddy?sslmode=require
```

Vazio → SQLite em `./artifacts` (só desenvolvimento, uma réplica). Pacientes, análises,
fusão, eventos e **trilha de auditoria** vivem no banco: sobrevivem ao restart e são
compartilhados entre réplicas.

### Endurecer para produção

```bash
HB_ENV=production
HB_SECRET_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(48))")
DEMO_PASSWORD=<senha forte>
SEED_DEMO_PATIENTS=false
ALLOW_SYNTHETIC_EXAMPLES=false    # remove os botões de exemplo da UI clínica
```

Com `HB_ENV=production`, configuração frouxa **aborta a subida** em vez de virar um
sistema clínico com senha pública. O cookie de sessão passa a exigir HTTPS.

### Imagem Docker

```bash
docker build -t health-buddy:app .                    # API + UI (~400 MB)
docker build -t health-buddy:media --target media .    # + MediaPipe/OpenCV, analisa vídeo real
```

A imagem `app` não carrega ~1 GB de visão computacional; ela **recusa** upload de vídeo
com a instrução correta. Rode o alvo `media` quando a análise de vídeo for necessária —
ele já traz os pesos do YOLOv8 em `/opt/models`, porque baixar em runtime não funciona num
container sem saída para a internet.

### Deploy no Azure (East US 2)

`infra/terraform/` provisiona Azure OpenAI (+deployments), Speech, Language, Key Vault,
PostgreSQL Flexible, ACR e Container Apps com Managed Identity — sem nenhuma chave no
ambiente. Runbook completo, incluindo checagem de quota (o item que mais reprova deploy) e
rollback: **[docs/deploy_azure.md](docs/deploy_azure.md)**.

```bash
cd infra/terraform && terraform init && terraform apply     # deploy_app=false
az acr build --registry $(terraform output -raw acr_name) \
  --image health-buddy:media-v1 --target media --file ../../Dockerfile ../..
terraform apply -var deploy_app=true -var "container_image=…/health-buddy:media-v1"
```

---

## Usar

A interface (FastAPI + Jinja2, sem build Node) é **centrada no paciente**: um CRUD onde
cada análise de IA fica vinculada ao paciente, formando um prontuário. Na ficha, cada
modalidade é uma aba com o fluxo _entrada → **Analisar** → análise da IA_:

- **Vídeo** — envie um vídeo de cinesioterapia → pose real (MediaPipe) → ROM, simetria,
  compensações, redigido pela IA. A detecção de objetos avisa quando há **mais de um
  sujeito no quadro**, caso em que a medição é marcada como suspeita.
- **Áudio** — **grave a consulta pelo microfone** (WAV 16 kHz) ou envie um arquivo →
  transcrição (Azure Speech → Whisper) + biomarcadores vocais medidos.
- **Sinais vitais** — envie um CSV → anomalias + NEWS2 com **latência ingestão→alerta
  medida** (prova do tempo real). Uma coluna opcional `activity` habilita o
  monitoramento de padrão de movimentação.
- **Prescrições** — cole o histórico (uma por linha, com data opcional) → salto de dose,
  teto diário, duplicidade terapêutica e interações. O que o extrator não reconhece é
  **listado**, não descartado.

Com **duas ou mais modalidades** analisadas, elas podem ser **fundidas** num diagnóstico
multimodal via **LangGraph** → escore de risco + relatório + **human-in-the-loop**.

Scripts individuais:

```bash
python scripts/run_video_pipeline.py --synthetic-rom 45 --asymmetry 0.4
python scripts/run_audio_pipeline.py --preset alterada
python scripts/make_synthetic_case.py --out artifacts/relatorio.md
python scripts/gen_synthetic_vitals.py --out data/eicu_demo/synthetic.csv
python scripts/build_rag_index.py --query "queda de spo2 e frequência respiratória"
```

---

## Estrutura

```
src/health_buddy/
  config.py         # configuração única, validada na subida (provedores, Azure, banco)
  capabilities.py   # inventário do que funciona neste ambiente (doctor, /readyz)
  errors.py         # hierarquia de erros — a regra de "não fabricar" mora aqui
  schemas.py        # HealthEvent, PatientRiskScore, TriageDecision, AlertPayload
  vitals/           # replayer, ingestor, news2, robust_stats, streaming_ml, stream_processor, movement
  video/            # pose_extractor, kinematics, rep_counter, anomaly_rules, zone_monitor, scene
  audio/            # decode, transcription (Azure→Whisper), acoustic_features, pipeline
  prescriptions/    # rules, nlp (extração de texto livre com o não-lido reportado)
  fusion/           # late fusion (pesos YAML + hard-override)
  rag/              # base de protocolos (offline TF-IDF / Chroma)
  llm/              # client (Azure OpenAI | OpenAI), triagem, relatório, narrativas
  orchestrator/     # grafo LangGraph (state, nodes, graph)
  store/            # db (engine/schema), event_store, audit, repository (prontuário)
  alerting/         # sinks, factory, dispatch (entrega com prova em alert_deliveries)
  webapp/           # CRUD + análises (FastAPI): routers, templates, recorder JS
  nlp/  observability/  synthetic/  cli.py
config/             # news2.yaml, fusion_weights.yaml, exercises/*.yaml
infra/terraform/    # IaC de East US 2 (Container Apps + Postgres + Azure AI + Key Vault)
docs/               # relatorio_tecnico.md, deploy_azure.md
```

Ver **[docs/relatorio_tecnico.md](docs/relatorio_tecnico.md)** para o relatório técnico
completo (fluxo multimodal, modelos por modalidade, resultados e limitações honestas).
