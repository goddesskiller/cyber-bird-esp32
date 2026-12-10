#!/usr/bin/env bash
# Build the Waveshare firmware and package one merged 0x0 image for Web Serial.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/web/static/firmware"
ENV_NAME="waveshare-amoled-2-16"
ID="waveshare-amoled-2-16"
NAME="微雪 ESP32-S3-Touch-AMOLED-2.16"
IMAGE="lyrebird-$ID.bin"
BUILD="$ROOT/.pio/build/$ENV_NAME"

if [ -x "$ROOT/.venv/bin/pio" ]; then
  DEFAULT_PIO="$ROOT/.venv/bin/pio"
  DEFAULT_PYTHON="$ROOT/.venv/bin/python"
else
  DEFAULT_PIO="$(command -v pio || echo "$HOME/.platformio/penv/bin/pio")"
  DEFAULT_PYTHON="$(command -v python3)"
fi
PIO="${PIO:-$DEFAULT_PIO}"
PYTHON="${PYTHON:-$DEFAULT_PYTHON}"
ESPTOOL="${ESPTOOL:-$HOME/.platformio/packages/tool-esptoolpy/esptool.py}"

[ -f "$ESPTOOL" ] || { echo "missing: $ESPTOOL" >&2; exit 1; }
if [ -n "${PERCH_RELEASE_VERSION:-}" ]; then
  VERSION="$PERCH_RELEASE_VERSION"
else
  VERSION="$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)"
fi

mkdir -p "$OUT"
rm -f "$OUT"/lyrebird-fire.bin "$OUT"/lyrebird-cores3.bin \
      "$OUT"/manifest-fire.json "$OUT"/manifest-cores3.json

WORLD_ASSET="$ROOT/assets/bird-maps/world.rgb565"
WORLD_SHA256="3e6220113df23219e26f94def17a0d5393558c52fbd985faf0135acf2a9861bd"
if [ ! -f "$WORLD_ASSET" ]; then
  mkdir -p "$(dirname "$WORLD_ASSET")"
  if [ -f "$ROOT/.superpowers/birdnet-cache/birds/world.rgb565" ]; then
    cp "$ROOT/.superpowers/birdnet-cache/birds/world.rgb565" "$WORLD_ASSET"
  else
    if [ -x "$ROOT/.venv/bin/python" ]; then
      WORLD_PYTHON="$ROOT/.venv/bin/python"
    else
      WORLD_PYTHON="$PYTHON"
    fi
    "$WORLD_PYTHON" "$ROOT/tools/natural_earth_world.py" --output "$WORLD_ASSET"
  fi
fi
"$PYTHON" -c 'import hashlib,sys,zlib; data=open(sys.argv[1],"rb").read(); assert len(data)==184320, "world size mismatch"; assert hashlib.sha256(data).hexdigest()==sys.argv[2], "world SHA256 mismatch"; assert f"{zlib.crc32(data)&0xffffffff:08x}"=="f300e9b3", "world CRC mismatch"' \
  "$WORLD_ASSET" "$WORLD_SHA256"

echo "==> building $ENV_NAME"
"$PIO" run -e "$ENV_NAME" -d "$ROOT"

"$PYTHON" "$ESPTOOL" --chip esp32s3 merge_bin \
  -o "$OUT/$IMAGE" \
  --flash_mode keep --flash_freq keep --flash_size keep \
  0x0         "$BUILD/bootloader.bin" \
  0x8000      "$BUILD/partitions.bin" \
  0x10000     "$BUILD/firmware.bin"

cat > "$OUT/manifest-$ID.json" <<EOF
{
  "name": "Lyrebird — $NAME",
  "version": "$VERSION",
  "new_install_prompt_erase": false,
  "builds": [
    {
      "chipFamily": "ESP32-S3",
      "parts": [{ "path": "$IMAGE", "offset": 0 }]
    }
  ]
}
EOF

cat > "$OUT/firmware.json" <<EOF
{
  "version": "$VERSION",
  "boards": [
    {
      "id": "$ID",
      "name": "$NAME",
      "chip": "esp32s3",
      "chipFamily": "ESP32-S3",
      "image": "$IMAGE",
      "imageOffset": 0
    }
  ]
}
EOF

echo "$OUT/$IMAGE ($(du -h "$OUT/$IMAGE" | cut -f1))"
echo "done — version $VERSION"
