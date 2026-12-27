# uv 0.14.0, checked against the published checksum. Python itself is in every krabice.
set -e
echo "Downloading uv"
curl -fsSL --retry 3 -o /tmp/uv.tgz https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz
echo "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9  /tmp/uv.tgz" | sha256sum -c --quiet
mkdir -p "$SHARED/bin"
tar xzf /tmp/uv.tgz -C "$SHARED/bin" --strip-components=1
"$SHARED/bin/uv" --version
