# The newest uv, checked against its published checksum. Python itself is in every krabice.
set -e
cd /tmp
site=https://github.com/astral-sh/uv/releases
version=$(curl -fsSL --retry 3 -o /dev/null -w '%{url_effective}' $site/latest | sed 's|.*/||')
echo "$version" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+' || { echo "The server gave no version number."; exit 1; }
[ "$INSTALLED" != "$version" ] || exit 10
echo "Downloading uv $version"
file=uv-x86_64-unknown-linux-gnu.tar.gz
curl -fsSL --retry 3 -O "$site/download/$version/$file"
curl -fsSL --retry 3 -o sum "$site/download/$version/$file.sha256"
grep -q "$file" sum
sha256sum -c --quiet sum
mkdir -p "$SHARED/bin"
tar xzf $file -C "$SHARED/bin" --strip-components=1
"$SHARED/bin/uv" --version
echo "$version" > "$SHARED/.version"
