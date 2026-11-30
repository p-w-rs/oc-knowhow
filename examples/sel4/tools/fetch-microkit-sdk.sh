#!/usr/bin/env bash
# Downloads the Microkit SDK release for this computer (macOS or Linux, x86-64 or arm64) into <prefix>, checks its
# sha256 (the digests GitHub lists for the release assets) and unpacks it to <prefix>/microkit-sdk-<version>.
# Run inside the workspace environment (it uses its python): pixi run bash tools/fetch-microkit-sdk.sh <prefix>
set -euo pipefail
version=2.4.0
prefix=${1:?usage: fetch-microkit-sdk.sh <prefix>}
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) host=macos-aarch64; sha256=37b710257ac1f6e2a511d8acb7adb4d0953e3b8ac2f4c5ab3b021f81b1ecc094 ;;
  Darwin-x86_64) host=macos-x86-64; sha256=95274339dc96d5d711f1fd933945f36cd8dfafe857982037f669d18f184fb0f6 ;;
  Linux-x86_64) host=linux-x86-64; sha256=10bc305713965a01e52b6c7567cea4952b0cc4dde4befa2e6e72b8dce2715f6b ;;
  Linux-aarch64) host=linux-aarch64; sha256=1ec1006235995a7d100a2b08b2b60cac264b8685208659fa7829342dd37e9a67 ;;
  *) echo "fetch-microkit-sdk: no Microkit SDK for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
sdk="$prefix/microkit-sdk-$version"
if [ -x "$sdk/bin/microkit" ] && [ "$(cat "$sdk/VERSION" 2>/dev/null)" = "$version" ]; then
  echo "Microkit SDK $version already in $sdk"; exit 0
fi
mkdir -p "$prefix"
name="microkit-sdk-$version-$host.tar.gz"
tarball="$prefix/$name"
[ -f "$tarball" ] || curl -fsSL -o "$tarball.part" "https://github.com/seL4/microkit/releases/download/$version/$name"
[ -f "$tarball.part" ] && mv "$tarball.part" "$tarball"
got=$(python -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$tarball")
if [ "$got" != "$sha256" ]; then rm -f "$tarball"; echo "$name: sha256 $got, expected $sha256" >&2; exit 1; fi
rm -rf "$sdk.part" && mkdir -p "$sdk.part"
tar -xzf "$tarball" -C "$sdk.part" --strip-components=1
rm -rf "$sdk" && mv "$sdk.part" "$sdk" && rm -f "$tarball"
echo "Microkit SDK $version ($host) in $sdk"
