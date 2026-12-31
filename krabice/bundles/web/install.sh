# The newest Node.js with long-term support, npm, pnpm, Corepack for Yarn, Bun and Deno, checked against their published checksums.
set -e
mkdir /tmp/web; cd /tmp/web
fetch() { curl -fsSL --retry 3 "$@"; }
number() { echo "$2" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+' || { echo "The server gave no version number for $1."; exit 1; }; }
newest() { fetch -o "$1.json" "https://registry.npmjs.org/$2/latest"; number "$1" "$(version "$1")"; }
version() { jq -r .version "$1.json"; }
node=$(fetch https://nodejs.org/dist/index.json | jq -r 'map(select(.lts)) | max_by(.version[1:] | split(".") | map(tonumber)).version[1:]')
number Node.js "$node"
# Bun and Deno are single programs. These packages have only that, without the script that would look for it.
grep -qw avx2 /proc/cpuinfo || older=-baseline  # Bun has another program for older processors
newest npm npm; newest pnpm pnpm; newest corepack corepack; newest bun "@oven/bun-linux-x64$older"; newest deno @deno/linux-x64-glibc
versions="$node $(version npm) $(version pnpm) $(version corepack) $(version bun) $(version deno)"
[ "$INSTALLED" != "$versions" ] || exit 10

echo "Downloading Node.js $node"
file=node-v$node-linux-x64.tar.xz
fetch -O "https://nodejs.org/dist/v$node/$file"
fetch "https://nodejs.org/dist/v$node/SHASUMS256.txt" | grep "  $file\$" > sums
sha256sum -c --quiet sums
for name in npm pnpm corepack bun deno; do
  echo "Downloading $name $(version $name)"
  fetch -o $name.tgz "$(jq -r .dist.tarball $name.json)"
  sum=$(jq -r '.dist.integrity | select(startswith("sha512-")) | .[7:]' $name.json | base64 -d | od -An -vtx1 | tr -d ' \n')
  echo "$sum  $name.tgz" | sha512sum -c --quiet
done
echo "Unpacking Node.js, Bun, Deno and Corepack"
tar xJf "$file" -C "$SHARED" --strip-components=1 --exclude='*/share' --exclude='*/include' --exclude='*/*.md' --exclude='*/LICENSE'
tar xzf bun.tgz -C "$SHARED" --strip-components=1 package/bin/bun
tar xzf deno.tgz -C "$SHARED/bin" --strip-components=1 package/deno
ln -s bun "$SHARED/bin/bunx"
# Corepack's `yarn` runs the version of Yarn that a project asks for. npm would link its `pnpm` too, instead of the real one.
mkdir "$SHARED/lib/node_modules/corepack"
tar xzf corepack.tgz -C "$SHARED/lib/node_modules/corepack" --strip-components=1
for name in corepack yarn yarnpkg; do ln -s "../lib/node_modules/corepack/dist/$name.js" "$SHARED/bin/$name"; done
PATH="$SHARED/bin:$PATH"
echo "Installing npm and pnpm"
npm install -g --silent ./npm.tgz
npm install -g --silent --allow-scripts=pnpm ./pnpm.tgz
node --version; npm --version; pnpm --version; corepack --version; bun --version; deno --version
echo "$versions" > "$SHARED/.version"
