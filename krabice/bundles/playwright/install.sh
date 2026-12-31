# The newest Playwright CLI with the Chromium that belongs to it, and a Node.js of its own, so it also works without Webdev.
# npm packages and Node.js are checked against their published checksums. Playwright downloads Chromium itself.
set -e
mkdir /tmp/playwright; cd /tmp/playwright
fetch() { curl -fsSL --retry 3 "$@"; }
number() { echo "$2" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?' || { echo "The server gave no version number for $1."; exit 1; }; }
node=$(fetch https://nodejs.org/dist/index.json | jq -r 'map(select(.lts)) | max_by(.version[1:] | split(".") | map(tonumber)).version[1:]')
number Node.js "$node"
fetch -o cli.json https://registry.npmjs.org/@playwright/cli/latest
cli=$(jq -r .version cli.json)
number "Playwright CLI" "$cli"
versions="$node $cli"
[ "$INSTALLED" != "$versions" ] || exit 10

echo "Downloading Node.js $node"
file=node-v$node-linux-x64.tar.xz
fetch -O "https://nodejs.org/dist/v$node/$file"
fetch "https://nodejs.org/dist/v$node/SHASUMS256.txt" | grep "  $file\$" > sums
sha256sum -c --quiet sums
mkdir -p "$SHARED/bin" "$SHARED/lib/node_modules"
tar xJf "$file" -C "$SHARED/lib" --strip-components=2 "node-v$node-linux-x64/bin/node"

echo "Downloading Playwright CLI $cli"
unpack() {  # the description of a package, and its folder
  fetch -o package.tgz "$(jq -r .dist.tarball "$1")"
  sum=$(jq -r '.dist.integrity | select(startswith("sha512-")) | .[7:]' "$1" | base64 -d | od -An -vtx1 | tr -d ' \n')
  echo "$sum  package.tgz" | sha512sum -c --quiet
  mkdir -p "$SHARED/lib/node_modules/$2"
  tar xzf package.tgz -C "$SHARED/lib/node_modules/$2" --strip-components=1
}
unpack cli.json @playwright/cli
for name in playwright playwright-core; do
  version=$(jq -r --arg name $name '.dependencies[$name]' cli.json)
  number $name "$version"
  fetch -o $name.json "https://registry.npmjs.org/$name/$version"
  unpack $name.json $name
done

echo "Downloading Chromium"
PLAYWRIGHT_BROWSERS_PATH="$SHARED/browsers" "$SHARED/lib/node" "$SHARED/lib/node_modules/playwright-core/cli.js" install --no-shell chromium
ln -s lib/node_modules/@playwright/cli/skills/playwright-cli "$SHARED/skill"

# Its Chromium is only for itself. Projects download the browsers of their own Playwright into the shared cache.
cat > "$SHARED/bin/playwright-cli" <<EOF
#!/bin/sh
export PLAYWRIGHT_BROWSERS_PATH="$SHARED/browsers" NO_UPDATE_NOTIFIER=1
exec "$SHARED/lib/node" "$SHARED/lib/node_modules/@playwright/cli/playwright-cli.js" "\$@"
EOF
chmod 755 "$SHARED/bin/playwright-cli"
"$SHARED/bin/playwright-cli" --version
echo "$versions" > "$SHARED/.version"
