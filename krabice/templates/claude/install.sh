set -e
npm install -g --prefix "$SHARED" --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code
"$SHARED/bin/claude" --version
