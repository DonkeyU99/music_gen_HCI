#!/usr/bin/env bash
# Install Stable Audio 3 into ./.sa3 with its own virtual environment (optional engine).
# The weights are gated on Hugging Face: before the first run, accept the license on
#   https://huggingface.co/stabilityai/stable-audio-3-small-music
# and log in with a token that can read gated repos:   .sa3/.venv/bin/hf auth login
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }

REPO=https://github.com/Stability-AI/stable-audio-3
SHA=790793b89ddceea612be9ce42ff6830d18f6fa57   # the commit this project was tested with
if [ ! -d .sa3 ]; then
  git init -q .sa3
  git -C .sa3 remote add origin "$REPO"
  git -C .sa3 fetch -q --depth 1 origin "$SHA"
  git -C .sa3 checkout -q FETCH_HEAD
fi
(cd .sa3 && uv sync)
echo "Done. After the Hugging Face login, start the app with:  .sa3/.venv/bin/python server.py --engine sa3"
