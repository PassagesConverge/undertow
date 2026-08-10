#!/bin/bash
# Builds a universal (arm64 + x86_64) undertow-audio-helper binary into
# resources/, for local dev builds and CI alike.
set -euo pipefail

cd "$(dirname "$0")"
OUT_DIR="../../resources"
mkdir -p "$OUT_DIR"

swiftc -O -parse-as-library -target arm64-apple-macos13 \
    AudioCapture.swift -o undertow-audio-helper-arm64 \
    -framework ScreenCaptureKit -framework CoreMedia -framework AppKit

swiftc -O -parse-as-library -target x86_64-apple-macos13 \
    AudioCapture.swift -o undertow-audio-helper-x86_64 \
    -framework ScreenCaptureKit -framework CoreMedia -framework AppKit

lipo -create undertow-audio-helper-arm64 undertow-audio-helper-x86_64 \
    -output "$OUT_DIR/undertow-audio-helper"
chmod +x "$OUT_DIR/undertow-audio-helper"

rm -f undertow-audio-helper-arm64 undertow-audio-helper-x86_64

echo "Built $OUT_DIR/undertow-audio-helper:"
lipo -info "$OUT_DIR/undertow-audio-helper"
