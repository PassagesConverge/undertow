"""
Lanesong - Desktop GUI

A point-and-click front end for streaming local system audio into a Discord
voice channel. No command line needed once packaged (see README.md).
"""

import asyncio
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

import discord

PLATFORM = "mac" if sys.platform == "darwin" else "windows"
CONFIG_DIR = Path.home() / ".lanesong"
CONFIG_FILE = CONFIG_DIR / "config.json"


INSTRUCTIONS_TEXT = """\
PART 1 — Create your Discord bot (one-time, ~2 minutes)

1. Go to discord.com/developers/applications in your browser and log in.
2. Click "New Application", give it any name (e.g. "My Audio Bot"), and create it.
3. In the left sidebar, click "Bot".
4. Click "Reset Token", then copy the token that appears.
   Keep this secret — anyone with it can control your bot. Paste it into the
   "Bot Token" field in Lanesong (Part 4 below).
5. No privileged intents need to be turned on for this app — you can leave
   the toggles on the Bot page as they are.
6. In the left sidebar, click "OAuth2", then "URL Generator".
7. Under "Scopes", check "bot".
8. Under "Bot Permissions", check: Connect, Speak, View Channels.
9. Copy the generated URL at the bottom, open it in your browser, choose the
   server you want the bot to join, and click "Authorize".


PART 2 — Install the virtual audio driver (one-time)

This lets your computer route a program's audio into this app instead of
your speakers.

macOS — BlackHole:
  1. Download BlackHole 2ch from: existential.audio/blackhole
  2. Run the installer package.
  3. Open "Audio MIDI Setup" (search for it with Spotlight).
  4. Click the "+" button (bottom left) -> "Create Multi-Output Device".
  5. Check both your normal speakers/headphones AND "BlackHole 2ch".
     This lets you keep hearing the audio yourself while it's also sent
     to the bot.

Windows — VB-Cable:
  1. Download VB-Cable from: vb-audio.com/Cable
  2. Run the installer.
  3. No further one-time setup needed — you'll pick it as an output in
     Part 3 below.


PART 3 — Route the audio you want to stream

1. Open Windows Sound settings or macOS Sound settings (or the app's own
   audio output setting, e.g. Spotify, a game, a media player).
2. Set that output to:
   - macOS: the "Multi-Output Device" you made in Part 2 (or "BlackHole 2ch"
     directly if you don't need to hear it yourself)
   - Windows: "CABLE Input (VB-Audio Virtual Cable)"


PART 4 — Use Lanesong

1. Paste your bot token into the "Bot Token" field and click "Connect".
2. Pick your Server and Channel from the dropdowns, then click "Join Channel".
3. Pick your audio device from the dropdown (click "Refresh" if you don't
   see it yet — it should show something like "BlackHole 2ch" or
   "CABLE Output").
4. Click "Start Streaming". Click "Stop" or "Leave Channel" when you're done.

Your bot token and settings are remembered automatically for next time.
"""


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


# --------------------------------------------------------------------------
# Config persistence (remembers token/settings between launches)
# --------------------------------------------------------------------------
def load_config() -> dict:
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
                capture_output=True, text=True, timeout=10,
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
                capture_output=True, text=True, timeout=10,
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

    def log(self, msg: str):
        self.log_queue.put(msg)

    def start(self, token: str):
        self.thread = threading.Thread(target=self._run, args=(token,), daemon=True)
        self.thread.start()

    def _run(self, token: str):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        self.client = discord.Client(intents=intents)

        @self.client.event
        async def on_ready():
            self.log(f"Logged in as {self.client.user}")
            self.state_queue.put(("ready", None))

        try:
            self.loop.run_until_complete(self.client.start(token))
        except discord.LoginFailure:
            self.log("Login failed: invalid bot token.")
            self.state_queue.put(("error", "Invalid bot token."))
        except Exception as e:
            self.log(f"Connection error: {e}")
            self.state_queue.put(("error", str(e)))

    def _run_coro(self, coro):
        if not self.loop:
            return
        asyncio.run_coroutine_threadsafe(coro, self.loop)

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

    def start_stream(self, device: str, bitrate: int, application: str, ffmpeg_path: str):
        async def _stream():
            if not self.voice_client or not self.voice_client.is_connected():
                self.log("Not connected to a voice channel yet.")
                return
            if self.voice_client.is_playing():
                self.log("Already streaming.")
                return

            opus_flags = f"-vn -application {application} -vbr on -compression_level 10"
            try:
                if PLATFORM == "mac":
                    source = discord.FFmpegOpusAudio(
                        source=device,
                        bitrate=bitrate,
                        codec="libopus",
                        executable=ffmpeg_path,
                        before_options="-f avfoundation",
                        options=opus_flags,
                    )
                else:
                    source = discord.FFmpegOpusAudio(
                        source=f"audio={device}",
                        bitrate=bitrate,
                        codec="libopus",
                        executable=ffmpeg_path,
                        before_options="-f dshow",
                        options=opus_flags,
                    )
            except Exception as e:
                self.log(f"Failed to start FFmpeg source: {e}")
                return

            def after_playing(error):
                if error:
                    self.log(f"Stream stopped with error: {error}")
                else:
                    self.log("Stream ended.")

            self.voice_client.play(source, after=after_playing)
            self.log("Streaming started.")

        self._run_coro(_stream())

    def stop_stream(self):
        async def _stop():
            if self.voice_client and self.voice_client.is_playing():
                self.voice_client.stop()
                self.log("Stopped streaming.")

        self._run_coro(_stop())

    def disconnect(self):
        async def _dc():
            if self.voice_client:
                await self.voice_client.disconnect()
                self.voice_client = None
                self.log("Left the voice channel.")

        self._run_coro(_dc())

    def shutdown(self):
        if self.client and self.loop:
            asyncio.run_coroutine_threadsafe(self.client.close(), self.loop)


# --------------------------------------------------------------------------
# Instructions window
# --------------------------------------------------------------------------
class InstructionsWindow(tk.Toplevel):
    def __init__(self, parent, show_on_startup: bool, on_close_callback):
        super().__init__(parent)
        self.title("How to set up Lanesong")
        self.geometry("620x600")
        self.on_close_callback = on_close_callback

        text_frame = ttk.Frame(self)
        text_frame.pack(fill="both", expand=True, padx=10, pady=10)

        scrollbar = ttk.Scrollbar(text_frame)
        scrollbar.pack(side="right", fill="y")

        text = tk.Text(
            text_frame, wrap="word", yscrollcommand=scrollbar.set,
            font=("Helvetica", 12), padx=8, pady=8,
        )
        text.insert("1.0", INSTRUCTIONS_TEXT)
        text.config(state="disabled")
        text.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=text.yview)

        # Bold the section headers (lines starting with "PART")
        text.tag_configure("heading", font=("Helvetica", 13, "bold"))
        for i, line in enumerate(INSTRUCTIONS_TEXT.splitlines(), start=1):
            if line.startswith("PART"):
                text.tag_add("heading", f"{i}.0", f"{i}.end")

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


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Lanesong")
        self._set_window_icon()
        self.geometry("700x560")
        self.minsize(620, 560)
        self.resizable(True, False)

        self.log_queue = queue.Queue()
        self.state_queue = queue.Queue()
        self.controller = BotController(self.log_queue, self.state_queue)
        self.ffmpeg_path = get_ffmpeg_path()
        self.config_data = load_config()

        self.guild_map = {}   # name -> guild object
        self.channel_map = {}  # name -> channel object
        self._button_layout_mode = None

        self._build_ui()
        self.bind("<Configure>", self._on_window_resize)
        self.after(150, self._poll_queues)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.config_data.get("show_instructions_on_startup", True):
            self.after(300, self._show_instructions)

    def _set_window_icon(self):
        icon_path = resource_path(os.path.join("resources", "icon.png"))
        if os.path.exists(icon_path):
            self._icon_image = tk.PhotoImage(file=icon_path)
            self.iconphoto(True, self._icon_image)

    # -- UI construction -----------------------------------------------
    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        top_bar = ttk.Frame(self)
        top_bar.pack(fill="x", padx=10, pady=(10, 0))
        ttk.Button(top_bar, text="📖 Instructions", command=self._show_instructions).pack(side="right")

        token_frame = ttk.LabelFrame(self, text="1. Bot Token")
        token_frame.pack(fill="x", **pad)
        self.token_var = tk.StringVar(value=self.config_data.get("token", ""))
        self.token_entry = ttk.Entry(token_frame, textvariable=self.token_var, show="*", width=50)
        self.token_entry.pack(side="left", padx=8, pady=8)
        self.show_token_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            token_frame, text="Show", variable=self.show_token_var,
            command=self._toggle_token_visibility,
        ).pack(side="left", padx=4)
        self.connect_btn = ttk.Button(token_frame, text="Connect", command=self._on_connect)
        self.connect_btn.pack(side="left", padx=8)

        channel_frame = ttk.LabelFrame(self, text="2. Server & Voice Channel")
        channel_frame.pack(fill="x", **pad)
        ttk.Label(channel_frame, text="Server:").grid(row=0, column=0, sticky="w", padx=8, pady=4)
        self.guild_combo = ttk.Combobox(channel_frame, state="readonly", width=40)
        self.guild_combo.grid(row=0, column=1, padx=8, pady=4)
        self.guild_combo.bind("<<ComboboxSelected>>", self._on_guild_selected)

        ttk.Label(channel_frame, text="Channel:").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        self.channel_combo = ttk.Combobox(channel_frame, state="readonly", width=40)
        self.channel_combo.grid(row=1, column=1, padx=8, pady=4)

        self.join_btn = ttk.Button(channel_frame, text="Join Channel", command=self._on_join, state="disabled")
        self.join_btn.grid(row=2, column=0, columnspan=2, pady=6)

        audio_frame = ttk.LabelFrame(self, text="3. Audio Source")
        audio_frame.pack(fill="x", **pad)
        ttk.Label(audio_frame, text="Device:").grid(row=0, column=0, sticky="w", padx=8, pady=4)
        self.device_combo = ttk.Combobox(audio_frame, width=38)
        self.device_combo.grid(row=0, column=1, padx=8, pady=4)
        ttk.Button(audio_frame, text="Refresh", command=self._refresh_devices).grid(row=0, column=2, padx=6)

        ttk.Label(audio_frame, text="Bitrate (kbps):").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        self.bitrate_var = tk.StringVar(value=str(self.config_data.get("bitrate", 128)))
        ttk.Spinbox(audio_frame, from_=16, to=510, textvariable=self.bitrate_var, width=8).grid(
            row=1, column=1, sticky="w", padx=8, pady=4
        )

        ttk.Label(audio_frame, text="Mode:").grid(row=2, column=0, sticky="w", padx=8, pady=4)
        self.application_var = tk.StringVar(value=self.config_data.get("application", "audio"))
        ttk.Combobox(
            audio_frame, textvariable=self.application_var,
            values=["audio", "voip", "lowdelay"], state="readonly", width=15,
        ).grid(row=2, column=1, sticky="w", padx=8, pady=4)

        self.btn_frame = ttk.Frame(self)
        self.btn_frame.pack(fill="x", **pad)
        self.stream_btn = ttk.Button(self.btn_frame, text="▶ Start Streaming", command=self._on_stream, state="disabled")
        self.stop_btn = ttk.Button(self.btn_frame, text="■ Stop", command=self._on_stop, state="disabled")
        self.leave_btn = ttk.Button(self.btn_frame, text="Leave Channel", command=self._on_leave, state="disabled")
        self._layout_action_buttons(self.winfo_width())

        log_frame = ttk.LabelFrame(self, text="Status")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(log_frame, height=12, state="disabled", wrap="word")
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)

        self._refresh_devices()

    def _layout_action_buttons(self, width: int):
        mode = "stacked" if width < 680 else "row"
        if mode == self._button_layout_mode:
            return

        for btn in (self.stream_btn, self.stop_btn, self.leave_btn):
            btn.pack_forget()

        if mode == "row":
            self.stream_btn.pack(side="left", padx=6)
            self.stop_btn.pack(side="left", padx=6)
            self.leave_btn.pack(side="left", padx=6)
        else:
            self.stream_btn.pack(fill="x", padx=6, pady=(0, 4))
            self.stop_btn.pack(fill="x", padx=6, pady=(0, 4))
            self.leave_btn.pack(fill="x", padx=6)

        self._button_layout_mode = mode

    def _on_window_resize(self, event):
        if event.widget is self:
            self._layout_action_buttons(event.width)

    def _toggle_token_visibility(self):
        self.token_entry.config(show="" if self.show_token_var.get() else "*")

    def _show_instructions(self):
        show_on_startup = self.config_data.get("show_instructions_on_startup", True)

        def on_toggle(value: bool):
            self.config_data["show_instructions_on_startup"] = value
            save_config(self.config_data)

        InstructionsWindow(self, show_on_startup, on_toggle)

    # -- Actions ----------------------------------------------------------
    def _append_log(self, msg: str):
        self.log_text.config(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _refresh_devices(self):
        devices = list_audio_devices(self.ffmpeg_path)
        labels = [f"{val}  —  {name}" for val, name in devices]
        self.device_combo["values"] = labels
        saved = self.config_data.get("device_label")
        if saved and saved in labels:
            self.device_combo.set(saved)
        elif labels:
            self.device_combo.current(0)
        self._append_log(f"Found {len(devices)} audio device(s).")

    def _on_connect(self):
        token = self.token_var.get().strip()
        if not token:
            messagebox.showwarning("Missing token", "Paste your bot token first.")
            return
        self.connect_btn.config(state="disabled", text="Connecting…")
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
        raw = self.device_combo.get()
        device = raw.split("  —  ")[0].strip() if "—" in raw else raw.strip()
        if not device:
            messagebox.showwarning("No device", "Pick an audio device first.")
            return
        try:
            bitrate = int(self.bitrate_var.get())
        except ValueError:
            bitrate = 128
        self._save_current_config()
        self.controller.start_stream(device, bitrate, self.application_var.get(), self.ffmpeg_path)

    def _on_stop(self):
        self.controller.stop_stream()

    def _on_leave(self):
        self.controller.disconnect()

    def _save_current_config(self):
        self.config_data.update({
            "token": self.token_var.get().strip(),
            "bitrate": self.bitrate_var.get(),
            "application": self.application_var.get(),
            "device_label": self.device_combo.get(),
        })
        save_config(self.config_data)

    # -- Background thread polling ----------------------------------------
    def _poll_queues(self):
        while not self.log_queue.empty():
            self._append_log(self.log_queue.get_nowait())

        while not self.state_queue.empty():
            state, payload = self.state_queue.get_nowait()
            if state == "ready":
                self.connect_btn.config(state="disabled", text="Connected")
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
                self.connect_btn.config(state="normal", text="Connect")
                messagebox.showerror("Connection error", payload)

        self.after(150, self._poll_queues)

    def _on_close(self):
        self._save_current_config()
        self.controller.shutdown()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
