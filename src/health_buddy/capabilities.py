"""Inventário de capacidades — o que este ambiente consegue fazer de verdade.

Existe para responder, em um lugar só e antes de qualquer requisição:
*"análise real de vídeo funciona nesta instalação? e transcrição? e o LLM?"*

Três consumidores:
- `health-buddy doctor` — diagnóstico de configuração no terminal;
- `GET /readyz` — readiness probe do Container Apps;
- os pipelines de mídia — para levantar `MediaAnalysisError` com a instrução
  exata em vez de degradar silenciosamente para dado sintético.

Uma capacidade combina duas coisas independentes: **dependência instalada**
(SDK/extra) e **provedor configurado** (chave/endpoint). As duas faltas têm
remediações diferentes, então são reportadas separadamente.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field

from health_buddy.config import Settings, get_settings


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):  # pragma: no cover - namespace quebrado
        return False


@dataclass
class Capability:
    """Uma função do sistema, com veredito e como consertar."""

    key: str
    label: str
    ok: bool
    detail: str
    remediation: str = ""
    # A falta impede o sistema de cumprir seu propósito clínico (verdito do `doctor`).
    required: bool = False
    # A falta impede atender requisições (readiness). Mais estrito que `required`:
    # rodar sem Azure Speech é uma instalação incompleta, não uma réplica quebrada.
    blocks_serving: bool = False

    @property
    def status(self) -> str:
        return "ok" if self.ok else ("erro" if self.required else "degradado")


@dataclass
class CapabilityReport:
    capabilities: list[Capability] = field(default_factory=list)
    production_problems: list[str] = field(default_factory=list)
    env: str = "development"
    database: str = ""

    def get(self, key: str) -> Capability | None:
        return next((c for c in self.capabilities if c.key == key), None)

    def is_ok(self, key: str) -> bool:
        cap = self.get(key)
        return bool(cap and cap.ok)

    @property
    def blocking(self) -> list[Capability]:
        return [c for c in self.capabilities if c.required and not c.ok]

    @property
    def degraded(self) -> list[Capability]:
        return [c for c in self.capabilities if not c.required and not c.ok]

    @property
    def ready(self) -> bool:
        """Sistema íntegro para o propósito clínico (usado pelo `doctor`)."""
        return not self.blocking

    @property
    def serving_ok(self) -> bool:
        """Readiness de infraestrutura: esta réplica consegue atender?

        Deliberadamente mais frouxo que `ready`. Uma instalação sem Azure Speech
        está incompleta (e `doctor` grita), mas continua servindo: entrega
        biomarcadores medidos e recusa transcrição com instrução. Derrubar a
        réplica por isso só esconderia o problema do operador.
        """
        return not any(c.blocks_serving and not c.ok for c in self.capabilities)

    def as_dict(self) -> dict:
        return {
            "ready": self.ready,
            "env": self.env,
            "database": self.database,
            "capabilities": [
                {
                    "key": c.key,
                    "label": c.label,
                    "status": c.status,
                    "detail": c.detail,
                    "remediation": c.remediation,
                }
                for c in self.capabilities
            ],
            "production_problems": self.production_problems,
        }


# --------------------------------------------------------------------------- #
# Sondas individuais
# --------------------------------------------------------------------------- #
_PIP_VIDEO = 'pip install "health-buddy[video]"'
_PIP_AUDIO = 'pip install "health-buddy[audio]"'
_PIP_AZURE = 'pip install "health-buddy[azure]"'


def _cap_pose(s: Settings) -> Capability:
    have = _installed("mediapipe") and _installed("cv2")
    return Capability(
        key="video_pose",
        label="Análise de vídeo (pose real)",
        ok=have,
        detail=(
            "MediaPipe + OpenCV instalados — vídeo enviado é analisado de fato."
            if have
            else "MediaPipe/OpenCV ausentes: upload de vídeo será REJEITADO (nunca substituído "
            "por sessão sintética)."
        ),
        remediation="" if have else _PIP_VIDEO,
        required=True,
    )


def _cap_video_objects(s: Settings) -> Capability:
    """Detecção de objetos. Não é `required`: a pose funciona sem ela.

    Vale menos pelo catálogo de objetos (COCO não conhece objeto clínico) e mais
    por detectar **duas pessoas no quadro** — situação em que ROM e simetria da
    pose deixam de ser medição do paciente.
    """
    have = _installed("ultralytics")
    return Capability(
        key="video_objects",
        label="Detecção de objetos no vídeo (YOLOv8)",
        ok=have,
        detail=(
            f"ultralytics instalado · pesos '{s.yolo_weights}'. Detecta pessoas e mobiliário "
            "(classes COCO) e sinaliza quando há mais de um sujeito no quadro."
            if have
            else "Sem ultralytics: a análise de pose continua válida, mas o vídeo não é checado "
            "quanto a múltiplos sujeitos no quadro (risco de ROM medido sobre corpos misturados)."
        ),
        remediation="" if have else _PIP_VIDEO,
        required=False,
    )


def _cap_audio_codecs(s: Settings) -> Capability:
    have = _installed("librosa") and _installed("soundfile")
    return Capability(
        key="audio_codecs",
        label="Áudio comprimido (mp3/m4a/webm/ogg)",
        ok=have,
        detail=(
            "librosa/soundfile instalados — qualquer formato comum é decodificável."
            if have
            else "Somente WAV PCM é decodificável (scipy). Outros formatos serão rejeitados."
        ),
        remediation="" if have else _PIP_AUDIO,
        # WAV cobre o gravador do navegador, então não é bloqueante.
        required=False,
    )


def _cap_speech(s: Settings) -> Capability:
    mode = s.speech_mode
    if mode == "azure":
        if not _installed("azure.cognitiveservices.speech"):
            return Capability(
                key="speech",
                label="Transcrição (Azure AI Speech)",
                ok=False,
                detail="Chaves do Azure Speech presentes mas o SDK NÃO está instalado — "
                "toda análise de áudio falharia.",
                remediation=_PIP_AZURE,
                required=True,
            )
        return Capability(
            key="speech",
            label="Transcrição (Azure AI Speech)",
            ok=True,
            detail=f"Azure Speech em {s.azure_speech_region or s.azure_speech_endpoint} "
            f"· idioma {s.azure_speech_language} · diarização ativa.",
        )
    if mode == "whisper":
        return Capability(
            key="speech",
            label="Transcrição (OpenAI Whisper)",
            ok=True,
            detail="Whisper transcreve de verdade, porém SEM diarização "
            "(médico/paciente não são separados).",
        )
    return Capability(
        key="speech",
        label="Transcrição",
        ok=False,
        detail="Nenhum provedor de fala configurado — áudio enviado não pode ser transcrito.",
        remediation="Defina AZURE_SPEECH_KEY + AZURE_SPEECH_REGION (recomendado) ou OPENAI_API_KEY.",
        required=True,
    )


def _cap_llm(s: Settings) -> Capability:
    mode = s.llm_mode
    if mode == "azure":
        missing = not _installed("langchain_openai")
        if missing:
            return Capability(
                key="llm",
                label="LLM (Azure OpenAI)",
                ok=False,
                detail="Azure OpenAI configurado mas langchain-openai não está instalado.",
                remediation='pip install "health-buddy[llm]"',
                required=False,
            )
        if s.azure_use_managed_identity and not _installed("azure.identity"):
            return Capability(
                key="llm",
                label="LLM (Azure OpenAI · Managed Identity)",
                ok=False,
                detail="AZURE_USE_MANAGED_IDENTITY=true mas azure-identity não está instalado.",
                remediation=_PIP_AZURE,
                required=False,
            )
        auth = "Managed Identity" if s.azure_use_managed_identity else "chave"
        return Capability(
            key="llm",
            label="LLM (Azure OpenAI)",
            ok=True,
            detail=f"deployment '{s.azure_openai_deployment}' · api {s.azure_openai_api_version} "
            f"· auth por {auth}.",
        )
    if mode == "openai":
        return Capability(
            key="llm",
            label="LLM (OpenAI público)",
            ok=True,
            detail=f"modelo {s.llm_model}. Para dado de saúde, migrar para Azure OpenAI + BAA.",
        )
    return Capability(
        key="llm",
        label="LLM",
        ok=False,
        detail="Sem LLM: as análises saem no formato determinístico (íntegro e auditável, "
        "mas sem redação clínica).",
        remediation="Defina AZURE_OPENAI_ENDPOINT + AZURE_OPENAI_DEPLOYMENT, ou OPENAI_API_KEY.",
        required=False,
    )


def _cap_language(s: Settings) -> Capability:
    if s.language_mode == "azure":
        if not _installed("azure.ai.textanalytics"):
            return Capability(
                key="language",
                label="NLP clínico (Text Analytics for Health)",
                ok=False,
                detail="Endpoint do AI Language configurado mas o SDK não está instalado.",
                remediation=_PIP_AZURE,
                required=True,
            )
        return Capability(
            key="language",
            label="NLP clínico (Text Analytics for Health)",
            ok=True,
            detail=f"TA4H em '{s.azure_language_code}' (atenção: pt é PREVIEW no serviço).",
        )
    return Capability(
        key="language",
        label="NLP clínico",
        ok=False,
        detail="Léxico local pt-BR sobre a transcrição real (extração mais pobre, "
        "porém sem dado inventado).",
        remediation="Defina AZURE_LANGUAGE_ENDPOINT + AZURE_LANGUAGE_KEY para entidades clínicas.",
        required=False,
    )


def _cap_alerting(s: Settings) -> Capability:
    """O requisito é notificar a equipe médica, não registrar que houve alerta.

    Por isso `required=True`: sem destino externo o sistema detecta corretamente e
    não avisa ninguém — falha silenciosa de propósito clínico, que é exatamente o
    que este inventário existe para expor.
    """
    email_ok = bool(s.alert_smtp_host and s.alert_email_to)
    destinations = [
        name
        for name, on in (("webhook", bool(s.alert_webhook_url)), ("e-mail", email_ok), ("console", s.alert_console))
        if on
    ]
    if s.alerting_configured:
        return Capability(
            key="alerting",
            label="Alerta para a equipe médica",
            ok=True,
            detail=f"destinos: {', '.join(destinations)} · banda mínima "
            f"{s.alert_min_band.upper()} · {s.alert_attempts} tentativa(s), "
            f"timeout {s.alert_timeout_s:g}s. Cada entrega é registrada em alert_deliveries.",
        )
    only_console = " Console ligado grava só no stdout do container." if s.alert_console else ""
    return Capability(
        key="alerting",
        label="Alerta para a equipe médica",
        ok=False,
        detail="Nenhum destino externo configurado: o alerta é detectado, auditado e mostrado "
        f"na tela, mas a equipe médica NÃO é notificada.{only_console}",
        remediation="Defina ALERT_WEBHOOK_URL (Teams/Slack) ou ALERT_SMTP_HOST + ALERT_EMAIL_TO.",
        required=True,
    )


def _cap_stream_ml(s: Settings) -> Capability:
    have = _installed("river")
    return Capability(
        key="stream_ml",
        label="ML de anomalia em streaming (river)",
        ok=have,
        detail="HalfSpaceTrees ativo como terceira camada."
        if have
        else "Sem river: detecção segue com NEWS2 + estatística robusta (2 camadas).",
        remediation="" if have else 'pip install "health-buddy[stream]"',
        required=False,
    )


def _cap_database(s: Settings) -> Capability:
    url = s.sqlalchemy_url
    if s.db_is_sqlite:
        in_memory = ":memory:" in url
        return Capability(
            key="database",
            label="Persistência",
            ok=not in_memory,
            detail=(
                "SQLite em memória — TUDO é perdido no restart. Aceitável só em teste."
                if in_memory
                else "SQLite em arquivo: persiste no restart, mas NÃO suporta múltiplas réplicas."
            ),
            remediation="Defina DATABASE_URL=postgresql+psycopg://... para escalar horizontalmente.",
            required=in_memory,
        )
    if not _installed("psycopg"):
        return Capability(
            key="database",
            label="Persistência (Postgres)",
            ok=False,
            detail="DATABASE_URL aponta para Postgres mas o driver psycopg não está instalado.",
            remediation='pip install "health-buddy[postgres]"',
            required=True,
            # Sem driver não há como abrir conexão: a réplica não pode atender.
            blocks_serving=True,
        )
    return Capability(
        key="database",
        label="Persistência (Postgres)",
        ok=True,
        detail="Postgres configurado — estado compartilhado entre réplicas.",
    )


_PROBES = (
    _cap_database,
    _cap_llm,
    _cap_speech,
    _cap_pose,
    _cap_video_objects,
    _cap_audio_codecs,
    _cap_language,
    _cap_alerting,
    _cap_stream_ml,
)


def report(settings: Settings | None = None) -> CapabilityReport:
    """Monta o inventário completo. Sem efeitos colaterais e sem rede."""
    s = settings or get_settings()
    rep = CapabilityReport(
        capabilities=[probe(s) for probe in _PROBES],
        production_problems=s.production_problems() if s.is_production else [],
        env=s.env,
        database=_redact(s.sqlalchemy_url),
    )
    return rep


def _redact(url: str) -> str:
    """Esconde credenciais embutidas na URL antes de logar/expor."""
    if "@" not in url or "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"


def require(key: str, settings: Settings | None = None) -> None:
    """Levanta `MediaAnalysisError` se a capacidade não estiver disponível.

    Usada pelos pipelines antes de tocar na mídia do usuário: melhor recusar com
    instrução do que produzir número inventado.
    """
    from health_buddy.errors import MediaAnalysisError

    cap = report(settings).get(key)
    if cap is None or cap.ok:
        return
    raise MediaAnalysisError(cap.detail, remediation=cap.remediation)
