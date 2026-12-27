# The newest Node.js with long-term support, npm and pnpm, checked against their published checksums.
set -e
mkdir /tmp/web; cd /tmp/web
fetch() { curl -fsSL --retry 3 "$@"; }
number() { echo "$2" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+' || { echo "The server gave no version number for $1."; exit 1; }; }
node=$(fetch https://nodejs.org/dist/index.json | jq -r 'map(select(.lts)) | max_by(.version[1:] | split(".") | map(tonumber)).version[1:]')
number Node.js "$node"
fetch -o npm.json https://registry.npmjs.org/npm/latest; npm=$(jq -r .version npm.json); number npm "$npm"
fetch -o pnpm.json https://registry.npmjs.org/pnpm/latest; pnpm=$(jq -r .version pnpm.json); number pnpm "$pnpm"
[ "$INSTALLED" != "$node $npm $pnpm" ] || exit 10

echo "Downloading Node.js $node"
file=node-v$node-linux-x64.tar.xz
fetch -O "https://nodejs.org/dist/v$node/$file"
fetch "https://nodejs.org/dist/v$node/SHASUMS256.txt" | grep "  $file\$" > sums
sha256sum -c --quiet sums
for name in npm pnpm; do
  echo "Downloading $name $(jq -r .version $name.json)"
  fetch -o $name.tgz "$(jq -r .dist.tarball $name.json)"
  sum=$(jq -r '.dist.integrity | select(startswith("sha512-")) | .[7:]' $name.json | base64 -d | od -An -vtx1 | tr -d ' \n')
  echo "$sum  $name.tgz" | sha512sum -c --quiet
done
echo "Unpacking Node.js"
tar xJf "$file" -C "$SHARED" --strip-components=1 --exclude='*/share' --exclude='*/include' --exclude='*/*.md' --exclude='*/LICENSE'
PATH="$SHARED/bin:$PATH"
echo "Installing npm and pnpm"
npm install -g --silent ./npm.tgz
npm install -g --silent --allow-scripts=pnpm ./pnpm.tgz
node --version; npm --version; pnpm --version
echo "$node $npm $pnpm" > "$SHARED/.version"
