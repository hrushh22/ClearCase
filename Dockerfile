# ClearCase backend + the built frontend, for Render or any Docker host. Listens on $PORT (default 7860).
FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
# exact versions with hashes (backend/requirements.in lists the direct dependencies)
RUN pip install --no-cache-dir --require-hashes -r backend/requirements.txt
# Sentence-embedding model for chat retrieval (BAAI/bge-small-en-v1.5, MIT), pinned to the revision in app/embed.py
ARG EMBED_REVISION=5c38ec7c405ec4b44b94cc5a9bb96e735b38267a
ENV EMBED_MODEL_DIR=/opt/models/bge-small-en-v1.5
RUN python -c "from huggingface_hub import hf_hub_download as get; [get('BAAI/bge-small-en-v1.5', f, revision='${EMBED_REVISION}', local_dir='/opt/models/bge-small-en-v1.5') for f in ('onnx/model.onnx', 'tokenizer.json')]" \
    && rm -rf /opt/models/bge-small-en-v1.5/.cache /root/.cache
COPY --chown=user backend backend
COPY --chown=user scripts scripts
COPY --chown=user --from=web /web/dist frontend/dist
RUN mkdir -p /app/backend/data && chown -R user /app
USER user
# The fictional demo case, built now: OCR, extraction, X-Ray and the chat index. With a cold OCR cache this takes
# about 1 GB of memory, which a 512 MB host does not have; the server only copies the result into place on first
# start (app/prebuilt.py). No model keys exist at build time, so it matches the static demo on GitHub Pages.
RUN cd backend && python -m app.prebuilt
# the commit shown on /status and attached to traces (Render sets RENDER_GIT_COMMIT itself)
ARG GIT_COMMIT=
ENV GIT_COMMIT=${GIT_COMMIT}
# Out of the box the image is the public demo on the fictional case. For a firm's own Clio account set
# CLIO_SOURCE=live (PUBLIC_DEMO then does nothing). Secrets (Clio, Groq, FIRM_SIGNING_KEY_PEM, HF_TOKEN,
# PERSIST_DATASET...) come from the host's settings.
ENV CLIO_SOURCE=fixture \
    FIXTURE_CASE=demo \
    PUBLIC_DEMO=1 \
    DATABASE_URL=sqlite:///./backend/data/clearcase.db \
    SIGNING_KEY_PATH=./backend/data/firm_ed25519.pem \
    AUTO_SYNC_ON_START=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app/backend
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"7860\")}/api/health', timeout=4)"
# Render and most hosts pass the port in $PORT
CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
