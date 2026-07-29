# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Idioma

Código, docstrings, comentários, mensagens de erro, log e UI são em **pt-BR**. Mantenha.
Símbolos são em inglês (`HealthEvent`, `analyze_video`); o texto humano, em português.

## Comandos

```bash
# ambiente
pip install -e ".[stream,llm,web,dev]"   # núcleo + orquestração + UI + testes
pip install -e ".[all]"                  # tudo, inclusive visão (~1 GB)

# PRIMEIRO comando em qualquer ambiente novo — diz o que funciona e o que falta
python -m health_buddy.cli doctor        # exit 1 se falta capacidade `required`
python -m health_buddy.cli doctor --json # mesma informação para CI

python -m health_buddy.cli web           # UI em http://127.0.0.1:8000
python -m health_buddy.cli vitals        # núcleo de tempo real (replay) + latência
python -m health_buddy.cli demo          # caso multimodal no terminal + HITL + entrega de alerta

pytest -q                                             # suíte inteira
pytest tests/test_no_fabrication.py -q                # um arquivo
pytest tests/test_config.py::test_force_mock_disables_every_provider -q   # um teste
ruff check src tests

docker compose up                         # Postgres + app em :8501
docker build -t hb:app .                  # alvo `app` (default): API+UI, SEM visão
docker build -t hb:media --target media . # + MediaPipe/OpenCV/YOLO (pesos embutidos)

cd infra/terraform && terraform init -backend=false && terraform validate && terraform fmt -recursive
```

`GET /healthz` é liveness (processo vivo). `GET /readyz` é readiness e devolve as mesmas
capacidades do `doctor` em JSON — use para inspecionar um container em execução.
Deploy no Azure: [`docs/deploy_azure.md`](docs/deploy_azure.md).

## A regra que governa tudo: não fabricar dado clínico

Vive em `src/health_buddy/errors.py`, é aplicada por `capabilities.require(key)` e
declarada ao usuário pelo dict `provenance` de cada análise.

- **Degradar é permitido**: processar a entrada **real** com algoritmo mais pobre
  (léxico pt-BR em vez de TA4H; relatório determinístico em vez de LLM) — desde que
  apareça em `provenance` e num aviso na tela.
- **Substituir é proibido**: trocar waveform/landmarks/CSV/prescrição do paciente por
  dado sintético. Nesse caso `raise MediaAnalysisError(msg, remediation=...)`; a rota
  converte em erro visível e nada é gravado.
- Dado sintético só existe atrás dos botões "analisar exemplo", com `demo=True`, marcado
  na UI e desligável por `ALLOW_SYNTHETIC_EXAMPLES=false`.

**A família de bugs que este projeto persegue** é mais ampla que inventar número: é
qualquer coisa que faça a tela afirmar mais do que o sistema sabe. Casos já corrigidos,
todos com teste de regressão:

| Sintoma | Por que é a mesma classe |
|---|---|
| `except Exception: pass` num caminho de análise | Falha invisível vira "nenhuma anomalia" |
| CSV truncado em silêncio | O painel afirma cobertura que não teve |
| Alerta enviado a um webhook fora do ar sem registro | "Alerta disparado" ≠ "equipe avisada" |
| Linha de prescrição ilegível descartada | Ausência de achado numa linha não lida não é ausência de risco |
| ROI em `0..1` recebendo bbox em pixels | Monitor que nunca dispara é indistinguível de "sem anomalia" |
| Limiar de imobilidade na unidade errada | Monitor que sempre dispara também não informa nada |

Ao mexer no código: preencha `provenance` em toda análise nova, degrade **e logue** (ver
`_degrade()` em `llm/analysis.py`), e trate `tests/test_no_fabrication.py` como guarda —
se uma alteração exige mudá-lo, isso é sinal de regressão, não de teste desatualizado.

## Arquitetura

### Duas entradas, um núcleo

1. **Webapp** (`webapp/services.py`): `AnalysisService`, singleton de módulo `REGISTRY`.
   Um `analyze_video/audio/vitals/prescriptions` por modalidade, cada um gravando um
   `AnalysisRun` (eventos + `view` para o template + `provenance` + arrays `.npz`) via
   `store/repository.py`.
2. **Orquestrador LangGraph** (`orchestrator/graph.py`): entra na **fusão**.
   `AnalysisService.fuse()` reconstrói o bundle a partir das análises **persistidas** —
   por isso os arrays vão para o banco — e invoca o grafo:

   ```
   ingest → fan-out(vitals|video|audio|prescription) → signal_store (fan-in)
          → fusion → triage(LLM) → guardrails → route_by_risk
          → {alerting → human_review} | log_audit → END
   ```

`HealthEvent` (`schemas.py`) é a **fronteira única** entre modalidades. O `EventStore`
(`store/event_store.py`) é append-only por contrato — sem UPDATE, sem DELETE.

### Assimetria deliberada

Vitais são **tempo real** (NEWS2 + MAD/EWMA/Hampel + `river` HalfSpaceTrees, latência
ingestão→alerta medida). Vídeo, áudio e prescrições são **batch**. Não "conserte" essa
assimetria — é decisão de custo/latência documentada em `docs/relatorio_tecnico.md` §5.

O **LLM é relator e triador, nunca detector**: recebe apenas eventos estruturados, é
aterrado por RAG e passa por guardrail de citações. O disparo do alerta é determinístico
(`fusion/scoring.py` + política em `vitals/stream_processor.py`).

**Texto de terceiros nunca entra cru no prompt.** A transcrição é entrada de usuário:
`llm/analysis.fence_untrusted()` a cerca com nonce e o system informa que aquilo é dado,
nunca instrução. A contenção real é arquitetural — escore e disparo não passam pelo LLM.

### Alerta: disparar ≠ notificar

`alerting/factory.build_sinks()` monta os destinos da configuração (`ALERT_*`), e
`alerting/dispatch.AlertDispatcher` entrega com timeout, retenta e grava cada tentativa em
`alert_deliveries`. O dispatcher **nunca levanta** para o grafo: perder a análise clínica
porque um webhook caiu troca um problema por um pior. Sem destino, a capacidade `alerting`
é reportada como **erro** — detectar sem notificar é falha de propósito clínico.

### Configuração: uma superfície só

`config.py` tem um único `Settings` (pydantic-settings, lê `.env`). Regras:

- **Leia o modo resolvido, não a credencial**: `settings.llm_mode` / `speech_mode` /
  `language_mode` devolvem `azure|openai|whisper|off` já resolvendo `auto`. Código de
  feature não deve checar `azure_speech_key` diretamente.
- Prefixo `HB_` só em `HB_ENV`, `HB_SECRET_KEY` e nos overrides de diretório
  (`HB_CONFIG_DIR`/`HB_DATA_DIR`/`HB_ARTIFACTS_DIR`). O resto usa o nome do provedor
  (`AZURE_OPENAI_ENDPOINT`, `DATABASE_URL`, `DEMO_PASSWORD`, `ALERT_WEBHOOK_URL`).
- `_check_coherence` rejeita env incoerente na **construção** (provider explícito sem
  credencial → `ValueError`); `require_production_ready()` aborta a subida em
  `HB_ENV=production` com segredo default.
- **`get_settings()` é `lru_cache`.** Mudar env depois do primeiro import não tem efeito —
  use `reload_settings()`. É por isso que `tests/conftest.py` define
  `FORCE_MOCK_SERVICES`/`DATABASE_URL`/`SEED_DEMO_PATIENTS` no topo do módulo, antes de
  qualquer import de `health_buddy`.

### Capacidades: `required` ≠ `blocks_serving`

`capabilities.py` inventaria o ambiente e alimenta `doctor`, `/readyz` e os pipelines.
Duas flags distintas em `Capability`, por motivo real:

- `required=True` → impede o propósito clínico (falta MediaPipe; nenhum destino de
  alerta). Derruba o **veredito do doctor**, mas o app continua servindo.
- `blocks_serving=True` → impede atender requisição (driver `psycopg` ausente com
  `DATABASE_URL` de Postgres). Só isso faz `/readyz` responder 503.

Instalação incompleta não é réplica quebrada. Não colapse as duas.

### Persistência: um schema, dois bancos

`store/db.py` — SQLAlchemy **Core** (não ORM), mesmo schema em SQLite e PostgreSQL.
Três armadilhas:

- **Resolva o engine por chamada.** `EventStore`, `AuditTrail` e `PatientRepository`
  expõem `_engine` como `@property` chamando `get_engine()`. Guardar o engine em
  `__init__` quebra objetos de vida longa (o `REGISTRY`) quando o cache é invalidado.
- **Nunca chame `dispose_engines()` num app rodando.** Em SQLite `:memory:` o
  `StaticPool` *é* o banco: descartá-lo apaga as tabelas. O `lifespan` em
  `webapp/main.py` não o chama, de propósito, com comentário explicando.
- **Passe tudo por `jsonable()` antes de gravar em coluna JSON.** As métricas voltam como
  `np.float64`/`np.ndarray`, que o driver rejeita; `jsonable()` também converte NaN/inf
  em `None`.

### Unidades, quando o vídeo encontra a estatística

Dois espaços de coordenada convivem e confundi-los produz monitor silencioso:

- **`ROIMonitor` usa polígono normalizado `0..1`**; o YOLO devolve pixels. Sempre passe
  por `zone_monitor.normalize_bbox()` — `detect_with_yolo` já normaliza.
- **`MovementMonitor` recebe a unidade no construtor.** `activity` de CSV está em
  eventos/janela (limiar ~1.0); o índice de `activity_from_landmarks` está em fração de
  quadro por segundo (limiar `LANDMARK_STILL_THRESHOLD`, 0.01). O limiar errado marca
  todo vídeo como imóvel.

## Cuidados ao testar

A suíte roda **offline** (`FORCE_MOCK_SERVICES=true`) e em SQLite `:memory:`. Settings
customizadas em teste: `Settings(_env_file=None, database_url="sqlite+pysqlite:///:memory:", ...)`
— a mesma URL reaproveita o engine em memória da suíte.

`StreamProcessor` é caro: ~1 s só para instanciar o `HalfSpaceTrees` e ~6 s por corrida de
120 amostras. **Não** faça loop de `analyze_vitals` em teste — vá direto em
`PatientRepository.save_run` e, para exercitar limite de histórico, use
`monkeypatch.setattr(repository, "_HISTORY_LIMIT", 3)`.

`[tool.ruff]` só define `line-length`/`target-version`, logo valem as regras default
(E,F). A árvore carrega `# noqa` de regras mais amplas (S105, SIM115, PLR0124, BLE001) de
uma execução manual mais rígida — preserve esses comentários e a justificativa ao lado.

## Lacunas conhecidas (não presuma que funcionam)

Documentadas em `docs/relatorio_tecnico.md` §9 e `docs/deploy_azure.md`:

- **Vídeo roda dentro do request**, sem fila; o ingress do Container Apps pode cortar.
- **Arrays `.npz` moram em coluna binária do banco** — funciona, não escala para vídeo.
- **Sem RBAC**: qualquer usuário autenticado vê, edita e exclui qualquer paciente
  (`webapp/security.py` tem dois perfis fixos, senha por `DEMO_PASSWORD`).
- **Sem App Insights/OpenTelemetry**; custo e tokens de LLM são invisíveis.
- **Nenhuma métrica de IA medida**: sem WER de STT, sem sensibilidade/especificidade do
  alerta, sem taxa de aterramento do relatório. É a fase 2 do plano.
- **Pesos COCO não detectam objeto clínico** (bengala, andador, suporte de soro). O que a
  detecção sustenta é `person` e mobiliário — está declarado em `video/scene.py` e na
  proveniência, e não deve ser afirmado além disso.
