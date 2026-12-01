FROM node:22.23.1-bookworm-slim AS node
FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && apt-get update && apt-get install -y --no-install-recommends chromium ffmpeg libgl1 libglib2.0-0 libgomp1 tini ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @worldlabsai/cli@0.6.0
WORKDIR /opt/rig
COPY rig-pipeline/pyproject.toml rig-pipeline/README.md rig-pipeline/requirements-linux.txt /tmp/rig-build/
RUN pip install --no-cache-dir torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r /tmp/rig-build/requirements-linux.txt
COPY rig-pipeline/deploy/download_models.py /tmp/download_models.py
RUN python /tmp/download_models.py
COPY viewer/package.json viewer/package-lock.json ./viewer/
RUN npm ci --prefix viewer --omit=dev
COPY rig-pipeline ./rig-pipeline
COPY reconstruction ./reconstruction
COPY viewer/app ./viewer/app
RUN pip install --no-cache-dir './rig-pipeline[api,worker]' \
 && ln -s /data /opt/rig/data
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/rig/reconstruction \
    RIG_PROJECT_ROOT=/opt/rig RIG_PIPELINE_DATA=/data/rig-pipeline \
    RIG_PROCESSING_PYTHON=/usr/local/bin/python RIG_PIPELINE_CHROME=/usr/bin/chromium \
    RIG_CHROME=/usr/bin/chromium RIG_RENDER_BACKEND=swiftshader \
    TORCH_HOME=/opt/models/torch HF_HOME=/opt/models/huggingface \
    OPENCV_IO_ENABLE_OPENEXR=1 TMPDIR=/data/tmp
EXPOSE 8008
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "-m", "rig_pipeline.service"]
