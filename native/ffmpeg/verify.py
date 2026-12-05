"""Reject unexpected codecs/licenses and exercise Undertow's actual audio pipeline."""
import math
import re
import struct
import subprocess
import sys


def output(binary, *args):
    return subprocess.check_output([str(binary), "-hide_banner", *args], stderr=subprocess.STDOUT).decode()


def verify(binary, device):
    config = output(binary, "-buildconf")
    for flag in ("--disable-gpl", "--disable-nonfree", "--disable-version3", "--disable-autodetect"):
        if flag not in config:
            raise ValueError(f"Missing required build flag: {flag}")
    if any(flag in config for flag in ("--enable-gpl", "--enable-nonfree", "--enable-version3")):
        raise ValueError("Unexpected GPL/nonfree/version3 build")
    license_text = output(binary, "-L")
    if "Lesser General Public License" not in license_text or "version 2.1" not in license_text:
        raise ValueError("Expected LGPL 2.1-or-later FFmpeg")
    encoders = set(re.findall(r"^ [AVS][A-Z.]{5}\s+(\w+)", output(binary, "-encoders"), re.M))
    if encoders != {"libopus"}:
        raise ValueError(f"Unexpected encoders: {encoders}")
    decoders = set(re.findall(r"^ [AVS][A-Z.]{5}\s+(\w+)", output(binary, "-decoders"), re.M))
    allowed = {"pcm_f32le", "pcm_f64le", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_u8"}
    if not decoders or not decoders <= allowed:
        raise ValueError(f"Unexpected decoders: {decoders}")
    if not re.search(rf"\b{re.escape(device)}\b", output(binary, "-devices")):
        raise ValueError(f"Missing audio capture device: {device}")
    # A runner's installed libraries must not hide missing end-user dependencies.
    if device == "avfoundation":
        linked = subprocess.check_output(["otool", "-L", str(binary)], text=True)
        libraries = [line.strip().split(" (", 1)[0] for line in linked.splitlines()[1:]]
        if any(not lib.startswith(("/usr/lib/", "/System/Library/")) for lib in libraries):
            raise ValueError(f"Unexpected non-system dylib dependency: {libraries}")
    else:
        linked = subprocess.check_output(["objdump", "-p", str(binary)], text=True)
        libraries = set(re.findall(r"DLL Name:\s+(\S+)", linked))
        allowed_dlls = {
            "kernel32.dll", "msvcrt.dll", "ucrtbase.dll", "advapi32.dll", "bcrypt.dll",
            "ole32.dll", "oleaut32.dll", "user32.dll", "gdi32.dll", "shell32.dll",
            "shlwapi.dll", "winmm.dll", "avicap32.dll", "vfw32.dll", "ws2_32.dll",
        }
        if not libraries or any(lib.lower() not in allowed_dlls and not lib.lower().startswith("api-ms-win-") for lib in libraries):
            raise ValueError(f"Unexpected non-system DLL dependency: {libraries}")
    # 1 second, 48 kHz stereo f32le. Include the exact limiter and Opus flags used by the GUI.
    pcm = b"".join(struct.pack("<ff", *( [0.25 * math.sin(2 * math.pi * 440 * n / 48000)] * 2)) for n in range(48000))
    for application in ("audio", "voip", "lowdelay"):
        result = subprocess.run([
            str(binary), "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", "48000", "-ac", "2",
            # discord.py passes '-' for piped input. FFmpeg 9.1 resolves it to
            # fd:, not pipe:0; exercise that alias so missing fd support fails CI.
            "-i", "-", "-vn", "-af", "alimiter=limit=0.9:attack=5:release=200:asc=true:level=false",
            "-c:a", "libopus", "-b:a", "128k", "-application", application,
            "-vbr", "on", "-compression_level", "10", "-f", "opus", "pipe:1",
        ], input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        if not result.stdout.startswith(b"OggS") or b"OpusHead" not in result.stdout or len(result.stdout) < 1000:
            raise ValueError("FFmpeg did not produce an Ogg Opus audio stream")
    print("PASS: LGPL build, codec allowlist, system-only dependencies, capture backend, PCM/limiter/Opus pipeline")


if __name__ == "__main__":
    verify(sys.argv[1], sys.argv[2])
