# Claude Code from Anthropic's own server, checked against the published checksum.
set -e
site=https://downloads.claude.ai/claude-code-releases
version=$(curl -fsSL --retry 3 "$site/latest")
echo "$version" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+' || { echo "The server gave no version number."; exit 1; }
[ "$INSTALLED" != "$version" ] || exit 10
checksum=$(curl -fsSL --retry 3 "$site/$version/manifest.json" | jq -r '.platforms["linux-x64"].checksum')
echo "$checksum" | grep -qxE '[0-9a-f]{64}' || { echo "The server gave no checksum for version $version."; exit 1; }
echo "Downloading Claude Code $version (326 MB)"
mkdir -p "$SHARED/bin"
curl -fsSL --retry 3 -o "$SHARED/bin/claude" "$site/$version/linux-x64/claude"
echo "$checksum  $SHARED/bin/claude" | sha256sum -c --quiet
chmod 755 "$SHARED/bin/claude"
"$SHARED/bin/claude" --version
echo "$version" > "$SHARED/.version"
