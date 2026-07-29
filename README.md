# Health Buddy

**Monitoramento clínico multimodal com detecção de deterioração em tempo real.**

O Health Buddy observa um paciente por quatro canais — sinais vitais, vídeo de
cinesioterapia, áudio de consulta e evolução de prescrições —, funde os achados num
único escore de risco explicável e entrega um alerta acionável à equipe médica, com
revisão humana obrigatória antes de acionar.

> ⚠️ **Apoio à decisão clínica. Não é diagnóstico, e não substitui profissional
> habilitado.** Todo relatório sai com esse aviso e com a proveniência de cada número.

---

## O princípio que governa o projeto

**Nunca fabricar dado clínico.** É a regra que decide qualquer dúvida de projeto, e
está codificada — não é boa intenção de documentação.

|  | O que é | O sistema faz |
|---|---|---|
| **Degradar** | Processar a entrada **real** com algoritmo mais pobre — léxico pt-BR em vez de Text Analytics for Health, relatório determinístico em vez de LLM | ✅ **Permitido**, desde que apareça na proveniência da análise e num aviso na tela |
| **Substituir** | Trocar a waveform, os landmarks, o CSV ou a prescrição do paciente por dado sintético | ❌ **Proibido.** Levanta `MediaAnalysisError` com instrução de correção, e nada é gravado |

A consequência prática: **sem MediaPipe instalado, o upload de vídeo é recusado** — e
não silenciosamente trocado por uma sessão de pose sintética que produziria números
plausíveis e falsos.

A família de bugs que o projeto persegue é mais ampla que "inventar número": é
qualquer coisa que faça a tela afirmar mais do que o sistema sabe. Um `except:
pass` num caminho de análise transforma falha em "nenhuma anomalia". Um CSV truncado
em silêncio faz o painel afirmar cobertura que não teve. Um alerta enviado a um
webhook fora do ar não é equipe avisada. Cada um desses casos tem teste de regressão
em [`tests/test_no_fabrication.py`](tests/test_no_fabrication.py).

---

## Começando

```bash
# 1. Instale o núcleo + orquestração + UI + testes
pip install -e ".[stream,llm,web,dev]"

# 2. PRIMEIRO comando em qualquer ambiente novo: diz o que funciona e o que falta
python -m health_buddy.cli doctor

# 3. Suba a UI clínica
python -m health_buddy.cli web        # http://127.0.0.1:8000
```

Login de demonstração: `medico@hospital.local` ou `enfermagem@hospital.local`,
senha `saude123` (ou o valor de `DEMO_PASSWORD`).

Para incluir visão computacional (~1 GB, puxa MediaPipe/OpenCV/YOLO):

```bash
pip install -e ".[all]"
```

### `doctor` é o ponto de partida, não um extra

O comando inventaria o ambiente e responde, antes de qualquer requisição: *análise
real de vídeo funciona nesta instalação? e transcrição? e o LLM? alguém é notificado
quando um alerta dispara?* Sai com código 1 se falta uma capacidade `required`.

```
Capacidades
  ✅ Persistência           SQLite em arquivo: persiste no restart, mas NÃO suporta múltiplas réplicas.
  ✅ LLM (OpenAI público)   modelo gpt-4.1. Para dado de saúde, migrar para Azure OpenAI + BAA.
  ✅ Transcrição (Whisper)  transcreve de verdade, porém SEM diarização.
  ❌ Análise de vídeo       MediaPipe/OpenCV ausentes: upload será REJEITADO.
  ⚠️  NLP clínico            Léxico local pt-BR sobre a transcrição real.
  ❌ Alerta para a equipe   Nenhum destino externo: detecta, audita, mostra na tela — mas NÃO notifica.
```

`--json` devolve a mesma informação para CI. Num container em execução,
`GET /readyz` expõe o mesmo inventário; `GET /healthz` é só liveness.

---

## As quatro modalidades

### 1. Sinais vitais — **tempo real**

O único canal com garantia de latência. Uma cascata de três camadas independentes,
por paciente:

| Camada | Técnica | O que captura |
|---|---|---|
| **NEWS2** | Escore agregado RCP UK 2017, determinístico e explicável por parâmetro | Limiar **populacional** validado clinicamente, com escalonamento definido |
| **Estatística robusta** | z robusto mediana/MAD, EWMA para tendência, filtro de Hampel | Desvio do baseline **individual** — FC subindo de 60 para 95 é normal no NEWS2 e anômalo para aquele paciente |
| **ML online** | `river` HalfSpaceTrees, aprendizado incremental sem treino prévio | Padrão multivariado que nenhuma das duas regras anteriores expressa |

O alerta **não** dispara na primeira amostra anômala. A política exige
**persistência** (anomalia sustentada por 3 amostras) e aplica **histerese** (só
limpa após 3 amostras calmas) — as duas defesas centrais contra *alarm fatigue*.
Escala quando o NEWS2 é vermelho, **ou** duas camadas concordam, **ou** há
hard-override de sinal crítico (SpO₂ ≤ 88%).

A latência ingestão→decisão é **medida por amostra** e carregada no próprio alerta.
Não é alegação de marketing: é um campo do payload.

### 2. Vídeo — batch

Pose via MediaPipe → série de ângulos articulares → contagem de repetições e ROM →
regras de desvio dirigidas por YAML por exercício
([`config/exercises/`](config/exercises/)). Um fisioterapeuta consegue auditar cada
limiar: ROM mínimo esperado, assimetria L/R máxima, velocidade angular de pico.

YOLOv8 entra como verificação de contexto. Vale menos pelo catálogo de objetos —
**pesos COCO não conhecem bengala, andador ou suporte de soro** — e mais por detectar
**duas pessoas no quadro**, situação em que ROM e simetria deixam de ser medição
daquele paciente.

### 3. Áudio — batch

Duas leituras independentes da mesma gravação:

- **O que foi dito** — transcrição (Azure AI Speech com diarização, ou Whisper sem
  ela) e extração de entidades clínicas.
- **Como foi dito** — biomarcadores acústicos em NumPy/SciPy: F0, jitter, shimmer,
  HNR, CPPS, pausas e fração vocalizada. Sempre rotulados como **exploratórios**, e
  marcados como não confiáveis quando o sinal tem poucos quadros vozeados.

Se a transcrição falha, os biomarcadores **seguem válidos** — foram medidos da
waveform real. A tela diz exatamente isso, em vez de descartar a análise inteira.

### 4. Prescrições — batch

Quatro regras determinísticas sobre a linha do tempo da prescrição: salto abrupto de
dose (≥50% vs. a dose anterior do mesmo fármaco), teto diário excedido, duplicidade
terapêutica por classe e interações medicamentosas conhecidas. Interação grave é
hard-override — força banda vermelha na fusão.

**Linhas que o extrator não reconhece são listadas na tela, não descartadas.** A
ausência de achado numa linha que não foi lida não é ausência de risco, e o relatório
afirma isso explicitamente.

---

## Como as peças se combinam

```
        ┌──────────── entrada 1: webapp (FastAPI + Jinja, SSR) ────────────┐
        │  upload por modalidade → AnalysisService → AnalysisRun no banco   │
        └──────────────────────────────┬───────────────────────────────────┘
                                       │  (eventos + proveniência + arrays .npz)
        ┌──────────────────────────────▼───────────────────────────────────┐
        │        entrada 2: orquestrador LangGraph (entra na fusão)         │
        └──────────────────────────────────────────────────────────────────┘

  ingest → fan-out(vitais │ vídeo │ áudio │ prescrições) → signal_store (fan-in)
         → fusion → triage(LLM) → guardrails → route_by_risk
         → { alerting → human_review }  |  log_audit → END
```

`HealthEvent` ([`schemas.py`](src/health_buddy/schemas.py)) é a **fronteira única**
entre modalidades: todo domínio emite o mesmo esquema, e é ele que cai no event store
— **append-only por contrato**, sem UPDATE e sem DELETE.

### Fusão tardia, e por quê

A fusão é *late fusion*, não embeddings: cada contribuição é rastreável até um evento
e uma modalidade, não exige treino, e admite regras de hard-override para sinal
crítico.

```
contribuição = severity.rank × peso(modalidade) × confiança
```

Pesos e limiares vivem em [`config/fusion_weights.yaml`](config/fusion_weights.yaml)
(vitais 1.0 · prescrições 0.7 · vídeo 0.6 · áudio 0.5). Um hard-override —
`news2_red`, `spo2_critico`, `interacao_grave` — força banda vermelha
independentemente do agregado.

### O LLM é relator e triador, nunca detector

Essa separação é a decisão de arquitetura mais importante do projeto.

- O LLM recebe **apenas eventos já estruturados** — nunca a waveform, nunca o vídeo.
- É aterrado por RAG sobre protocolos clínicos, e um **guardrail remove qualquer
  citação** que não exista nos documentos efetivamente recuperados.
- **O disparo do alerta não passa por ele.** Escore e banda são determinísticos
  ([`fusion/scoring.py`](src/health_buddy/fusion/scoring.py) e a política em
  [`vitals/stream_processor.py`](src/health_buddy/vitals/stream_processor.py)).
- Sem chave de LLM, as análises saem no formato determinístico — íntegras e
  auditáveis, sem redação clínica. A degradação é logada, nunca silenciosa.

**Texto de terceiros nunca entra cru no prompt.** A transcrição é a fala de outra
pessoa passando por um STT: é entrada de usuário, não instrução. `fence_untrusted()`
a cerca com um nonce por chamada (delimitador fixo não é fronteira — quem fala pode
pronunciá-lo) e o system prompt declara que aquele bloco é dado. A contenção real,
porém, é arquitetural: uma injeção bem-sucedida corrompe o texto que o clínico lê —
já grave — mas **não muda a decisão do sistema**.

### Alerta: disparar ≠ notificar

Dois fatos distintos que o sistema se recusa a confundir. `AlertDispatcher` entrega a
todos os destinos em paralelo, com timeout e retentativa, e grava **cada tentativa**
em `alert_deliveries`. Um webhook fora do ar aparece como falha vermelha na ficha do
paciente — não como silêncio.

O dispatcher **nunca levanta** para o grafo: perder a análise clínica porque um
webhook caiu trocaria um problema por um pior. E sem nenhum destino configurado, a
capacidade `alerting` é reportada como **erro** — detectar sem notificar é falha de
propósito clínico.

---

## Comandos

```bash
# Diagnóstico
python -m health_buddy.cli doctor          # o que funciona e o que falta (exit 1 se falta `required`)
python -m health_buddy.cli doctor --json    # mesma informação para CI

# Execução
python -m health_buddy.cli web              # UI clínica em http://127.0.0.1:8000
python -m health_buddy.cli vitals           # núcleo de tempo real (replay) + latência medida
python -m health_buddy.cli vitals --eicu data/eicu_demo/synthetic.csv
python -m health_buddy.cli demo             # caso multimodal no terminal + HITL + entrega de alerta

# Qualidade
pytest -q                                   # suíte inteira (offline, SQLite :memory:)
pytest tests/test_no_fabrication.py -q      # a guarda do princípio central
ruff check src tests

# Container
docker compose up                           # Postgres + app em :8501
docker build -t hb:app .                    # alvo `app` (default): API+UI, SEM visão
docker build -t hb:media --target media .   # + MediaPipe/OpenCV/YOLO (pesos embutidos)
```

---

## Configuração

Uma superfície só: um único `Settings` em
[`config.py`](src/health_buddy/config.py) (pydantic-settings, lê `.env`). Copie
[`.env.example`](.env.example) e ajuste.

Três regras que evitam a maior parte dos erros de ambiente:

1. **Leia o modo resolvido, não a credencial.** `settings.llm_mode`, `speech_mode` e
   `language_mode` devolvem `azure|openai|whisper|off` já resolvendo `auto`. Código de
   feature não deve checar `azure_speech_key` diretamente.
2. **`_check_coherence` rejeita env incoerente na construção** — provedor explícito
   sem credencial vira `ValueError`. E `require_production_ready()` aborta a subida em
   `HB_ENV=production` com segredo default.
3. **`get_settings()` é `lru_cache`.** Mudar env depois do primeiro import não tem
   efeito; use `reload_settings()`.

O prefixo `HB_` só aparece em `HB_ENV`, `HB_SECRET_KEY` e nos overrides de diretório.
O resto usa o nome do provedor: `AZURE_OPENAI_ENDPOINT`, `DATABASE_URL`,
`ALERT_WEBHOOK_URL`, `DEMO_PASSWORD`.

Dado sintético existe **só** atrás dos botões "analisar exemplo", com `demo=True`,
marcado na UI e desligável por `ALLOW_SYNTHETIC_EXAMPLES=false`.

---

## Persistência

SQLAlchemy **Core** (não ORM), para manter o SQL explícito e auditável: o mesmo
schema roda em SQLite (laptop) e PostgreSQL (múltiplas réplicas). Trocar é trocar
`DATABASE_URL`.

| Tabela | Papel |
|---|---|
| `health_events` | A fronteira canônica de fusão. Append-only. |
| `analysis_runs` | Uma análise por modalidade: eventos, `provenance`, `view` para o template e arrays `.npz` |
| `fusion_results` | Último diagnóstico multimodal por paciente |
| `alert_deliveries` | Uma linha por **tentativa** de entrega |
| `audit_log` | Trilha de auditoria, incluindo a decisão humana |
| `patients` | Prontuário mínimo |

Timestamps são gravados como texto ISO-8601 em UTC — ordena e compara
lexicograficamente nos dois bancos, sem perder timezone no SQLite.

---

## Testes

```bash
pytest -q     # 145 testes, offline (FORCE_MOCK_SERVICES=true), SQLite :memory:
```

A suíte não toca rede. Dois detalhes que economizam tempo:

- `StreamProcessor` é caro (~1 s só para instanciar o `HalfSpaceTrees`). **Não** faça
  loop de `analyze_vitals` em teste — vá direto em `PatientRepository.save_run`.
- `tests/conftest.py` define `FORCE_MOCK_SERVICES`/`DATABASE_URL` no **topo do
  módulo**, antes de qualquer import de `health_buddy`, porque `get_settings()` é
  cacheada.

`tests/test_no_fabrication.py` é a guarda do princípio central: se uma alteração
exige mudá-lo, isso é sinal de regressão — não de teste desatualizado.

---

## Implantação

Container Apps + PostgreSQL Flexible Server + Key Vault + Azure OpenAI/Speech/Language,
com Managed Identity e federated credential para o CI. Terraform em
[`infra/terraform/`](infra/terraform/), passo a passo em
[`docs/deploy_azure.md`](docs/deploy_azure.md).

O Dockerfile tem dois alvos por um motivo de custo: `app` (default) sobe API+UI sem
visão computacional; `media` adiciona MediaPipe/OpenCV/YOLO com os pesos embutidos.

---

## Limitações conhecidas

Declaradas aqui porque um sistema clínico que esconde os próprios limites é pior que
um sistema limitado. Detalhamento em
[§9 do relatório técnico](docs/relatorio_tecnico.md#9-lacunas-conhecidas).

- **Vídeo roda dentro do request**, sem fila — o ingress do Container Apps pode
  cortar sessões longas.
- **Arrays `.npz` moram em coluna binária do banco.** Funciona; não escala para vídeo.
- **Sem RBAC.** Qualquer usuário autenticado vê, edita e exclui qualquer paciente.
  São dois perfis fixos com senha compartilhada.
- **Sem App Insights/OpenTelemetry.** Custo e consumo de tokens do LLM são invisíveis.
- **Nenhuma métrica de IA medida** — sem WER da transcrição, sem
  sensibilidade/especificidade do alerta, sem taxa de aterramento do relatório. É a
  fase 2, e é o que separa este MVP de um piloto clínico.
- **Pesos COCO não detectam objeto clínico.** O que a detecção sustenta é `person` e
  mobiliário, e a proveniência não afirma além disso.

---

## Estrutura

```
src/health_buddy/
  schemas.py          # HealthEvent e o contrato canônico — a fronteira de fusão
  config.py           # um único Settings; modos resolvidos
  capabilities.py     # inventário do ambiente (doctor, /readyz, pipelines)
  errors.py           # a regra de não-fabricação, tipada
  vitals/             # tempo real: NEWS2, estatística robusta, ML online, política de alerta
  video/              # pose, cinemática, repetições, regras por YAML, zonas
  audio/              # decode, transcrição, biomarcadores acústicos
  prescriptions/      # extração e regras determinísticas
  fusion/             # late fusion explicável
  llm/                # relator e triador (nunca detector) + cerco de texto não confiável
  rag/                # aterramento em protocolos + guardrail de citações
  orchestrator/       # grafo LangGraph, nós, estado
  alerting/           # destinos, entrega com prova, retentativa
  store/              # SQLAlchemy Core, event store append-only, auditoria
  webapp/             # FastAPI + Jinja (SSR, sem build Node)
docs/                 # relatorio_tecnico.md, teleprompter.md, deploy_azure.md
infra/terraform/      # Azure
config/               # news2.yaml, fusion_weights.yaml, exercises/
```

Leitura recomendada em ordem: [`schemas.py`](src/health_buddy/schemas.py) →
[`vitals/stream_processor.py`](src/health_buddy/vitals/stream_processor.py) →
[`fusion/scoring.py`](src/health_buddy/fusion/scoring.py) →
[`orchestrator/graph.py`](src/health_buddy/orchestrator/graph.py).

O relatório técnico completo — decisões, trade-offs e o que ficou de fora — está em
**[`docs/relatorio_tecnico.md`](docs/relatorio_tecnico.md)**.

---

## Licença

MIT — ver [LICENSE](LICENSE).
