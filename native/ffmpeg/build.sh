#!/usr/bin/env bash
# macOS: Xcode command line tools, make, pkg-config, python3, curl.
# Windows: MSYS2 UCRT64 with GCC, make, pkgconf, Python, curl, tar, xz, diffutils.
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
repo_dir="$(cd "$script_dir/../.." && pwd)"
source "$script_dir/sources.env"
case "$(uname -s)" in
  Darwin) platform=mac; device=avfoundation; export MACOSX_DEPLOYMENT_TARGET=13.0 ;;
  MINGW64*|UCRT64*)
    if [[ "${MSYSTEM:-}" != UCRT64 ]]; then
      echo 'Use the MSYS2 UCRT64 shell and mingw-w64-ucrt-x86_64-gcc.' >&2
      exit 1
    fi
    platform=windows; device=dshow ;;
  *) echo 'Build on macOS or in MSYS2 UCRT64.' >&2; exit 1 ;;
esac
mkdir -p "$repo_dir/build/ffmpeg-downloads"
work_dir="$(mktemp -d "$repo_dir/build/ffmpeg-${platform}.XXXXXX")"
prefix="$work_dir/install"
cache="$repo_dir/build/ffmpeg-downloads"
fetch() {
  local url="$1" name="$2" digest="$3"
  if [[ ! -f "$cache/$name" ]]; then
    curl --fail --location --retry 3 "$url" -o "$cache/$name.partial"
    mv "$cache/$name.partial" "$cache/$name"
  fi
  python3 - "$cache/$name" "$digest" <<'PY'
import hashlib, pathlib, sys
actual = hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest()
if actual != sys.argv[2]:
    raise SystemExit(f"SHA256 mismatch: {sys.argv[1]}")
PY
}
fetch "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" "ffmpeg-$FFMPEG_VERSION.tar.xz" "$FFMPEG_SHA256"
fetch "https://downloads.xiph.org/releases/opus/opus-$OPUS_VERSION.tar.gz" "opus-$OPUS_VERSION.tar.gz" "$OPUS_SHA256"
tar -xf "$cache/ffmpeg-$FFMPEG_VERSION.tar.xz" -C "$work_dir"
tar -xf "$cache/opus-$OPUS_VERSION.tar.gz" -C "$work_dir"
jobs="${FFMPEG_JOBS:-4}"
export PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
# Don't let optional libraries installed on the runner enter the build.
export PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig"
opus_args=(--prefix="$prefix" --disable-shared --enable-static --disable-extra-programs --disable-doc)
ffmpeg_args=(
  --prefix="$prefix" --disable-autodetect --disable-everything
  --disable-gpl --disable-nonfree --disable-version3
  --disable-shared --enable-static --disable-network --disable-doc --disable-debug
  --disable-ffplay --disable-ffprobe --disable-x86asm --enable-ffmpeg
  --enable-libopus --enable-encoder=libopus
  --enable-decoder=pcm_f32le,pcm_f64le,pcm_s16le,pcm_s24le,pcm_s32le,pcm_u8
  --enable-demuxer=pcm_f32le --enable-muxer=opus --enable-protocol=pipe,fd
  --enable-filter=alimiter,aresample,aformat,anull,atrim
  --enable-indev="$device" --pkg-config-flags=--static
)
if [[ "$platform" == windows ]]; then
  ffmpeg_args+=(--extra-ldflags=-static)
else
  ffmpeg_args+=(--enable-avfoundation --enable-pthreads)
fi
{
  echo "Platform: $platform ($(uname -m))"
  echo 'Unmodified upstream release archives; changes.diff is intentionally empty.'
  printf 'Opus configure:'; printf ' %q' "${opus_args[@]}"; printf '\n'
  printf 'FFmpeg configure:'; printf ' %q' "${ffmpeg_args[@]}"; printf '\n'
  cc --version
  make --version
  if [[ "$platform" == windows ]]; then echo "MSYS2 environment: $MSYSTEM"; pacman -Q; fi
} > "$work_dir/BUILD.txt"
(
  cd "$work_dir/opus-$OPUS_VERSION"
  ./configure "${opus_args[@]}"
  make -j"$jobs"
  make install
)
(
  cd "$work_dir/ffmpeg-$FFMPEG_VERSION"
  ./configure "${ffmpeg_args[@]}"
  make -j"$jobs"
)
binary="$work_dir/ffmpeg-$FFMPEG_VERSION/ffmpeg"
if [[ "$platform" == windows ]]; then binary="$binary.exe"; fi
python3 "$script_dir/verify.py" "$binary" "$device"
python3 "$script_dir/package_sources.py" "$work_dir" "$platform" "$FFMPEG_VERSION" "$OPUS_VERSION"
echo "Built and verified minimal FFmpeg; build records: $work_dir"
