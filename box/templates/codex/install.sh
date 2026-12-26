set -e
npm install -g --prefix "$SHARED" @openai/codex
"$SHARED/bin/codex" --version
