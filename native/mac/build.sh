#!/bin/bash
# Builds a universal (arm64 + x86_64) lanesong-audio-helper binary into
# resources/, for local dev builds and CI alike.
set -euo pipefail

cd "$(dirname "$0")"
OUT_DIR="../../resources"
mkdir -p "$OUT_DIR"

swiftc -O -parse-as-library -target arm64-apple-macos13 \
    AudioCapture.swift -o lanesong-audio-helper-arm64 \
    -framework ScreenCaptureKit -framework CoreMedia -framework AppKit

swiftc -O -parse-as-library -target x86_64-apple-macos13 \
    AudioCapture.swift -o lanesong-audio-helper-x86_64 \
    -framework ScreenCaptureKit -framework CoreMedia -framework AppKit

lipo -create lanesong-audio-helper-arm64 lanesong-audio-helper-x86_64 \
    -output "$OUT_DIR/lanesong-audio-helper"
chmod +x "$OUT_DIR/lanesong-audio-helper"

rm -f lanesong-audio-helper-arm64 lanesong-audio-helper-x86_64

echo "Built $OUT_DIR/lanesong-audio-helper:"
lipo -info "$OUT_DIR/lanesong-audio-helper"
