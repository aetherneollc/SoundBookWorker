#!/usr/bin/env bash
set -euo pipefail

version=4.7.2
root="$(cd "$(dirname "$0")/.." && pwd)"
cache="$root/.cache/godot-$version"
stamp="$cache/godot-bin-path"
if [[ -s "$stamp" ]]; then
  read -r cached < "$stamp"
  if [[ -x "$cached" ]]; then
    printf '%s\n' "$cached"
    exit 0
  fi
fi

mkdir -p "$cache"
binary="Godot_v${version}-stable_linux.x86_64"
archive="$cache/godot.zip"
target="$cache/godot-dist/$binary"
curl -fsSL --retry 5 --retry-delay 2 --max-time 300 \
  "https://github.com/godotengine/godot-builds/releases/download/${version}-stable/$binary.zip" \
  -o "$archive"
unzip -qo "$archive" "$binary" -d "$cache/godot-dist"
chmod +x "$target"
printf '%s\n' "$target" > "$stamp"
printf '%s\n' "$target"
