#!/bin/zsh
set -eu
PIPELINE_DIR="${0:A:h}"
RIG_ROOT="${PIPELINE_DIR:h}"
exec "$RIG_ROOT/data/tools/rig-pipeline-web-venv/bin/python" "$PIPELINE_DIR/start.py"
