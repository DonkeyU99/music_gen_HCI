#!/usr/bin/env bash
# Install ACE-Step 1.5 (MIT, no login) into ./.ace with its own virtual environment.
# The ~10 GB of model weights download on the first `server.py` run, not here.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }

REPO=https://github.com/ACE-Step/ACE-Step-1.5
SHA=ca1e85fe9430179831e6bc6be790c332190a3866   # the commit this project was tested with
if [ ! -d .ace ]; then
  git init -q .ace
  git -C .ace remote add origin "$REPO"
  git -C .ace fetch -q --depth 1 origin "$SHA"
  git -C .ace checkout -q FETCH_HEAD
fi
(cd .ace && uv sync --python 3.12)
echo "Done. Start the app with:  .ace/.venv/bin/python server.py"
