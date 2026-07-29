# Health Buddy — imagem de produção para Azure Container Apps.
#
# Dois alvos:
#   --target app    (default) API + UI: Azure OpenAI/Speech/Language, Postgres, codecs de áudio.
#   --target media  app + visão computacional (MediaPipe/OpenCV) para analisar vídeo real.
#
# A separação existe porque MediaPipe + OpenCV somam ~1 GB: quem não analisa vídeo
# não paga por isso. A imagem `app` REJEITA upload de vídeo com instrução — nunca
# troca a gravação do paciente por dado sintético (ver src/health_buddy/errors.py).
#
#   docker build -t health-buddy:app .
#   docker build -t health-buddy:media --target media .

# ========================================================= deps do perfil app
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Cabeçalhos para compilar wheels que faltem (psycopg/soundfile em certas arquiteturas).
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src

# venv autocontido: copiado para a imagem final sem o toolchain de build.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip setuptools wheel \
    && /opt/venv/bin/pip install ".[prod]"

# ======================================================= deps do perfil media
FROM builder AS builder-media
RUN /opt/venv/bin/pip install ".[video]"

# Pesos do detector embutidos na imagem, de propósito: baixar em runtime não
# funciona num container sem saída para a internet, e a falha apareceria só na
# primeira análise de vídeo. Falha de download aqui aborta o build — melhor do que
# entregar uma imagem que promete detecção de objetos e não tem os pesos.
# `import ultralytics` puxa cv2, que precisa de libGL mesmo só para baixar o peso.
# Estas libs ficam no stage de build e não são copiadas para a imagem final.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ARG YOLO_MODEL=yolov8n.pt
ENV YOLO_CONFIG_DIR=/tmp/ultralytics
RUN mkdir -p /opt/models \
    && cd /opt/models \
    && /opt/venv/bin/python -c "from ultralytics import YOLO; YOLO('${YOLO_MODEL}')" \
    && test -f "/opt/models/${YOLO_MODEL}"

# ============================================================ runtime comum
FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    HB_CONFIG_DIR=/app/config \
    HB_DATA_DIR=/app/data \
    HB_ARTIFACTS_DIR=/app/artifacts \
    PORT=8501

# libgomp1: OpenMP de numpy/scipy. libsndfile1: leitura de áudio (soundfile).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY config ./config
COPY scripts ./scripts

# Usuário sem privilégio: processo que analisa mídia enviada não roda como root.
RUN useradd --create-home --uid 10001 healthbuddy \
    && mkdir -p /app/artifacts /app/data \
    && chown -R healthbuddy:healthbuddy /app

EXPOSE 8501

# Readiness real (banco + capacidades), não só "a porta abriu".
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os,sys,urllib.request; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8501')+'/readyz', timeout=4).status==200 else 1)"

CMD ["sh", "-c", "exec uvicorn health_buddy.webapp.main:app --host 0.0.0.0 --port ${PORT:-8501} --proxy-headers --forwarded-allow-ips='*'"]

# ============================================================= alvo: media
FROM runtime AS media
# Runtime do OpenCV headless (MediaPipe carrega GL/GLib mesmo sem tela).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder-media /opt/venv /opt/venv
COPY --from=builder-media /opt/models /opt/models
# Ultralytics grava config em $HOME; sem isso tenta escrever em diretório sem permissão.
ENV YOLO_WEIGHTS=/opt/models/yolov8n.pt \
    YOLO_CONFIG_DIR=/app/artifacts/ultralytics
USER healthbuddy

# ================================================ alvo: app (último = default)
FROM runtime AS app
COPY --from=builder /opt/venv /opt/venv
USER healthbuddy
