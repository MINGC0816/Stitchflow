#!/usr/bin/env bash
# Wait for the local embedding service (port 8791) to become ready.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/../.."
export PATH="$HOME/miniconda3/bin:$PATH"
conda run --no-capture-output -n stitch-main python -m scripts.maintenance.ensure_qwen_embedding --device cuda
