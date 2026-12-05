# Undertow

Streams audio from any app/program on your computer into a Discord voice channel,
using a virtual audio cable + FFmpeg + discord.py.

## How it works

```
[App/Program] -> outputs audio to -> [Virtual Audio Device] -> FFmpeg captures it -> discord.py plays it in VC
```

You route whatever program's audio you want (Spotify, a game, a media player, OBS, etc.)
to a virtual audio device instead of your speakers. FFmpeg treats that virtual device
like a microphone input and discord.py streams it straight into the channel.

---

## 1. Set up the virtual audio device

### macOS — BlackHole
```bash
brew install blackhole-2ch
```
1. Open **Audio MIDI Setup** (Spotlight search it).
2. Click **+** (bottom left) → **Create Multi-Output Device**.
3. Check both your normal speakers/headphones AND **BlackHole 2ch**.
   (This lets you still hear the audio locally while it's also sent to BlackHole.)
4. In the app whose audio you want to stream (or in System Settings → Sound → Output),
   set the output to either **BlackHole 2ch** directly, or the **Multi-Output Device**
   if you want to hear it too.

### Windows — VB-Cable
1. Download VB-Cable from https://vb-audio.com/Cable/ and install it.
2. In Windows Sound settings, set the target app's output device to
   **CABLE Input (VB-Audio Virtual Cable)**.
3. Optional: to also hear it locally, open Windows Sound settings →
   Recording tab → enable **Listen to this device** on "CABLE Output", and route it
   to your headphones/speakers.

---

## 2. Install FFmpeg

- macOS: `brew install ffmpeg`
- Windows: download a build from https://www.gyan.dev/ffmpeg/builds/ and add the
  `bin` folder to your PATH.

Find your virtual device's exact name/index (you'll need this for `.env`):

```bash
# macOS
ffmpeg -f avfoundation -list_devices true -i ""
# Look for something like: [AVFoundation input device] [2] BlackHole 2ch
# -> AUDIO_DEVICE would be ":2"

# Windows
ffmpeg -list_devices true -f dshow -i dummy
# Look for: "CABLE Output (VB-Audio Virtual Cable)"
# -> AUDIO_DEVICE would be that exact string
```

---

## 3. Create the Discord bot

1. Go to https://discord.com/developers/applications → **New Application**.
2. Go to the **Bot** tab → **Reset Token** → copy it (you'll paste it into `.env`).
3. Under **Privileged Gateway Intents**, enable **Message Content Intent**.
4. Go to **OAuth2 → URL Generator**:
   - Scopes: `bot`
   - Bot Permissions: `Connect`, `Speak`, `View Channels`, `Send Messages`
5. Open the generated URL and authorize the bot into your server.

---

## 4. Install and run

```bash
cd undertow
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:
- Paste your bot token
- Set `PLATFORM` to `mac` or `windows`
- Set `AUDIO_DEVICE` to whatever you found in step 2

Run it:
```bash
python bot.py
```

---

## 5. Use it

In your Discord server, from within a voice channel:

```
!join      -> bot joins your current voice channel
!stream    -> starts streaming the virtual audio device into the channel
!stop      -> stops streaming (bot stays connected)
!leave     -> disconnects the bot entirely
```

---

## Audio quality

By default the bot now encodes with FFmpeg's `libopus` directly (via `FFmpegOpusAudio`)
instead of letting discord.py re-encode PCM in Python. This gives full control over:

- **`OPUS_BITRATE`** — should match your voice channel's configured bitrate, found under
  the channel's Settings → Overview → Bitrate. A non-boosted server caps at 96 kbps;
  Boost Level 1/2/3 allow 128/256/384 kbps respectively. Setting this higher than the
  channel allows won't help — Discord will just clamp/degrade it. Ask a server admin to
  raise the channel bitrate if you want to push past the default.
- **`OPUS_APPLICATION`** — `audio` (default) is tuned for music/mixed content; `voip` is
  speech-optimized and will sound noticeably worse for music at the same bitrate.
- VBR (variable bitrate) and max compression effort are on by default in `bot.py` — these
  improve perceptual quality at a given bitrate with no real downside (encoding is a bit
  slower, but playback/decode cost is unaffected).

**Requirement:** your FFmpeg build needs `libopus` support. Check with:
```bash
ffmpeg -encoders | grep opus
```
Homebrew's `ffmpeg` includes it by default; if you installed a minimal build and don't see
`libopus` listed, reinstall with `brew reinstall ffmpeg`.

**Ceiling:** even maxed out, this is still Opus — Discord's voice protocol doesn't support
anything else. At 128 kbps in `audio` mode, Opus is close to perceptually transparent for
most listeners, so this mainly matters if you're on a boosted server pushing 256–384 kbps.

## Packaged desktop app (no command line needed)

There's now a point-and-click GUI (`gui_app.py`) that wraps everything above:
paste your bot token, pick your server/channel/audio device from dropdowns, click
Stream. FFmpeg is bundled inside the packaged app itself — someone using the built
app never installs FFmpeg or touches a terminal.

On both platforms, the audio source dropdown also lists running apps directly (e.g.
"App: Spotify") — no virtual audio cable needed for those, via a small bundled native
helper: ScreenCaptureKit on mac (`native/mac/AudioCapture.swift`) and WASAPI process-loopback
capture on Windows (`native/windows/AudioCaptureHelper.cpp`, requires Windows 10 build 19041+).

### Getting a built app without needing a Windows machine

`.github/workflows/build.yml` builds both platforms in the cloud using GitHub Actions:

1. Push this project to a GitHub repo.
2. To cut a real release: go to the **Actions** tab → **Build desktop app** →
   **Run workflow**, and type a version (e.g. `1.1.0`) into the input box. That
   single step bumps `__version__` in [version.py](version.py), commits it, tags
   it (`v1.1.0`), builds both platforms, and publishes a GitHub Release with the
   `.app` (zipped) and `.exe` attached — no local git commands needed.
   Prefer doing it from the command line instead? That still works too: bump
   `__version__` yourself, commit, then `git tag v1.1.0 && git push origin v1.1.0`
   — the workflow picks up the pushed tag the same way.
   Leaving the version input blank instead runs a one-off dev build: same
   builds, but nothing is committed/tagged and no Release is published, just
   workflow artifacts.
3. Every build, released or not, stamps the commit's short SHA into the app
   (**Settings → Undertow v1.0.0 (abc1234)**) so you can always tell exactly
   which commit a given build came from.

That gives you a `.app` (zipped) and a standalone `.exe`, each with FFmpeg baked in,
built on real macOS/Windows runners — no Windows machine required on your end.

### Microsoft Store package

The Windows workflow also creates an unsigned x64 MSIX in the **Undertow-store**
workflow artifact, using the reserved name **Undertow Sound Stream**. The artifact
also includes matching sources, notices, identity/checksum records and submission
drafts from [`docs/store`](docs/store/SUBMISSION.md). It is not
attached to public GitHub Releases. Microsoft signs the package when publishing
through the Store; the unsigned artifact is not a double-click installer.

The identity is recorded in `native/windows/AppxManifest.xml`. The packaging script
uses `version.py` to produce a four-part Store version (for example, `1.0.3.0`),
with the fourth component reserved as zero. Increase the app version for updates.
For a Store candidate, run the workflow on `main` with `store_candidate` enabled
and leave the release version input blank. This builds the current `version.py`
without publishing a release. Publish the exact matching source archive at the
versioned release URL in `BUILD.json` before submitting that candidate to the Store.
The Store package currently targets x64 Windows 11 (build 22000+) because per-app
process-loopback capture needs a newer API than standard Windows 10 provides.

To build locally on Windows after building `dist/Undertow.exe`, install the
Windows SDK and run, substituting the installed SDK version:

```powershell
python native/windows/package_msix.py --makeappx "C:\Program Files (x86)\Windows Kits\10\bin\<SDK version>\x64\makeappx.exe"
```

The package wraps the existing self-contained EXE, including FFmpeg and the native
audio helper. Package icons are generated from `resources/icon.png`. The
`runFullTrust` capability is needed for the Python desktop UI, native audio capture,
and FFmpeg subprocess; explain these uses in Partner Center if requested.

Before submitting:

- Test a locally signed copy on a clean Windows 11 x64 machine and run the Windows
  App Certification Kit. Verify Discord setup, audio capture, settings persistence,
  upgrade, and uninstall. Keep the signing certificate out of the repository.
- Keep the matching FFmpeg source archive available alongside every release and
  include its source link in the Store listing. Review the bundled notices and
  any distribution/EULA terms before submission.
- Supply a public privacy policy covering audio sent to Discord and locally saved
  bot tokens/settings, support details, Windows screenshots, listing text, age
  ratings, and pricing/availability in Partner Center.
- Provide certification instructions for Discord bot setup and a test server;
  never embed a real bot token in the package.
- Upload the `.msix` from **Undertow-store** to the reserved app's submission.
  Review the submission in Partner Center before publishing.

See Microsoft's [Store readiness checklist](https://learn.microsoft.com/en-us/windows/apps/publish/store-readiness-checklist)
and [manual packaging guide](https://learn.microsoft.com/en-us/windows/msix/desktop/desktop-to-uwp-manual-conversion).

### Building locally instead (optional)

```bash
pip install -r requirements-dev.txt
# Build the pinned minimal FFmpeg and its source/license artifacts:
# macOS: requires Xcode command line tools, make, pkg-config, python3, curl.
# Windows: run this step in MSYS2 UCRT64 (see native/ffmpeg/build.sh).
bash native/ffmpeg/build.sh

# macOS:
pyinstaller --windowed --name "Undertow" \
  --icon "resources/icon.icns" \
  --add-binary "resources/ffmpeg-mac:resources" \
  --add-data "resources/ffmpeg-licenses:resources/ffmpeg-licenses" \
  --add-data "resources/icon.png:resources" gui_app.py

# Windows (run this ON a Windows machine — PyInstaller doesn't cross-compile):
# First build the per-app audio capture helper DLL from a Developer PowerShell for VS
# (needs cl.exe on PATH). It's loaded in-process via ctypes, not run as a subprocess:
native/windows/build.ps1

pyinstaller --windowed --onefile --name "Undertow" ^
  --icon "resources/icon.ico" ^
  --add-binary "resources/ffmpeg-win.exe;resources" ^
  --add-binary "resources/undertow-audio-helper.dll;resources" ^
  --add-data "resources/ffmpeg-licenses;resources/ffmpeg-licenses" ^
  --add-data "resources/icon.png;resources" gui_app.py
```

The output lands in `dist/`.

### Bundled FFmpeg and source distribution

Packaged macOS and Windows builds compile **FFmpeg 9.1** and **Opus 1.6.1** from
official release archives pinned by SHA-256 in `native/ffmpeg/sources.env`.
FFmpeg is built under **LGPL-2.1-or-later**; Opus uses its BSD license and published
patent grants. Undertow invokes a separate FFmpeg executable over pipes, rather
than linking FFmpeg libraries into the app. The executable statically contains
FFmpeg's own libraries and Opus; their complete source and rebuild scripts ship
in the source archive.

The build enables raw PCM decoding, Opus encoding/Ogg output, the audio limiter
and resampler, and AVFoundation (macOS) or DirectShow (Windows) audio capture.
GPL, nonfree, version-3-only components, network protocols, and automatic optional
dependency detection are disabled. H.264/H.265/AAC/MP3 codecs are not enabled.
`native/ffmpeg/verify.py` checks the binary's license/configuration, codec allowlist,
system-only dynamic dependencies, capture backend, and the GUI's PCM-to-Opus
pipeline before packaging. Windows bundles also include the compiler runtime
notices, including the GCC Runtime Library Exception.
The enabled local I/O protocols are `pipe` and `fd`: FFmpeg 9.1 uses `fd` for
the standard-input `-` argument passed by discord.py. Both platform builds also
test encoding through `discord.FFmpegOpusAudio` without connecting to Discord.

Each build produces `Undertow-ffmpeg-sources-mac.tar.gz` or
`Undertow-ffmpeg-sources-windows.tar.gz`. These contain the exact upstream source
archives (including their licenses), build scripts, configure commands, toolchain
details, configuration logs, binary/source hashes, and an empty `changes.diff`
recording that upstream sources are unmodified. GitHub releases attach both source
archives alongside the apps; development runs provide matching Actions artifacts.
Retain the source archive for every distributed binary, including Store releases.
The scripts record enough information to rebuild, but do not promise byte-identical
output across different compilers or SDK versions.

This software uses code from [FFmpeg](https://ffmpeg.org/) licensed under
[LGPLv2.1 or later](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html).
Its corresponding source can be downloaded from the matching
[release's source assets](https://github.com/PassagesConverge/undertow/releases).
[Opus licensing information](https://opus-codec.org/license/) is also available.
The app's **Settings → FFmpeg / Opus licenses and source** window displays bundled
notices and license texts. These components belong to their respective contributors;
Undertow claims no ownership of them or restrictions on their modification or
reverse engineering. Any future EULA and translated download pages must preserve
those rights and acknowledgments. This build configuration does not itself establish
patent clearance in every distribution jurisdiction.

### What the end user actually has to do

1. Open the downloaded app, paste the bot token, pick server/channel.
2. Pick an "App: ..." source (e.g. "App: Spotify") — captures that program's audio
   directly, no driver install needed. Click Stream.

No Python, no FFmpeg install, no terminal, no virtual audio driver.

On macOS, listing apps and refreshing sources do not request screen-recording
permission. Starting per-app capture uses ScreenCaptureKit and may prompt for
**Screen & System Audio Recording** access. If access is denied, use Undertow's
**Settings → Audio permissions…** button, enable Undertow, and quit/reopen it if
macOS requests that. Undertow logs capture errors without adding a second permission
dialog. Only audio is sent to Discord.

Development Mac builds use ad-hoc signatures. After replacing the app with a new
build, macOS can retain permission for the old signature even while the Undertow
switch appears enabled. Quit Undertow, run the following in Terminal, then reopen
the app from `/Applications`, start capture, and grant access again:

```sh
tccutil reset ScreenCapture com.passagesconverge.undertow
```

This resets only Undertow's screen-capture authorization. A stable Apple signing
identity is needed to preserve authorization reliably across updates. The build
verifies signatures before packaging and after extracting the ZIP, which preserves
the symlinks required by the app's embedded frameworks.

To share an error, click **Copy Log** in the Status panel. You can also select log
text and use **Command-C** on macOS or **Ctrl-C** on Windows; the context menu
offers Copy, Copy Log, and Select All.

A virtual audio driver (VB-Cable on Windows) is only needed for the "Device: ..."
entries — e.g. capturing the whole system output, or the optional trick below for
hearing an app in Discord only instead of twice.

### Hearing it in Discord only (optional)

Picking an "App: ..." source taps a program's audio without touching how — or whether —
it plays locally, so by default the user hears it twice: once locally, once through
Discord. Muting the app won't fix this: that also silences what gets captured, since
there'd be nothing left to tap. The only way to hear it in Discord only is to route that
app's audio somewhere other than the speakers.

- **Windows**: has a native per-app *output device* picker (Settings → System → Sound →
  Volume mixer), separate from mute. Install VB-Cable, then set the app's output device
  to "CABLE Input (VB-Audio Virtual Cable)" — it keeps playing normally as far as
  Undertow's "App: ..." capture is concerned, it just no longer reaches the speakers.
- **macOS**: has no built-in equivalent. Options are a third-party per-app audio router
  (e.g. Rogue Amoeba's SoundSource, paid) or routing the *entire* system output away from
  the speakers, which silences everything locally, not just the one app.

### Honest caveats

- **No code signing.** macOS Gatekeeper will show an "unidentified developer" warning
  (right-click → Open bypasses it) and Windows SmartScreen will flag it as an
  unrecognized publisher (click "More info" → "Run anyway"). Avoiding these warnings
  entirely requires an Apple Developer certificate ($99/yr, plus notarization) and a
  Windows code-signing certificate — worth it only if you're distributing this widely
  to non-technical people who'd otherwise bail at the warning screen.
- One bot token per running app instance — if multiple people want to run their own
  copy simultaneously, each needs their own bot application/token.
- The Windows per-app capture helper (`native/windows/AudioCaptureHelper.cpp`) runs
  in-process as a DLL, loaded via ctypes, rather than as a separate helper subprocess —
  this is what keeps Windows Volume Mixer showing only one "Undertow" audio session
  instead of a second, separate-looking entry next to it. If picking an "App: ..."
  source ever fails, a "Device: ..." source (VB-Cable) is the fallback.

## Notes & troubleshooting

- **Latency**: expect a small (usually <1s) delay — normal for any audio pipeline like this.
- **No sound in Discord but FFmpeg looks fine**: double check `AUDIO_DEVICE` matches
  the *exact* index/name from the `-list_devices` output — these can shift after macOS
  updates or driver reinstalls.
- **Quality**: Discord voice is Opus-encoded and optimized for speech, so music will
  sound noticeably compressed compared to the source — this is a Discord voice-channel
  limitation, not something FFmpeg settings can fix.
- **Only one platform at a time**: the bot only uses one FFmpeg capture path (mac or
  windows) based on the `PLATFORM` env var — if you run it on both machines, keep
  separate `.env` files.
