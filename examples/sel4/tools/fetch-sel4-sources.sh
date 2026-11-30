#!/usr/bin/env bash
# Fetches the seL4 sources the examples build from, at the commits of the seL4 17.0.0 release manifest
# (seL4/sel4test-manifest, tag 17.0.0), into <dest> in the manifest's layout (kernel/, tools/, projects/), plus
# sDDF 0.7.0 (au-ts/sddf, tag 0.7.0) in projects/sddf for the sDDF examples.
# git checks every commit by its hash. The folders hold plain files without .git: musllibc's build copies its own
# folder with `cp -a` and then runs `rm -f src/.git`, which fails on a .git directory. Already fetched folders whose
# .pin file names the same commit are kept. Run in the workspace environment (for git):
#   pixi run bash tools/fetch-sel4-sources.sh <dest>
set -euo pipefail
dest=${1:?usage: fetch-sel4-sources.sh <dest>}
mkdir -p "$dest"
dest=$(cd "$dest" && pwd)
# folder | repository | commit
pins="
kernel|https://github.com/seL4/seL4.git|62e345c240a15671484530b4e6e069ce266c28d7
tools/seL4|https://github.com/seL4/seL4_tools.git|6493e0c6fab360eb81a8115a49c9ca7bc280c48a
tools/nanopb|https://github.com/nanopb/nanopb.git|cad3c18ef15a663e30e3e43e3a752b66378adec1
projects/musllibc|https://github.com/seL4/musllibc.git|b0005f86fecbd6d0257b15363a5b013446914265
projects/sel4runtime|https://github.com/seL4/sel4runtime.git|86489cf6efab9f314964e79468c036e9035394c7
projects/seL4_libs|https://github.com/seL4/seL4_libs.git|262a34dcb2f3285be01df9e5404d911132d567a6
projects/util_libs|https://github.com/seL4/util_libs.git|ef49a397b7044fc38b609a99a8c6265a97913b8e
projects/sel4_projects_libs|https://github.com/seL4/sel4_projects_libs.git|b9137c0d905ce966a02b1c9a0c6c0e4beb48223b
projects/sel4test|https://github.com/seL4/sel4test.git|f27e4f4cdd020ef9b37f15ded76a3b38477761f0
projects/sddf|https://github.com/au-ts/sddf.git|650ace5dba984f5d9c7dd1a005648ff7b40655f7
"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/sel4-src.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
for line in $pins; do
  IFS='|' read -r path url sha <<< "$line"
  # a malformed entry must never make "$dest/$path" the destination itself (it is replaced with rm -rf below)
  if [[ ! "$path" =~ ^[A-Za-z0-9_][A-Za-z0-9_./-]*$ || "$path" == *..* || ! "$sha" =~ ^[0-9a-f]{40}$ || -z "$url" ]]; then
    echo "fetch-sel4-sources.sh: bad pin entry: $line" >&2
    exit 1
  fi
  target="$dest/$path"
  if [ "$(cat "$target/.pin" 2>/dev/null)" = "$sha" ]; then echo "have $path"; continue; fi
  repo="$scratch/$(echo "$path" | tr / _).git"
  git init -q --bare "$repo"
  git --git-dir="$repo" fetch -q --depth 1 "$url" "$sha"
  got=$(git --git-dir="$repo" rev-parse FETCH_HEAD)
  if [ "$got" != "$sha" ]; then echo "$path: fetched $got, expected $sha" >&2; exit 1; fi
  rm -rf "$target.part" && mkdir -p "$target.part"
  git --git-dir="$repo" --work-tree="$target.part" checkout -q -f FETCH_HEAD -- .
  echo "$sha" > "$target.part/.pin"
  rm -rf "$target" && mv "$target.part" "$target"
  echo "got  $path ${sha:0:12}"
done
