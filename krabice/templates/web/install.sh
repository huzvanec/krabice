# Node.js 26.15.1, npm 12.2.3 and pnpm 12.31.0, checked against the published checksums.
set -e
mkdir /tmp/web; cd /tmp/web
get() { echo "Downloading ${3##*/}"; curl -fsSL --retry 3 -o "$2" "$3"; echo "$1  $2" | "sha$4sum" -c --quiet; }
get 382e7f8a496c242fcfa2063d23d7904cb5b0629a6cb059e26548f047511e41ae node.txz \
  https://nodejs.org/dist/v26.15.1/node-v26.15.1-linux-x64.tar.xz 256
get a2f98d4517bbe89bdca7513a88e78f43a1fd66be1730eaea81f69e18d86d46f3f75d29762e8fdaf42d4de7f8d194b2ebb2a09e9bfa268067591e96796baca7d5 \
  npm.tgz https://registry.npmjs.org/npm/-/npm-12.2.3.tgz 512
get 90cdfee8c65ef9820815252693b0ca14d16bb15283fb5729d82b37dc33c46f69a0dc2539c0cca8a7f737a5a1e20a351d630611ce0809504f824daa7e36f4b9d0 \
  pnpm.tgz https://registry.npmjs.org/pnpm/-/pnpm-12.31.0.tgz 512
echo "Unpacking Node.js"
tar xJf node.txz -C "$SHARED" --strip-components=1 --exclude='*/share' --exclude='*/include' --exclude='*/*.md' --exclude='*/LICENSE'
PATH="$SHARED/bin:$PATH"
echo "Installing npm and pnpm"
npm install -g --silent ./npm.tgz
npm install -g --silent --allow-scripts=pnpm ./pnpm.tgz
node --version; npm --version; pnpm --version
