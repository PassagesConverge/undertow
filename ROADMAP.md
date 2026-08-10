# Undertow — Roadmap

## Architecture

### Merge `undertow-audio-helper` into the main process (remove the subprocess boundary)
**Size: L** (large — likely multi-day, not a quick refactor)

Why: `gui_app.py` used to shell out to separately-compiled per-platform binaries for
per-app audio capture. Being a distinct executable on mac lets macOS TCC treat it as
its own requester for the Screen Recording permission, separate from the signed
`Undertow.app` process — this is part of why the permission prompt/Settings entry
doesn't attribute cleanly to "Undertow" (see conversation from 2026-07-29). On Windows,
being a distinct executable meant it opened its own WASAPI audio session, so Windows
Volume Mixer showed a separate "undertow-audio-helper" entry next to "Undertow"
(reported 2026-08-10). Making the native capture calls happen in-process (no child
executable) removes both problems: there's only ever one process, one identity.

**Windows: done.** `native/windows/AudioCaptureHelper.cpp` is now built as a DLL
(`native/windows/build.ps1`) and loaded in-process via ctypes (`WindowsAudioHelper` in
`gui_app.py`) instead of spawned as a subprocess. WASAPI's process-loopback capture is
a blocking read loop (not callback-based), which made this a much more contained change
than the mac side below — a background thread feeds a bounded ring buffer that
`UndertowReadCapture` drains, matching the `.read(n)` contract discord.py's
`FFmpegOpusAudio(pipe=True, ...)` already expected from a subprocess's stdout pipe.

**Mac: not started.** `gui_app.py` still shells out to a separately-compiled Swift
binary (`native/mac/AudioCapture.swift` → `resources/undertow-audio-helper`) via
`subprocess.Popen`/`subprocess.run` for all ScreenCaptureKit work (listing apps,
capturing per-app audio). Rough approach: replace the subprocess boundary with an
in-process bridge — e.g. compile the ScreenCaptureKit code as a callable
dylib/framework and call it from Python via ctypes/cffi, or explore PyObjC bindings
directly. The hard part isn't the call itself but getting the continuous raw PCM audio
stream (currently piped over stdout from the helper) across the FFI boundary reliably,
since `SCStream`'s audio delivery is async/callback-based and needs bridging into
Python's threading/asyncio pipeline without glitches or drops — harder than the
Windows side turned out to be, precisely because Windows's capture loop was already
blocking/pollable rather than callback-driven. A full Swift-native rewrite of the whole
app (replacing Tkinter) would be a much bigger, XL-sized undertaking — not in scope
here, this item is specifically about closing the process boundary for the audio
capture path. Codesigning (Developer ID + stable Team ID) is a separate, smaller
prerequisite/parallel fix for the same mac permission-attribution problem.

## Features

### Per-tab audio breakout for browsers
**Size: XL** (new subsystem, not an extension of the existing capture pipeline)

Why: today the audio source picker is per-app only — picking "Chrome" streams every
tab in every Chrome window, mixed together. Users may want to stream just one tab
(e.g. one music/video tab) without also picking up notification sounds or audio from
other tabs. Confirmed (see conversation from 2026-07-29, and Apple's own docs) that
ScreenCaptureKit cannot do this: even a window-scoped `SCContentFilter` still captures
all audio from the owning app, since macOS mixes audio at the process level, not per
window/tab. So this can't be built as an extension of the current mac capture path.

Rough approach: would need a browser extension using `chrome.tabCapture` to grab a
specific tab's audio, plus a native messaging host (or local WebSocket server run by
Undertow) to get that audio out of the extension's sandbox and into the existing
FFmpeg/Discord pipeline. Realistically Chromium-only for a first version (Chrome,
Brave, Edge); Firefox and Safari have different/weaker tab-capture APIs and would be
separate follow-on work, if pursued at all. This is a genuinely new subsystem —
extension development, packaging/distribution of the extension, and a new local IPC
channel — not a small addition.

Status: not started, idea stage.

## Platforms

### Windows version
**Size: XL** (new native component + new build/test pipeline on a platform we don't currently have dev/test access to)

Why: the GUI shell (`gui_app.py`, Tkinter) is already cross-platform, and there's
already a Windows fallback for system-wide audio via `ffmpeg`'s `dshow` device
enumeration paired with a virtual audio cable (VB-Cable) — see the existing Windows
instructions in the app. But that's whole-system loopback, not the per-app source
picker that's the actual point of the mac version (ScreenCaptureKit-based). Matching
that feature on Windows would need real native work, not just a repackage.

Rough approach: Windows 10 (2004+)/11 has an equivalent capability — WASAPI's process
loopback capture (`AUDIOCLIENT_ACTIVATION_PARAMS` / `PROCESS_LOOPBACK`) — that could
serve the same role as `AudioCapture.swift`, but it'd be new C++/C#/Rust code written
from scratch (no existing Windows analog in this repo), plus a Windows PyInstaller
build/packaging pass (bundled `ffmpeg-win.exe` is already referenced but unverified),
plus actual testing on Windows hardware/VM, which isn't part of the current dev setup.

Status: not started, idea stage. Could be scoped down to "ship the existing
device/VB-Cable path as a supported Windows build" (much smaller, more like an M) if
per-app parity with the mac version isn't a hard requirement — worth a scoping
conversation before starting.
