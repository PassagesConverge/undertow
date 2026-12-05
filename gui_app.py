"""
Undertow - Desktop GUI

A point-and-click front end for streaming local system audio into a Discord
voice channel. No command line needed once packaged (see README.md).
"""

import asyncio
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from pathlib import Path
from tkinter import messagebox

import certifi

# Framework/PyInstaller Python builds on macOS do not reliably inherit the
# system Keychain's root certificates.  aiohttp (used by discord.py) asks
# OpenSSL for its default CA locations, so point it at the CA bundle that is
# shipped with the app before importing discord and before any SSL contexts are
# created.  Preserve an explicit user/admin override (useful for managed Macs).
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import discord
import ttkbootstrap as ttk
from PIL import Image, ImageDraw, ImageTk
from ttkbootstrap.style import Colors as TBColors

from version import __build__ as APP_BUILD
from version import __version__ as APP_VERSION

LIGHT_THEME = "undertow-light"
DARK_THEME = "undertow-dark"

# Card/page surface tones aren't part of ttkbootstrap's Colors schema (which only
# has one flat "bg"), so they're tracked separately here. Cards sit one step
# lighter than the page in dark mode (elevated) and are plain white on the warm
# page tint in light mode; input fields sit one step further in the same
# direction so they read as recessed wells inside a card rather than blending
# into it. Keep in sync with the "bg"/"inputbg" entries in _UNDERTOW_THEMES below.
SURFACE_TONES = {
    DARK_THEME: {"page": "#10262A", "card": "#17323A"},
    LIGHT_THEME: {"page": "#F5F1E8", "card": "#FFFFFF"},
}

# Brand palette sampled from resources/icon.png (dark teal ground, a terracotta +
# warm sand swirl, thin gold linework) so the app's chrome matches its own icon
# instead of a generic Bootstrap look.
_UNDERTOW_THEMES = {
    DARK_THEME: {
        "type": "dark",
        "colors": {
            "primary": "#CC8B54",
            "secondary": "#3E5C5A",
            "success": "#3FA66B",
            "info": "#5FA8A3",
            "warning": "#E0A85C",
            "danger": "#D1554A",
            "light": "#DCD3C4",
            "dark": "#0B1D21",
            "bg": SURFACE_TONES[DARK_THEME]["page"],
            "fg": "#EDE6DA",
            "selectbg": "#2A4D4A",
            "selectfg": "#EDE6DA",
            "border": "#22403F",
            "inputfg": "#EDE6DA",
            "inputbg": "#0C1F23",
            "active": "#0B1D21",
        },
    },
    LIGHT_THEME: {
        "type": "light",
        "colors": {
            "primary": "#B5652E",
            "secondary": "#8A8078",
            "success": "#2E8B57",
            "info": "#2E7D78",
            "warning": "#C1822E",
            "danger": "#C0392B",
            "light": "#FFFFFF",
            "dark": "#2A3B39",
            "bg": SURFACE_TONES[LIGHT_THEME]["page"],
            "fg": "#1B2E2C",
            "selectbg": "#E4D9C4",
            "selectfg": "#1B2E2C",
            "border": "#DDD3C0",
            "inputfg": "#1B2E2C",
            "inputbg": "#F1ECE0",
            "active": "#EDE3D3",
        },
    },
}


def _register_undertow_themes():
    """Registers the custom themes above with ttkbootstrap's theme registry so
    `ttk.Window(themename=...)`/`Style().theme_use(...)` can find them by name,
    the same way the built-in "flatly"/"darkly" themes are found. Must run
    before the first `Style()`/`ttk.Window()` is constructed, since that's when
    ttkbootstrap snapshots its theme registry from this dict."""
    from ttkbootstrap.style import STANDARD_THEMES
    STANDARD_THEMES.update(_UNDERTOW_THEMES)


_register_undertow_themes()


def fix_combobox_arrow_centering():
    """ttkbootstrap 1.20.x's TCombobox layout sticks the down-arrow to the bottom of
    the field (Combobox.downarrow sticky="s") as a side effect of a Python-3.13
    arrow-rendering workaround it added (see create_combobox_style/
    create_simple_arrow_assets in ttkbootstrap/style.py) -- the arrow should be
    vertically centered, not bottom-anchored. This walks the live layout and clears
    that stray sticky so the (small, fixed-size) arrow image centers in its cell
    instead. The TCombobox style is built lazily on first Combobox use and rebuilt
    from scratch on every theme_use() call, so this must be called again after both.
    """
    style = ttk.Style()

    def strip_downarrow_sticky(layout):
        fixed = []
        for element, opts in layout:
            opts = dict(opts)
            if element.endswith("downarrow"):
                opts["sticky"] = ""
            if "children" in opts:
                opts["children"] = strip_downarrow_sticky(opts["children"])
            fixed.append((element, opts))
        return fixed

    style.layout("TCombobox", strip_downarrow_sticky(style.layout("TCombobox")))


PLATFORM = "mac" if sys.platform == "darwin" else "windows"
# Tk's X11-style "hand2" is visually out of place on macOS.  "pointinghand"
# maps to the native macOS link cursor; keep hand2 for Windows where it is the
# conventional Tk spelling.
LINK_CURSOR = "pointinghand" if PLATFORM == "mac" else "hand2"
CONFIG_DIR = Path.home() / ".undertow"
CONFIG_FILE = CONFIG_DIR / "config.json"


def set_windows_titlebar_dark_mode(widget: tk.Misc, dark: bool) -> None:
    """Colors a Windows-native title bar via DWM -- ttk theming only affects a
    window's client area, not this OS-drawn chrome. `widget` can be the main
    window or any Toplevel (Instructions, Settings, ...); each has its own
    native title bar that needs this applied separately."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    GA_ROOT = 2

    widget.update_idletasks()
    hwnd = user32.GetAncestor(widget.winfo_id(), GA_ROOT)
    if not hwnd:
        return

    DWMWA_USE_IMMERSIVE_DARK_MODE = 20
    DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # pre-Windows 10 20H1
    value = ctypes.c_int(1 if dark else 0)
    for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
        result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        if result == 0:
            break

    # DWM doesn't repaint an already-visible title bar just because the attribute
    # changed -- SWP_FRAMECHANGED forces it to, without actually moving/resizing.
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint,
    ]
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020
    user32.SetWindowPos(
        hwnd, None, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
    )

# -- Design tokens ------------------------------------------------------------
# ttkbootstrap's default font is whatever Tk's platform default is (Segoe UI 9
# on Windows) -- fine, but a notch small for a polished feel. The instructions
# window used to hardcode "Helvetica"/"Menlo", neither of which exist on
# Windows (Tk silently substitutes something else there), so those are
# consolidated into these two cross-platform choices instead.
UI_FONT = "Segoe UI" if PLATFORM == "windows" else "Helvetica Neue"
MONO_FONT = "Consolas" if PLATFORM == "windows" else "Menlo"

PAGE_MARGIN = 18
CARD_GAP = 14
CARD_PADDING = 18

# ffmpeg (and, on mac, the audio capture helper subprocess) are console-subsystem
# executables; spawning them from this windowed app without this flag makes Windows
# briefly flash a console window for each one (harmless, but visible every time sources
# are scanned). subprocess.CREATE_NO_WINDOW only exists as an attribute on Windows, and
# passing a nonzero creationflags on other platforms raises -- 0 is a no-op there, which
# is exactly what mac needs anyway. The Windows audio capture helper doesn't need this at
# all: it's loaded in-process as a DLL (see WindowsAudioHelper below), not spawned.
CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if PLATFORM == "windows" else 0

def _migrate_legacy_config_dir() -> None:
    """One-time migration from the app's previous name (~/.lanesong)."""
    legacy_dir = Path.home() / ".lanesong"
    if legacy_dir.exists() and not CONFIG_DIR.exists():
        legacy_dir.rename(CONFIG_DIR)

# Discord voice channel bitrate ceilings: 64 is a new channel's default, 96 is the max
# for a non-boosted server, and 128/256/384 are the maxes unlocked by boost levels 1-3.
DISCORD_BITRATES = ["64", "96", "128", "256", "384"]


# Each page is (tab title, body). Body is a small markup:
#   "## heading"     -> bold sub-heading
#   "1. text"        -> numbered step (wraps with a hanging indent)
#   "- text"         -> bullet point (wraps with a hanging indent)
#   "" (blank line)  -> paragraph spacing
#   **bold**         -> inline bold
#   `code`           -> inline monospace, used for things to type/click
#   [text](url)      -> clickable link, opens url in the default browser
INSTRUCTIONS_PAGES = [
    ("1. Discord Bot", """\
1. Go to [discord.com/developers/applications](https://discord.com/developers/applications) in your browser and log in.
2. Click **New Application**, give it any name (e.g. "My Audio Bot"), and create it.
3. In the left sidebar, click **Bot**.
4. Click **Reset Token**, then copy the token that appears. **Keep this secret** — anyone with it can control your bot. Paste it into the **Bot Token** field in Undertow (page 4, "Use Undertow").
5. No privileged intents need to be turned on for this app — you can leave the toggles on the Bot page as they are.
6. In the left sidebar, click **OAuth2**, then **URL Generator**.
7. Under **Scopes**, check **bot**.
8. Under **Bot Permissions**, check: Connect, Speak, View Channels.
9. Copy the generated URL at the bottom, open it in your browser, choose the server you want the bot to join, and click **Authorize**.
"""),
    ("2. Use Undertow", """\
1. Paste your bot token into the **Bot Token** field and click **Connect**.
2. Pick your **Server** and **Channel** from the dropdowns, then click **Join Channel**.
3. Pick your audio source from the dropdown (click **Refresh** if you don't see it yet). For most cases, pick an **App: ...** entry (e.g. "App: Spotify") — this captures that program's audio directly, no extra setup needed. On macOS, the first time you pick an app, macOS will ask you to grant Screen Recording permission (this is how it gates per-app audio capture); approve it, then try again. Windows has no equivalent permission prompt.
4. Click **Start Streaming**. Click **Stop** or **Leave Channel** when you're done.

Your bot token and settings are remembered automatically for next time.

By default you'll hear the app both locally and through Discord. See the next page if you'd rather only hear it through Discord.
"""),
    ("3. Discord-Only Audio (optional)", """\
Picking an **App: ...** source captures a program's audio without touching how — or whether — it plays locally, so by default you hear it twice: once from your speakers, once through Discord. To hear it in Discord only, that app's audio has to be routed somewhere other than your speakers. Muting it instead won't work: that also silences what Undertow captures, since there'd be nothing left to capture.

## Windows
Windows has a built-in per-app **output device** picker (separate from mute) that makes this possible:
1. Download and install VB-Cable from [vb-audio.com/Cable](https://vb-audio.com/Cable) (one-time setup — installs a virtual audio device).
2. Open **Settings → System → Sound → Volume mixer**.
3. Find the app in the list and change its **output device** from your speakers/headphones to **CABLE Input (VB-Audio Virtual Cable)**.
4. Keep using the same **App: ...** source in Undertow — nothing to change there. The app now plays only to the virtual cable, so you won't hear it locally, but Undertow still captures and streams it normally.

## macOS
macOS has no built-in equivalent — there's no system setting to route just one app's audio elsewhere. Options are a third-party per-app audio router (e.g. Rogue Amoeba's SoundSource, paid), or routing your **entire** system output away from your speakers, which silences everything locally, not just the one app.
"""),
]


# --------------------------------------------------------------------------
# Bundled FFmpeg resolution (falls back to system PATH during development)
# --------------------------------------------------------------------------
def resource_path(relative_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.abspath("."))
    return os.path.join(base, relative_path)


def get_ffmpeg_path() -> str:
    bundled_name = "ffmpeg-mac" if PLATFORM == "mac" else "ffmpeg-win.exe"
    bundled = resource_path(os.path.join("resources", bundled_name))
    if os.path.exists(bundled):
        return bundled
    return "ffmpeg"  # dev fallback: whatever's on PATH


def get_audio_helper_path() -> str | None:
    """Path to the per-app audio capture helper subprocess (ScreenCaptureKit on mac --
    see native/mac/AudioCapture.swift). Windows doesn't use a helper subprocess: its
    per-app capture runs in-process instead, via WindowsAudioHelper below."""
    if PLATFORM != "mac":
        return None
    bundled = resource_path(os.path.join("resources", "undertow-audio-helper"))
    return bundled if os.path.exists(bundled) else None


# --------------------------------------------------------------------------
# Windows per-app audio capture: loaded in-process from undertow-audio-helper.dll (see
# native/windows/AudioCaptureHelper.cpp) via ctypes, rather than run as a subprocess like
# the mac helper -- this keeps Windows Volume Mixer showing only one audio session
# ("Undertow"), not a separate helper process next to it.
# --------------------------------------------------------------------------
class WindowsAudioHelper:
    """Thin ctypes wrapper around undertow-audio-helper.dll's exported C functions."""

    def __init__(self, dll_path: str):
        self._lib = ctypes.CDLL(dll_path)

        self._lib.UndertowListApps.argtypes = []
        self._lib.UndertowListApps.restype = ctypes.c_void_p

        self._lib.UndertowFreeString.argtypes = [ctypes.c_void_p]
        self._lib.UndertowFreeString.restype = None

        self._lib.UndertowStartCapture.argtypes = [ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
        self._lib.UndertowStartCapture.restype = ctypes.c_void_p

        self._lib.UndertowReadCapture.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        self._lib.UndertowReadCapture.restype = ctypes.c_int

        self._lib.UndertowStopCapture.argtypes = [ctypes.c_void_p]
        self._lib.UndertowStopCapture.restype = None

    def _take_string(self, ptr) -> str | None:
        """Decodes a malloc'd C string returned by the DLL and frees it (via the pointer
        value itself, not the decoded copy -- freeing the wrong thing would corrupt the
        DLL's heap)."""
        if not ptr:
            return None
        try:
            return ctypes.cast(ptr, ctypes.c_char_p).value.decode("utf-8", errors="replace")
        finally:
            self._lib.UndertowFreeString(ptr)

    def list_apps(self):
        """Returns (apps, permission_denied) -- same shape list_running_apps() expects
        from the mac subprocess path. permission_denied is always False: Windows has no
        equivalent of macOS's Screen Recording permission gate."""
        text = self._take_string(self._lib.UndertowListApps())
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            data = {}
        apps = [(a["id"], a["name"]) for a in data.get("apps", [])]
        apps.sort(key=lambda a: a[1].lower())
        return apps, False

    def start_capture(self, pid: str) -> "WindowsCaptureSource":
        """Returns a WindowsCaptureSource streaming that process's audio, or raises
        RuntimeError with the helper's JSON error (e.g. '{"error":"app_not_found"}') on
        failure."""
        error_ptr = ctypes.c_void_p()
        handle = self._lib.UndertowStartCapture(int(pid), ctypes.byref(error_ptr))
        if not handle:
            raise RuntimeError(self._take_string(error_ptr.value) or '{"error":"unknown"}')
        return WindowsCaptureSource(self._lib, handle)


class WindowsCaptureSource:
    """File-like object handed directly to discord.FFmpegOpusAudio as its pipe source --
    only needs .read(n), same contract a subprocess's stdout pipe already satisfies.
    Reads raw PCM straight out of the DLL's internal capture buffer; no subprocess/OS
    pipe involved."""

    def __init__(self, lib, handle):
        self._lib = lib
        self._handle = handle

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = 65536
        buf = ctypes.create_string_buffer(n)
        count = self._lib.UndertowReadCapture(self._handle, buf, n)
        return buf.raw[:count] if count > 0 else b""

    def stop(self):
        if self._handle:
            self._lib.UndertowStopCapture(self._handle)
            self._handle = None


def get_windows_audio_helper() -> "WindowsAudioHelper | None":
    """Loads undertow-audio-helper.dll. Returns None on mac, or if the DLL isn't bundled/
    loadable (e.g. running from source without having built it -- see
    native/windows/build.ps1)."""
    if PLATFORM != "windows":
        return None
    dll_path = resource_path(os.path.join("resources", "undertow-audio-helper.dll"))
    if not os.path.exists(dll_path):
        return None
    try:
        return WindowsAudioHelper(dll_path)
    except OSError as e:
        print(f"Failed to load audio helper DLL: {e}")
        return None


# --------------------------------------------------------------------------
# Config persistence (remembers token/settings between launches)
# --------------------------------------------------------------------------
def load_config() -> dict:
    _migrate_legacy_config_dir()
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except Exception:
            return {}
    return {}


def save_config(data: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(data, indent=2))


# --------------------------------------------------------------------------
# Audio device discovery via bundled FFmpeg
# --------------------------------------------------------------------------
def list_audio_devices(ffmpeg_path: str):
    """Best-effort parse of ffmpeg's device list. Returns [(value, label), ...]."""
    devices = []
    try:
        if PLATFORM == "mac":
            result = subprocess.run(
                [ffmpeg_path, "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW,
            )
            in_section = False
            for line in result.stderr.splitlines():
                if "AVFoundation audio devices" in line:
                    in_section = True
                    continue
                if in_section:
                    m = re.search(r"\[(\d+)]\s+(.*)", line)
                    if m:
                        devices.append((f":{m.group(1)}", m.group(2).strip()))
                    else:
                        break
        else:
            result = subprocess.run(
                [ffmpeg_path, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW,
            )
            in_section = False
            for line in result.stderr.splitlines():
                if "DirectShow audio devices" in line:
                    in_section = True
                    continue
                if in_section:
                    m = re.search(r'"([^"]+)"', line)
                    if m:
                        devices.append((m.group(1), m.group(1)))
                    elif "DirectShow" in line:
                        break
    except Exception as e:
        print(f"Device listing failed: {e}")
    return devices


# --------------------------------------------------------------------------
# Per-app audio source discovery via the native per-platform helper: bundle ID + macOS
# ScreenCaptureKit on mac, process ID + Windows WASAPI process loopback on Windows.
# --------------------------------------------------------------------------
SCREEN_RECORDING_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)


def list_running_apps(helper_path: str | None, win_helper: "WindowsAudioHelper | None" = None):
    """Returns (apps, permission_denied). apps is [(id, name), ...] -- id is a bundle ID
    on mac, a process ID (as a string) on Windows."""
    if PLATFORM == "windows":
        if not win_helper:
            return [], False
        try:
            return win_helper.list_apps()
        except Exception as e:
            print(f"App listing failed: {e}")
            return [], False
    if not helper_path:
        return [], False
    try:
        result = subprocess.run(
            [helper_path, "list"], capture_output=True, text=True, timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            try:
                err = json.loads(result.stderr)
            except json.JSONDecodeError:
                err = {}
            return [], err.get("error") == "screen_recording_permission_required"
        data = json.loads(result.stdout)
        apps = [(a.get("bundleId") or a["id"], a["name"]) for a in data.get("apps", [])]
        apps.sort(key=lambda a: a[1].lower())
        return apps, False
    except Exception as e:
        print(f"App listing failed: {e}")
        return [], False


# --------------------------------------------------------------------------
# Bot controller: runs discord.py's asyncio loop on a background thread and
# exposes plain thread-safe methods the Tkinter main thread can call directly.
# --------------------------------------------------------------------------
class BotController:
    def __init__(self, log_queue: queue.Queue, state_queue: queue.Queue):
        self.log_queue = log_queue
        self.state_queue = state_queue  # posts ("ready", None) / ("error", msg) etc.
        self.loop = None
        self.client = None
        self.voice_client = None
        self.thread = None
        self.audio_helper_proc = None
        self._closing = threading.Event()
        self._client_task = None

    def log(self, msg: str):
        self.log_queue.put(msg)

    def start(self, token: str):
        if self._closing.is_set() or (self.thread and self.thread.is_alive()):
            return
        self.thread = threading.Thread(target=self._run, args=(token,), daemon=True)
        self.thread.start()

    def _run(self, token: str):
        asyncio.run(self._run_client(token))

    async def _run_client(self, token: str):
        self.loop = asyncio.get_running_loop()
        self._client_task = asyncio.current_task()
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        self.client = discord.Client(intents=intents)

        @self.client.event
        async def on_ready():
            self.log(f"Logged in as {self.client.user}")
            self.state_queue.put(("ready", None))

        try:
            if not self._closing.is_set():
                await self.client.start(token)
        except asyncio.CancelledError:
            pass  # Window close cancels login/reconnect as well as active sessions.
        except discord.LoginFailure:
            self.log("Login failed: invalid bot token.")
            self.state_queue.put(("error", "Invalid bot token."))
        except Exception as e:
            self.log(f"Connection error: {e}")
            self.state_queue.put(("error", str(e)))
        finally:
            # Keep the loop alive until voice and gateway cleanup finish.
            self._client_task = None
            await self._close_connections()

    async def _close_connections(self):
        try:
            if self.voice_client:
                self.voice_client.stop()
            self._stop_audio_helper()
        except Exception as e:
            self.log(f"Audio shutdown error: {e}")
        try:
            if self.voice_client:
                await asyncio.wait_for(self.voice_client.disconnect(force=True), timeout=3)
        except Exception as e:
            self.log(f"Voice disconnect error: {e}")
        finally:
            self.voice_client = None
            if self.client:
                try:
                    await asyncio.wait_for(self.client.close(), timeout=3)
                except Exception as e:
                    self.log(f"Bot shutdown error: {e}")

    def _run_coro(self, coro):
        if self._closing.is_set() or not self.loop or not self.loop.is_running():
            coro.close()
            return
        try:
            asyncio.run_coroutine_threadsafe(coro, self.loop)
        except RuntimeError:
            coro.close()  # The loop can finish between the check and scheduling.

    def guilds(self):
        return list(self.client.guilds) if self.client else []

    def join_channel(self, channel):
        async def _join():
            try:
                if self.voice_client and self.voice_client.is_connected():
                    await self.voice_client.move_to(channel)
                else:
                    self.voice_client = await channel.connect()
                self.log(f"Joined '{channel.name}'")
                self.state_queue.put(("joined", None))
            except Exception as e:
                self.log(f"Failed to join channel: {e}")

        self._run_coro(_join())

    class _FFmpegLogSink:
        """File-like object discord.py writes ffmpeg's raw stderr bytes into.

        Without this, FFmpegOpusAudio's error messages are always
        '<no stderr>' since discord.py only captures stderr if given a
        non-fileno file-like object to pipe it into.
        """
        def __init__(self, log_fn):
            self._log = log_fn
            self._buffer = b""

        def write(self, data: bytes):
            self._buffer += data
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._log(f"[ffmpeg] {text}")

        def close(self):
            # discord.py's stderr-pumping thread never calls close()/flush() on
            # this object, so any trailing line ffmpeg writes without a final
            # newline (common for the last, most informative message right
            # before it dies) would otherwise sit in self._buffer forever and
            # never reach the log. Called explicitly once playback stops.
            text = self._buffer.decode("utf-8", errors="replace").strip()
            self._buffer = b""
            if text:
                self._log(f"[ffmpeg] {text}")

    def _pump_helper_stderr(self, proc: subprocess.Popen):
        try:
            for line in proc.stderr:
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    err = json.loads(text).get("error")
                except json.JSONDecodeError:
                    err = None
                if err == "screen_recording_permission_required":
                    self.log(
                        "Audio capture failed: Undertow needs Screen Recording "
                        "permission. Enable it in System Settings > Privacy & "
                        "Security > Screen & System Audio Recording, then quit "
                        "and reopen Undertow. The Audio permissions button in "
                        "Undertow Settings opens that page. If Undertow is already "
                        "enabled after installing a new development build, quit it "
                        "and run: tccutil reset ScreenCapture com.passagesconverge.undertow "
                        "— then reopen it and grant access again."
                    )
                elif err:
                    self.log(f"[audio helper] {err}")
                else:
                    self.log(f"[audio helper] {text}")
        except Exception:
            pass

    def _stop_audio_helper(self):
        proc = self.audio_helper_proc
        self.audio_helper_proc = None
        if proc is None:
            return
        if PLATFORM == "windows":
            proc.stop()
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def start_stream(
        self, source_kind: str, source_value: str, bitrate: int, application: str,
        ffmpeg_path: str, helper_path: str | None = None,
        win_helper: "WindowsAudioHelper | None" = None,
    ):
        async def _stream():
            if not self.voice_client or not self.voice_client.is_connected():
                self.log("Not connected to a voice channel yet.")
                return
            if self.voice_client.is_playing():
                self.log("Already streaming.")
                return

            # Hot, brickwall-limited masters (common in bass-heavy genres) can have true-peak
            # levels that exceed 0 dBFS even though individual samples don't. Re-encoding
            # that through Opus reconstructs those inter-sample peaks and clips them, which
            # is heard as a buzz/fuzz concentrated in the bass. A lookahead limiter with a
            # little headroom below full scale prevents that without touching normal-level audio.
            # release=200 (vs. the 5-50ms default) matters specifically for bass: a kick/sub
            # note's period is often ~15-25ms, so a fast release ramps gain back up within a
            # couple of cycles of the note, amplitude-modulating it at an audible rate -- heard
            # as a buzz right after the hit. Recovering over ~200ms spans many cycles instead,
            # so the gain change stays out of the audible band. asc smooths the gain-reduction
            # envelope itself for the same reason.
            opus_flags = (
                f"-vn -af alimiter=limit=0.9:attack=5:release=200:asc=true:level=false "
                f"-application {application} -vbr on -compression_level 10"
            )
            ffmpeg_log = self._FFmpegLogSink(self.log)
            try:
                if source_kind == "app":
                    if PLATFORM == "windows":
                        self.audio_helper_proc = win_helper.start_capture(source_value)
                        pipe_source = self.audio_helper_proc
                    else:
                        self.audio_helper_proc = subprocess.Popen(
                            [helper_path, "capture", source_value],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=CREATE_NO_WINDOW,
                        )
                        threading.Thread(
                            target=self._pump_helper_stderr,
                            args=(self.audio_helper_proc,), daemon=True,
                        ).start()
                        pipe_source = self.audio_helper_proc.stdout
                    source = discord.FFmpegOpusAudio(
                        source=pipe_source,
                        pipe=True,
                        bitrate=bitrate,
                        executable=ffmpeg_path,
                        before_options="-f f32le -ar 48000 -ac 2",
                        options=opus_flags,
                        stderr=ffmpeg_log,
                    )
                elif PLATFORM == "mac":
                    source = discord.FFmpegOpusAudio(
                        source=source_value,
                        bitrate=bitrate,
                        executable=ffmpeg_path,
                        before_options="-f avfoundation",
                        options=opus_flags,
                        stderr=ffmpeg_log,
                    )
                else:
                    source = discord.FFmpegOpusAudio(
                        source=f"audio={source_value}",
                        bitrate=bitrate,
                        executable=ffmpeg_path,
                        before_options="-f dshow",
                        options=opus_flags,
                        stderr=ffmpeg_log,
                    )
            except Exception as e:
                self.log(f"Failed to start FFmpeg source: {e}")
                self._stop_audio_helper()
                return

            def after_playing(error):
                ffmpeg_log.close()
                if error:
                    self.log(f"Stream stopped with error: {error}")
                else:
                    self.log("Stream ended.")
                self._stop_audio_helper()

            self.voice_client.play(source, after=after_playing)
            self.log("Streaming started.")

        self._run_coro(_stream())

    def stop_stream(self):
        async def _stop():
            if self.voice_client and self.voice_client.is_playing():
                self.voice_client.stop()
                self.log("Stopped streaming.")
            self._stop_audio_helper()

        self._run_coro(_stop())

    def disconnect(self):
        async def _dc():
            if self.voice_client:
                await self.voice_client.disconnect()
                self.voice_client = None
                self.log("Left the voice channel.")
            self._stop_audio_helper()

        self._run_coro(_dc())

    def shutdown(self):
        first_request = not self._closing.is_set()
        self._closing.set()
        if first_request and self.loop and self._client_task:
            try:
                self.loop.call_soon_threadsafe(
                    lambda: self._client_task.cancel() if self._client_task else None
                )
            except RuntimeError:
                pass  # Already closed after a failed login or connection loss.
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=10)
            if self.thread.is_alive():
                self.log("Bot shutdown timed out; Discord may take time to show it offline.")
        self._stop_audio_helper()


# --------------------------------------------------------------------------
# Shared read-only Text helper: state="disabled" blocks mouse-driven interaction
# entirely (selection, and -- crucially -- tag_bind click callbacks like the
# instructions links below), not just typing. Staying in "normal" state and
# filtering edit keystrokes instead keeps both working.
# --------------------------------------------------------------------------
_READONLY_ALLOWED_KEYSYMS = {
    "Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
    "Shift_L", "Shift_R", "Control_L", "Control_R",
}


def _block_text_edit(event):
    ctrl_held = bool(event.state & 0x4)
    if ctrl_held and event.keysym.lower() in ("c", "a", "insert"):
        return None
    if event.keysym in _READONLY_ALLOWED_KEYSYMS:
        return None
    return "break"


def make_text_readonly(text: tk.Text):
    text.bind("<Key>", _block_text_edit)


# --------------------------------------------------------------------------
# Instructions window
# --------------------------------------------------------------------------
_INLINE_MARKUP_RE = re.compile(r"\*\*(.+?)\*\*|`(.+?)`|\[(.+?)\]\((.+?)\)")


def _render_instructions_page(text: tk.Text, body: str):
    """Renders the small markup described above INSTRUCTIONS_PAGES into a
    read-only Text widget: headings, numbered/bulleted steps that wrap with a
    hanging indent, and inline **bold**/`code`/[link](url) spans."""
    colors = ttk.Style().colors
    text.tag_configure("heading", font=(UI_FONT, 13, "bold"), spacing1=10, spacing3=6, foreground=colors.primary)
    text.tag_configure("bold", font=(UI_FONT, 12, "bold"))
    text.tag_configure("mono", font=(MONO_FONT, 11), foreground=colors.secondary)
    text.tag_configure("step", lmargin1=4, lmargin2=22, spacing3=8)
    text.tag_configure("bullet", lmargin1=20, lmargin2=38, spacing3=4)
    text.tag_configure("body", spacing3=8)

    link_count = 0

    def insert_link(label: str, url: str, line_tag: str):
        nonlocal link_count
        link_count += 1
        tag = f"link{link_count}"
        text.tag_configure(tag, foreground=colors.info, underline=True)
        text.tag_bind(tag, "<Enter>", lambda _e: text.config(cursor=LINK_CURSOR))
        text.tag_bind(tag, "<Leave>", lambda _e: text.config(cursor=""))
        text.tag_bind(tag, "<Button-1>", lambda _e, u=url: webbrowser.open(u))
        text.insert("end", label, (line_tag, tag))

    def insert_inline(line: str, line_tag: str):
        pos = 0
        for m in _INLINE_MARKUP_RE.finditer(line):
            if m.start() > pos:
                text.insert("end", line[pos:m.start()], (line_tag,))
            if m.group(1) is not None:
                text.insert("end", m.group(1), (line_tag, "bold"))
            elif m.group(2) is not None:
                text.insert("end", m.group(2), (line_tag, "mono"))
            else:
                insert_link(m.group(3), m.group(4), line_tag)
            pos = m.end()
        text.insert("end", line[pos:] + "\n", (line_tag,))

    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("## "):
            insert_inline(line[3:], "heading")
        elif re.match(r"^\d+\.\s", line):
            insert_inline(line, "step")
        elif line.startswith("- "):
            insert_inline("•  " + line[2:], "bullet")
        else:
            insert_inline(line, "body")


class InstructionsWindow(tk.Toplevel):
    def __init__(self, parent, show_on_startup: bool, on_close_callback, dark_mode: bool):
        super().__init__(parent)
        self.title("How to set up Undertow")
        self.geometry("640x560")
        self.minsize(520, 420)
        self.on_close_callback = on_close_callback
        if PLATFORM == "windows":
            set_windows_titlebar_dark_mode(self, dark_mode)

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        for title, body in INSTRUCTIONS_PAGES:
            page = ttk.Frame(notebook)
            notebook.add(page, text=title)

            scrollbar = ttk.Scrollbar(page)
            scrollbar.pack(side="right", fill="y")

            colors = ttk.Style().colors
            text = tk.Text(
                page, wrap="word", yscrollcommand=scrollbar.set,
                font=(UI_FONT, 12), padx=10, pady=10, borderwidth=0,
                background=colors.bg, foreground=colors.fg, insertbackground=colors.fg,
                selectbackground=colors.selectbg, selectforeground=colors.selectfg,
                autostyle=False,
            )
            _render_instructions_page(text, body)
            make_text_readonly(text)
            text.pack(side="left", fill="both", expand=True)
            scrollbar.config(command=text.yview)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=10, pady=(0, 10))

        self.show_var = tk.BooleanVar(value=show_on_startup)
        ttk.Checkbutton(
            bottom, text="Show this on startup", variable=self.show_var,
            command=self._notify,
        ).pack(side="left")

        ttk.Button(bottom, text="Close", command=self.destroy).pack(side="right")

    def _notify(self):
        self.on_close_callback(self.show_var.get())


def source_key(kind: str, value: str) -> str:
    return f"{kind}|{value}"


# --------------------------------------------------------------------------
# Settings window: lets the user hide sources they never want to see in the
# Audio Source dropdown (e.g. Finder, Terminal, a device they never use).
# --------------------------------------------------------------------------
class SettingsWindow(tk.Toplevel):
    def __init__(self, parent, entries, hidden_keys: set, on_change, dark_mode: bool, on_dark_mode_change):
        super().__init__(parent)
        self.title("Settings")
        self.geometry("420x520")
        self.on_change = on_change
        self.on_dark_mode_change = on_dark_mode_change
        if PLATFORM == "windows":
            set_windows_titlebar_dark_mode(self, dark_mode)

        appearance_frame = ttk.LabelFrame(self, text="Appearance")
        appearance_frame.pack(fill="x", padx=10, pady=(10, 4))
        self.dark_mode_var = tk.BooleanVar(value=dark_mode)
        ttk.Checkbutton(
            appearance_frame, text="Dark mode", variable=self.dark_mode_var,
            command=self._on_dark_mode_toggled, bootstyle="round-toggle",
        ).pack(anchor="w", padx=8, pady=8)

        ttk.Label(
            self,
            text="Uncheck any source you don't want to see in the\nAudio Source dropdown.",
            justify="left",
        ).pack(anchor="w", padx=10, pady=(6, 4))

        container = ttk.Frame(self)
        container.pack(fill="both", expand=True, padx=10, pady=4)

        self._canvas = canvas = tk.Canvas(
            container, highlightthickness=0, background=ttk.Style().colors.bg, autostyle=False,
        )
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        list_frame = ttk.Frame(canvas)

        list_frame.bind(
            "<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=list_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.vars = {}
        if not entries:
            ttk.Label(
                list_frame, text="No sources found. Click Refresh on the main window first."
            ).pack(anchor="w", padx=4, pady=4)
        for kind, value, label in entries:
            key = source_key(kind, value)
            var = tk.BooleanVar(value=key not in hidden_keys)
            self.vars[key] = var
            ttk.Checkbutton(list_frame, text=label, variable=var).pack(anchor="w", padx=4, pady=2)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(bottom, text="Done", command=self._on_done).pack(side="right")
        ttk.Label(bottom, text=f"Undertow v{APP_VERSION} ({APP_BUILD})", bootstyle="secondary").pack(side="left")
        ttk.Button(self, text="FFmpeg / Opus licenses and source", command=self._show_audio_licenses).pack(
            anchor="w", padx=10, pady=(0, 10),
        )
        if PLATFORM == "mac":
            ttk.Button(self, text="Audio permissions…", command=lambda: subprocess.run(
                ["open", SCREEN_RECORDING_SETTINGS_URL], check=False,
            )).pack(anchor="w", padx=10, pady=(0, 10))

    def _show_audio_licenses(self):
        window = tk.Toplevel(self)
        window.title("Audio component licenses")
        window.geometry("680x480")
        text = tk.Text(window, wrap="word", padx=12, pady=12)
        scrollbar = ttk.Scrollbar(window, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        directory = Path(resource_path("resources/ffmpeg-licenses"))
        if directory.is_dir():
            files = sorted(directory.iterdir(), key=lambda p: (p.name != "NOTICE.txt", p.name))
            for path in files:
                if path.is_file():
                    text.insert("end", f"{path.name}\n\n{path.read_text(encoding='utf-8')}\n\n")
        else:
            text.insert("end", "No bundled FFmpeg license records found. Development builds may use a system FFmpeg; check that installation's license.")
        text.configure(state="disabled")
        source_url = "https://github.com/PassagesConverge/undertow/releases"
        metadata = directory / "build.json"
        if metadata.is_file():
            source_url = json.loads(metadata.read_text(encoding="utf-8"))["source_url"]
        ttk.Button(window, text="Download corresponding source", command=lambda: webbrowser.open(
            source_url
        )).pack(pady=8)

    def _on_done(self):
        hidden = {key for key, var in self.vars.items() if not var.get()}
        self.on_change(hidden)
        self.destroy()

    def _on_dark_mode_toggled(self):
        self.on_dark_mode_change(self.dark_mode_var.get())
        self._canvas.configure(background=ttk.Style().colors.bg)


# --------------------------------------------------------------------------
# Rounded card container: plain ttk has no rounded-corner support, so the fill
# is rasterized with PIL onto a Canvas and redrawn whenever the card resizes.
# Actual content lives in `.body`, a plain tk.Frame placed inset far enough
# from the canvas edges that its square corners never reach the curved
# region -- that's what makes the seam between the two invisible.
# --------------------------------------------------------------------------
class RoundedCard(tk.Canvas):
    RADIUS = 14
    INSET = CARD_PADDING

    def __init__(self, parent, fill: str, page_bg: str, radius: int = RADIUS, auto_height: bool = True):
        # autostyle=False on both: ttkbootstrap monkeypatches every classic Tk widget
        # constructor (Frame, Canvas, ...) to re-apply the theme's default colors
        # right after __init__ returns, which silently clobbers an explicit
        # background= argument unless this is passed to opt out. Without it, this
        # canvas/frame ignore the color they were just given and fall back to the
        # theme's flat background -- which happens to be invisible for the canvas
        # itself (page_bg is defined to match the theme bg) but very visible for
        # `.body`, whose card_fill is intentionally a different tone.
        super().__init__(parent, highlightthickness=0, background=page_bg, bd=0, autostyle=False)
        self._fill = fill
        self._page_bg = page_bg
        self._radius = radius
        # auto_height cards (the setup steps) size themselves to their content and
        # ignore whatever extra height packing gives them; the one non-auto-height
        # card (Status) does the opposite -- it fills whatever space `pack(fill="both",
        # expand=True)` hands it, growing/shrinking with the window.
        self._auto_height = auto_height
        self._photo = None
        self._redraw_job = None
        self.body = tk.Frame(self, background=fill, autostyle=False)
        self._body_window = self.create_window(
            self.INSET, self.INSET, anchor="nw", window=self.body,
        )
        self.bind("<Configure>", self._on_configure)

    def sync_height(self):
        """Resizes the canvas to fit `.body`'s current content height. Call after
        populating (or changing) an auto_height card's content, once its widgets
        have real requested sizes (i.e. after an update_idletasks())."""
        if not self._auto_height:
            return
        self.configure(height=self.body.winfo_reqheight() + 2 * self.INSET)

    def set_colors(self, fill: str, page_bg: str):
        self._fill = fill
        self._page_bg = page_bg
        self.body.configure(background=fill)
        self.configure(background=page_bg)
        self._redraw()

    def _on_configure(self, _event):
        if self._redraw_job:
            self.after_cancel(self._redraw_job)
        # Debounced: <Configure> fires on every pixel during an interactive
        # window resize, and re-rasterizing the rounded rect is too slow to
        # do on every one of those without visibly lagging the drag.
        self._redraw_job = self.after(16, self._redraw)

    def _redraw(self):
        self._redraw_job = None
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return

        # Rasterized at 3x and downsampled with LANCZOS for anti-aliased
        # corners -- PIL's rounded_rectangle draws jagged at 1x.
        scale = 3
        base = Image.new("RGB", (w * scale, h * scale), self._page_bg)
        mask = Image.new("L", (w * scale, h * scale), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, w * scale - 1, h * scale - 1),
            radius=self._radius * scale, fill=255,
        )
        fill_layer = Image.new("RGB", (w * scale, h * scale), self._fill)
        base.paste(fill_layer, (0, 0), mask)
        img = base.resize((w, h), Image.LANCZOS)

        self._photo = ImageTk.PhotoImage(img)
        self.delete("bg")
        self.create_image(0, 0, anchor="nw", image=self._photo, tags="bg")
        self.tag_lower("bg")

        body_w = max(1, w - 2 * self.INSET)
        if self._auto_height:
            self.itemconfig(self._body_window, width=body_w)
        else:
            body_h = max(1, h - 2 * self.INSET)
            self.itemconfig(self._body_window, width=body_w, height=body_h)


# --------------------------------------------------------------------------
# Pill-shaped button: plain ttk.Button has no rounding at all in this theme
# (its "TButton" element is a flat rectangle -- see ttkbootstrap's
# create_button_style, which sets darkcolor/lightcolor/bordercolor all equal to
# the fill, i.e. no bevel or corner image of any kind). This draws a true
# rounded-rect (radius = half the button's height, so it reads as a pill) the
# same way RoundedCard does, and standardizes padding across bootstyles so
# buttons next to each other are the same height regardless of which color/
# semantic style they use -- ttkbootstrap's own per-bootstyle padding differs
# enough (10,5) that adjacent buttons visibly mismatched.
# --------------------------------------------------------------------------
class RoundedButton(tk.Canvas):
    PADDING = (18, 11)

    def __init__(
        self, parent, text, command=None, bootstyle="primary", state="normal",
        padding=None, font=None, page_bg="#000000",
    ):
        super().__init__(
            parent,
            highlightthickness=0,
            bd=0,
            cursor=LINK_CURSOR,
            takefocus=True,
            autostyle=False,
        )
        self._text = text
        self._command = command
        self._bootstyle = bootstyle
        self._state = state
        self._padding = padding or self.PADDING
        self._font = font or (UI_FONT, 10, "bold")
        self._page_bg = page_bg
        self._photo = None
        self._pressed = False
        self._hover = False
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind(
            "<Key-Return>",
            lambda _e: self._command() if self._command and self._state != "disabled" else None,
        )
        self.bind(
            "<Key-space>",
            lambda _e: self._command() if self._command and self._state != "disabled" else None,
        )
        self.refresh_colors()

    def config(self, **kwargs):
        recolor = False
        for key in ("text", "state", "bootstyle"):
            if key in kwargs:
                setattr(self, f"_{key}", kwargs.pop(key))
                recolor = True
        if kwargs:
            super().config(**kwargs)
        if recolor:
            self.refresh_colors()

    configure = config

    def cget(self, key):
        if key in ("text", "state", "bootstyle"):
            return getattr(self, f"_{key}")
        return super().cget(key)

    def refresh_colors(self, page_bg: str = None):
        colors = ttk.Style().colors
        if page_bg is not None:
            self._page_bg = page_bg
        base_map = {
            "primary": colors.primary, "secondary": colors.secondary,
            "success": colors.success, "danger": colors.danger,
        }
        self._base = base_map.get(self._bootstyle, colors.primary)
        self._fg = colors.selectfg
        self._disabled_bg = TBColors.make_transparent(0.16, colors.fg, self._page_bg)
        self._disabled_fg = TBColors.make_transparent(0.45, colors.fg, self._page_bg)
        self._hover_bg = TBColors.make_transparent(0.88, self._base, self._page_bg)
        self._pressed_bg = TBColors.make_transparent(0.76, self._base, self._page_bg)
        self._resize_to_text()

    def _current_colors(self):
        if self._state == "disabled":
            return self._disabled_bg, self._disabled_fg
        if self._pressed:
            return self._pressed_bg, self._fg
        if self._hover:
            return self._hover_bg, self._fg
        return self._base, self._fg

    def _resize_to_text(self):
        f = tkfont.Font(family=self._font[0], size=self._font[1], weight=self._font[2])
        pad_x, pad_y = self._padding
        w = f.measure(self._text) + pad_x * 2
        h = f.metrics("linespace") + pad_y * 2
        self.configure(width=w, height=h)
        self._redraw()

    def _redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        radius = h // 2
        fill, fg = self._current_colors()

        scale = 3
        base = Image.new("RGB", (w * scale, h * scale), self._page_bg)
        mask = Image.new("L", (w * scale, h * scale), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, w * scale - 1, h * scale - 1), radius=radius * scale, fill=255,
        )
        fill_layer = Image.new("RGB", (w * scale, h * scale), fill)
        base.paste(fill_layer, (0, 0), mask)
        img = base.resize((w, h), Image.LANCZOS)

        self._photo = ImageTk.PhotoImage(img)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._photo)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

    def _on_enter(self, _e):
        if self._state != "disabled":
            self._hover = True
            self._redraw()

    def _on_leave(self, _e):
        self._hover = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _e):
        if self._state != "disabled":
            self.focus_set()
            self._pressed = True
            self._redraw()

    def _on_release(self, event):
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        if was_pressed and inside and self._state != "disabled" and self._command:
            self._command()


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class App(ttk.Window):
    def __init__(self):
        self.config_data = load_config()
        self.dark_mode = self.config_data.get("dark_mode", True)
        super().__init__(themename=DARK_THEME if self.dark_mode else LIGHT_THEME)
        self.title("Undertow")
        self.geometry("780x940")
        self.minsize(680, 820)
        self.resizable(True, True)
        self._set_window_icon()
        if PLATFORM == "windows":
            set_windows_titlebar_dark_mode(self, self.dark_mode)

        self.log_queue = queue.Queue()
        self.state_queue = queue.Queue()
        self.controller = BotController(self.log_queue, self.state_queue)
        self.ffmpeg_path = get_ffmpeg_path()
        self.audio_helper_path = get_audio_helper_path()
        self.win_helper = get_windows_audio_helper()

        self.guild_map = {}   # name -> guild object
        self.channel_map = {}  # name -> channel object
        self.source_map = {}   # combobox label -> ("device", value) | ("app", bundle_id)
        self._last_devices = []  # cache for the Settings window: [(value, name), ...]
        self._last_apps = []     # cache for the Settings window: [(bundle_id, name), ...]
        self.hidden_sources = set(self.config_data.get("hidden_sources", []))
        self._button_layout_mode = None
        self._cards = []  # RoundedCard instances, recolored together on theme toggle
        self._card_fill_frames = []  # plain tk.Frames tinted to match a card, same deal
        self._card_buttons = []  # RoundedButtons living inside a card (page_bg = card_fill)
        self._page_buttons = []  # RoundedButtons living directly on the page (page_bg = page_bg)
        self._instructions_window = None
        self._settings_window = None

        self._configure_custom_styles()
        self._build_ui()
        fix_combobox_arrow_centering()
        self.bind("<Configure>", self._on_window_resize)
        self.after(150, self._poll_queues)
        self._closing_ui = False
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if PLATFORM == "mac":
            self.createcommand("::tk::mac::Quit", self._on_close)

        if self.config_data.get("show_instructions_on_startup", True):
            self.after(300, self._show_instructions)

        if self.config_data.get("token", "").strip():
            self.after(200, self._on_connect)

    def _set_window_icon(self):
        if PLATFORM == "windows":
            ico_path = resource_path(os.path.join("resources", "icon.ico"))
            if os.path.exists(ico_path):
                self.iconbitmap(default=ico_path)
                self._apply_windows_titlebar_icon(ico_path)
                return

        icon_path = resource_path(os.path.join("resources", "icon.png"))
        if os.path.exists(icon_path):
            self._icon_image = tk.PhotoImage(file=icon_path)
            self.iconphoto(True, self._icon_image)

    def _apply_windows_titlebar_icon(self, ico_path: str):
        """Tk's iconbitmap() on Windows only swaps the icon on the shared Tk window
        *class* (via SetClassLongPtr), not this specific window instance -- and in
        practice the small (title bar/taskbar/Volume Mixer) variant it builds
        internally sometimes comes back null even when the large one succeeds
        (verified over ctypes via GetClassLongPtr/WM_GETICON). Loading the icon
        ourselves via LoadImageW and pushing it directly with WM_SETICON sidesteps
        Tk's icon handling entirely and reliably shows up everywhere, since the title
        bar, taskbar, and Volume Mixer all read the same per-window icon.
        """
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.SendMessageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        GA_ROOT = 2
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        WM_SETICON = 0x80
        ICON_SMALL = 0
        ICON_BIG = 1
        SM_CXSMICON, SM_CYSMICON = 49, 50
        SM_CXICON, SM_CYICON = 11, 12

        cx_small = user32.GetSystemMetrics(SM_CXSMICON)
        cy_small = user32.GetSystemMetrics(SM_CYSMICON)
        cx_big = user32.GetSystemMetrics(SM_CXICON)
        cy_big = user32.GetSystemMetrics(SM_CYICON)

        # Kept alive on self -- WM_SETICON just stores the handle, it doesn't take
        # ownership of a copy, so the icon needs to outlive this call.
        self._win_hicon_small = user32.LoadImageW(
            None, ico_path, IMAGE_ICON, cx_small, cy_small, LR_LOADFROMFILE)
        self._win_hicon_big = user32.LoadImageW(
            None, ico_path, IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE)

        self.update()
        hwnd = user32.GetAncestor(self.winfo_id(), GA_ROOT)
        if not hwnd:
            return
        if self._win_hicon_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, self._win_hicon_small)
        if self._win_hicon_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, self._win_hicon_big)

    # -- Styling ---------------------------------------------------------
    def _configure_custom_styles(self):
        """(Re)derives the app's card/page surface tones from the active theme and
        (re)configures every custom ttk style that depends on them. Called once at
        startup and again after each dark/light toggle, since `theme_use()` rebuilds
        ttkbootstrap's styles from scratch and would otherwise wipe these."""
        theme_name = DARK_THEME if self.dark_mode else LIGHT_THEME
        tones = SURFACE_TONES[theme_name]
        self.page_bg = tones["page"]
        self.card_fill = tones["card"]
        colors = ttk.Style().colors

        style = ttk.Style()
        style.configure(".", font=(UI_FONT, 10))
        style.configure("TButton", font=(UI_FONT, 10))

        # Card interiors sit on self.card_fill, one step lighter/whiter than the
        # page background -- the default TLabel/TCheckbutton styles are themed
        # against the *page* background, so anything placed inside a card needs
        # its own style or its corners show as a mismatched box.
        style.configure("Card.TLabel", background=self.card_fill, foreground=colors.fg)
        style.configure("CardMuted.TLabel", background=self.card_fill, foreground=colors.secondary)
        style.configure(
            "CardHeading.TLabel", background=self.card_fill, foreground=colors.fg,
            font=(UI_FONT, 11, "bold"),
        )
        style.configure("Card.TCheckbutton", background=self.card_fill, foreground=colors.fg)

        style.configure("Brand.TLabel", font=(UI_FONT, 19, "bold"))
        style.configure("Tagline.TLabel", foreground=colors.secondary, font=(UI_FONT, 9))

        for card in self._cards:
            card.set_colors(self.card_fill, self.page_bg)
        for frame in self._card_fill_frames:
            frame.configure(background=self.card_fill)
        for btn in self._card_buttons:
            btn.refresh_colors(self.card_fill)
        for btn in self._page_buttons:
            btn.refresh_colors(self.page_bg)

    # -- UI construction -----------------------------------------------
    def _make_card(self, title: str, expand: bool = False) -> tk.Frame:
        """Creates a rounded card packed below whatever was packed last, with a
        bold heading already placed at its top, and returns the body frame the
        caller should grid/pack the rest of the card's content into."""
        card = RoundedCard(self, fill=self.card_fill, page_bg=self.page_bg, auto_height=not expand)
        card.pack(fill="both" if expand else "x", expand=expand, padx=PAGE_MARGIN, pady=(0, CARD_GAP))
        self._cards.append(card)
        ttk.Label(card.body, text=title, style="CardHeading.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 12),
        )
        return card.body

    def _build_ui(self):
        self.configure(background=self.page_bg)

        header = ttk.Frame(self)
        header.pack(fill="x", padx=PAGE_MARGIN, pady=(PAGE_MARGIN, CARD_GAP))
        header.columnconfigure(1, weight=1)

        icon_path = resource_path(os.path.join("resources", "icon.png"))
        if os.path.exists(icon_path):
            with Image.open(icon_path) as img:
                brand_icon = img.convert("RGBA").resize((36, 36), Image.LANCZOS)
            self._brand_icon = ImageTk.PhotoImage(brand_icon)
            ttk.Label(header, image=self._brand_icon).grid(row=0, column=0, rowspan=2, padx=(0, 10))

        ttk.Label(header, text="Undertow", style="Brand.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(
            header, text="Stream your desktop audio into a Discord voice channel.",
            style="Tagline.TLabel",
        ).grid(row=1, column=1, sticky="w")

        nav = ttk.Frame(header)
        nav.grid(row=0, column=2, rowspan=2, sticky="e")
        ttk.Button(nav, text="Settings", command=self._show_settings, bootstyle="link").pack(side="left")
        ttk.Button(nav, text="Instructions", command=self._show_instructions, bootstyle="link").pack(
            side="left", padx=(12, 0),
        )

        # -- Card 1: Bot Token --------------------------------------------------
        token_body = self._make_card("① Bot Token")
        token_body.columnconfigure(0, weight=1)
        self.token_var = tk.StringVar(value=self.config_data.get("token", ""))
        self.token_entry = ttk.Entry(token_body, textvariable=self.token_var, show="*")
        self.token_entry.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        self.show_token_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            token_body, text="Show", variable=self.show_token_var,
            command=self._toggle_token_visibility, style="Card.TCheckbutton",
        ).grid(row=1, column=1, padx=(0, 10))
        self.connect_btn = RoundedButton(
            token_body, "Connect", command=self._on_connect, bootstyle="primary", page_bg=self.card_fill,
        )
        self.connect_btn.grid(row=1, column=2)
        self._card_buttons.append(self.connect_btn)

        # -- Card 2: Server & Voice Channel --------------------------------------
        channel_body = self._make_card("② Server & Voice Channel")
        channel_body.columnconfigure(1, weight=1)
        ttk.Label(channel_body, text="Server:", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=(0, 8),
        )
        self.guild_combo = ttk.Combobox(channel_body, state="readonly")
        self.guild_combo.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        self.guild_combo.bind("<<ComboboxSelected>>", self._on_guild_selected)

        ttk.Label(channel_body, text="Channel:", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10),
        )
        self.channel_combo = ttk.Combobox(channel_body, state="readonly")
        self.channel_combo.grid(row=2, column=1, sticky="ew")

        channel_btn_row = tk.Frame(channel_body, background=self.card_fill, autostyle=False)
        channel_btn_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        self._card_fill_frames.append(channel_btn_row)
        self.join_btn = RoundedButton(
            channel_btn_row, "Join Channel", command=self._on_join, state="disabled", bootstyle="primary",
            page_bg=self.card_fill,
        )
        self.join_btn.pack(side="left")
        self.leave_btn = RoundedButton(
            channel_btn_row, "Leave Channel", command=self._on_leave, state="disabled", bootstyle="secondary",
            page_bg=self.card_fill,
        )
        self.leave_btn.pack(side="left", padx=(10, 0))
        self._card_buttons.extend([self.join_btn, self.leave_btn])

        # -- Card 3: Audio Source -------------------------------------------------
        audio_body = self._make_card("③ Audio Source")
        audio_body.columnconfigure(1, weight=1)
        ttk.Label(audio_body, text="Source:", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=(0, 8),
        )
        self.source_combo = ttk.Combobox(audio_body, state="readonly")
        self.source_combo.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        refresh_btn = RoundedButton(
            audio_body, "Refresh", command=self._refresh_sources, bootstyle="secondary", page_bg=self.card_fill,
        )
        refresh_btn.grid(row=1, column=2, padx=(10, 0), pady=(0, 8))
        self._card_buttons.append(refresh_btn)

        ttk.Label(audio_body, text="Bitrate (kbps):", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=(0, 8),
        )
        saved_bitrate = str(self.config_data.get("bitrate", 128))
        bitrate_values = DISCORD_BITRATES if saved_bitrate in DISCORD_BITRATES else DISCORD_BITRATES + [saved_bitrate]
        self.bitrate_var = tk.StringVar(value=saved_bitrate)
        ttk.Combobox(
            audio_body, textvariable=self.bitrate_var,
            values=bitrate_values, state="readonly", width=8,
        ).grid(row=2, column=1, sticky="w", pady=(0, 8))

        ttk.Label(audio_body, text="Mode:", style="Card.TLabel").grid(row=3, column=0, sticky="w", padx=(0, 10))
        self.application_var = tk.StringVar(value=self.config_data.get("application", "audio"))
        ttk.Combobox(
            audio_body, textvariable=self.application_var,
            values=["audio", "voip", "lowdelay"], state="readonly", width=15,
        ).grid(row=3, column=1, sticky="w")

        # -- Hero action row (deliberately not a card -- keeps Start/Stop the most
        # visually prominent thing on the page rather than boxed in with everything
        # else) -----------------------------------------------------------------
        self.btn_frame = ttk.Frame(self)
        self.btn_frame.pack(fill="x", padx=PAGE_MARGIN, pady=(0, CARD_GAP))
        hero_font = (UI_FONT, 12, "bold")
        hero_padding = (24, 14)
        self.stream_btn = RoundedButton(
            self.btn_frame, "▶  Start Streaming", command=self._on_stream, state="disabled", bootstyle="success",
            page_bg=self.page_bg, font=hero_font, padding=hero_padding,
        )
        self.stop_btn = RoundedButton(
            self.btn_frame, "■  Stop", command=self._on_stop, state="disabled", bootstyle="danger",
            page_bg=self.page_bg, font=hero_font, padding=hero_padding,
        )
        self._page_buttons.extend([self.stream_btn, self.stop_btn])
        self._layout_action_buttons(self.winfo_width())

        # -- Card 4: Status -------------------------------------------------------
        status_body = self._make_card("Status", expand=True)
        self.log_text = tk.Text(
            status_body, height=10, wrap="word", borderwidth=0, highlightthickness=0, relief="flat",
            exportselection=False,
        )
        self._recolor_log_text()
        self.log_text.grid(row=1, column=0, columnspan=3, sticky="nsew")
        status_body.rowconfigure(1, weight=1)
        status_body.columnconfigure(0, weight=1)
        make_text_readonly(self.log_text)
        self.log_text.bind("<Control-a>", self._select_all_log)
        self.log_text.bind("<Control-c>", self._copy_log_selection)
        self.log_text.bind("<<Copy>>", self._copy_log_selection)
        self.log_text.bind("<Button-3>", self._show_log_context_menu)
        if PLATFORM == "mac":
            self.log_text.bind("<Command-a>", self._select_all_log)
            self.log_text.bind("<Command-c>", self._copy_log_selection)
            self.log_text.bind("<Button-2>", self._show_log_context_menu)
            self.log_text.bind("<Control-Button-1>", self._show_log_context_menu)

        copy_log_btn = RoundedButton(
            status_body, "Copy Log", command=self._copy_full_log,
            bootstyle="secondary", page_bg=self.card_fill,
        )
        copy_log_btn.grid(row=0, column=2, sticky="e", pady=(0, 12))
        self._card_buttons.append(copy_log_btn)

        self._log_menu = tk.Menu(self, tearoff=0)
        self._log_menu.add_command(label="Copy", command=self._copy_log_selection)
        self._log_menu.add_command(label="Copy Log", command=self._copy_full_log)
        self._log_menu.add_command(label="Select All", command=self._select_all_log)

        self.update_idletasks()
        for card in self._cards:
            card.sync_height()

        self._refresh_sources()

    def _layout_action_buttons(self, width: int):
        mode = "stacked" if width < 680 else "row"
        if mode == self._button_layout_mode:
            return

        for btn in (self.stream_btn, self.stop_btn):
            btn.pack_forget()

        if mode == "row":
            self.stream_btn.pack(side="left", fill="x", expand=True, padx=6)
            self.stop_btn.pack(side="left", fill="x", expand=True, padx=6)
        else:
            self.stream_btn.pack(fill="x", padx=6, pady=(0, 6))
            self.stop_btn.pack(fill="x", padx=6, pady=(0, 4))

        self._button_layout_mode = mode

    def _on_window_resize(self, event):
        if event.widget is self:
            self._layout_action_buttons(event.width)

    def _toggle_token_visibility(self):
        self.token_entry.config(show="" if self.show_token_var.get() else "*")

    def _recolor_log_text(self):
        colors = ttk.Style().colors
        self.log_text.configure(
            background=colors.inputbg, foreground=colors.inputfg, insertbackground=colors.fg,
            selectbackground=colors.selectbg, selectforeground=colors.selectfg,
            font=(MONO_FONT, 10),
        )
        self.log_text.tag_configure("log-success", foreground=colors.success)
        self.log_text.tag_configure("log-error", foreground=colors.danger)

    def _set_dark_mode(self, dark: bool):
        self.dark_mode = dark
        ttk.Style().theme_use(DARK_THEME if dark else LIGHT_THEME)
        fix_combobox_arrow_centering()
        self._configure_custom_styles()
        self.configure(background=self.page_bg)
        self._recolor_log_text()
        if PLATFORM == "windows":
            set_windows_titlebar_dark_mode(self, dark)
            # Instructions/Settings are separate native windows with their own
            # title bars -- each needs this applied individually. Settings is the
            # only one that can plausibly be open while this fires (it's what
            # owns the dark-mode toggle), but check both for robustness.
            for window in (self._instructions_window, self._settings_window):
                if window is not None and window.winfo_exists():
                    set_windows_titlebar_dark_mode(window, dark)
        self.config_data["dark_mode"] = dark
        save_config(self.config_data)

    @staticmethod
    def _focus_existing_window(window) -> bool:
        """If `window` is a still-open Toplevel, brings it to front and returns
        True. Returns False if it's None or already destroyed, meaning the
        caller should open a fresh one."""
        if window is None or not window.winfo_exists():
            return False
        window.deiconify()
        window.lift()
        window.focus_force()
        return True

    def _show_instructions(self):
        if self._focus_existing_window(self._instructions_window):
            return

        show_on_startup = self.config_data.get("show_instructions_on_startup", True)

        def on_toggle(value: bool):
            self.config_data["show_instructions_on_startup"] = value
            save_config(self.config_data)

        self._instructions_window = InstructionsWindow(self, show_on_startup, on_toggle, self.dark_mode)

    def _show_settings(self):
        if self._focus_existing_window(self._settings_window):
            return

        entries = [("device", value, f"Device: {name}") for value, name in self._last_devices]
        entries += [("app", bundle_id, f"App: {name}") for bundle_id, name in self._last_apps]
        self._settings_window = SettingsWindow(
            self, entries, self.hidden_sources, self._on_hidden_sources_changed,
            self.dark_mode, self._set_dark_mode,
        )

    def _on_hidden_sources_changed(self, hidden_keys: set):
        self.hidden_sources = hidden_keys
        self.config_data["hidden_sources"] = sorted(hidden_keys)
        save_config(self.config_data)
        self._refresh_sources()

    # -- Actions ----------------------------------------------------------
    def _append_log(self, msg: str):
        lowered = msg.lower()
        if any(word in lowered for word in ("fail", "error", "invalid")):
            tag = "log-error"
        elif any(word in lowered for word in ("logged in", "joined", "started", "connected")):
            tag = "log-success"
        else:
            tag = ()
        self.log_text.insert("end", msg + "\n", tag)
        self.log_text.see("end")

    def _select_all_log(self, _event=None):
        self.log_text.focus_set()
        self.log_text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_log_selection(self, _event=None):
        try:
            selected = self.log_text.get("sel.first", "sel.last")
        except tk.TclError:
            return "break"
        self.clipboard_clear()
        self.clipboard_append(selected)
        return "break"

    def _copy_full_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log_text.get("1.0", "end-1c"))

    def _show_log_context_menu(self, event):
        try:
            self._log_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._log_menu.grab_release()
        return "break"

    def _refresh_sources(self):
        # list_audio_devices()/list_running_apps() shell out to ffmpeg and the
        # audio helper and can take several seconds. Doing that on the main
        # thread would freeze the whole GUI (including the Stop button) for
        # the duration, which is especially bad right after closing the
        # Settings window while a stream is already running. Run the scan on
        # a background thread and apply the results back on the main thread.
        self._append_log("Scanning audio sources…")
        threading.Thread(target=self._fetch_sources, daemon=True).start()

    def _fetch_sources(self):
        devices = list_audio_devices(self.ffmpeg_path)
        apps, permission_denied = list_running_apps(self.audio_helper_path, self.win_helper)
        self.after(0, self._apply_sources, devices, apps, permission_denied)

    def _apply_sources(self, devices, apps, permission_denied):
        self.source_map = {}
        labels = []

        for value, name in devices:
            if source_key("device", value) in self.hidden_sources:
                continue
            label = f"Device: {name}"
            self.source_map[label] = ("device", value)
            labels.append(label)

        for bundle_id, name in apps:
            if source_key("app", bundle_id) in self.hidden_sources:
                continue
            label = f"App: {name}"
            self.source_map[label] = ("app", bundle_id)
            labels.append(label)

        self._last_devices = devices
        self._last_apps = apps
        self.source_combo["values"] = labels

        saved_kind = self.config_data.get("source_kind")
        saved_value = self.config_data.get("source_value")
        restored = False
        for label, (kind, value) in self.source_map.items():
            if kind == saved_kind and value == saved_value:
                self.source_combo.set(label)
                restored = True
                break
        if not restored and labels:
            self.source_combo.current(0)

        self._append_log(f"Found {len(devices)} audio device(s), {len(apps)} running app(s).")

        if permission_denied:
            # Older development helpers may still ask for capture permission on
            # discovery. Never layer an Undertow dialog over macOS's consent UI.
            self._append_log("App discovery failed. Please install the latest Undertow build; audio permissions are available in Settings.")

    def _on_connect(self):
        token = self.token_var.get().strip()
        if not token:
            messagebox.showwarning("Missing token", "Paste your bot token first.")
            return
        self.connect_btn.config(state="disabled", text="Connecting…", bootstyle="secondary")
        self._save_current_config()
        self.controller.start(token)

    def _on_guild_selected(self, _event=None):
        guild = self.guild_map.get(self.guild_combo.get())
        if not guild:
            return
        self.channel_map = {c.name: c for c in guild.voice_channels}
        self.channel_combo["values"] = list(self.channel_map.keys())
        if self.channel_map:
            self.channel_combo.current(0)
        self.join_btn.config(state="normal")

    def _on_join(self):
        channel = self.channel_map.get(self.channel_combo.get())
        if channel:
            self.controller.join_channel(channel)

    def _on_stream(self):
        descriptor = self.source_map.get(self.source_combo.get())
        if not descriptor:
            messagebox.showwarning("No source", "Pick an audio source first.")
            return
        kind, value = descriptor
        try:
            bitrate = int(self.bitrate_var.get())
        except ValueError:
            bitrate = 128
        self._save_current_config()
        self.controller.start_stream(
            kind, value, bitrate, self.application_var.get(), self.ffmpeg_path,
            helper_path=self.audio_helper_path, win_helper=self.win_helper,
        )

    def _on_stop(self):
        self.controller.stop_stream()

    def _on_leave(self):
        self.controller.disconnect()

    def _save_current_config(self):
        kind, value = self.source_map.get(self.source_combo.get(), (None, None))
        self.config_data.update({
            "token": self.token_var.get().strip(),
            "bitrate": self.bitrate_var.get(),
            "application": self.application_var.get(),
            "source_kind": kind,
            "source_value": value,
        })
        save_config(self.config_data)

    # -- Background thread polling ----------------------------------------
    def _poll_queues(self):
        while not self.log_queue.empty():
            self._append_log(self.log_queue.get_nowait())

        while not self.state_queue.empty():
            state, payload = self.state_queue.get_nowait()
            if state == "ready":
                self.connect_btn.config(state="disabled", text="✓ Connected", bootstyle="success")
                guilds = self.controller.guilds()
                self.guild_map = {g.name: g for g in guilds}
                self.guild_combo["values"] = list(self.guild_map.keys())
                if self.guild_map:
                    self.guild_combo.current(0)
                    self._on_guild_selected()
                self.stream_btn.config(state="normal")
                self.stop_btn.config(state="normal")
                self.leave_btn.config(state="normal")
            elif state == "joined":
                pass
            elif state == "error":
                self.connect_btn.config(state="normal", text="Connect", bootstyle="primary")
                messagebox.showerror("Connection error", payload)

        self.after(150, self._poll_queues)

    def _on_close(self):
        if self._closing_ui:
            return
        self._closing_ui = True
        try:
            self._save_current_config()
        finally:
            # Configuration write failures must never skip bot cleanup.
            try:
                self.controller.shutdown()
            finally:
                self.destroy()


if __name__ == "__main__":
    app = App()
    try:
        app.mainloop()
    finally:
        app.controller.shutdown()
