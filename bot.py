import os
import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
AUDIO_DEVICE = os.getenv("AUDIO_DEVICE", ":0")  # macOS avfoundation index, e.g. ":0"
PLATFORM = os.getenv("PLATFORM", "mac").lower()  # "mac" or "windows"

# --- Opus quality settings ---
# OPUS_BITRATE should match (or sit at/under) your voice channel's configured bitrate.
# Non-boosted servers cap at 96 kbps; boost levels 1/2/3 allow 128/256/384 kbps.
# Check/set the channel's bitrate in Discord: Channel Settings -> Overview -> Bitrate.
OPUS_BITRATE = int(os.getenv("OPUS_BITRATE", "128"))  # in kbps

# "audio" is the right mode for music/mixed content. "voip" is speech-optimized and
# will sound noticeably worse for music at the same bitrate. "lowdelay" trades quality
# for latency (not recommended here).
OPUS_APPLICATION = os.getenv("OPUS_APPLICATION", "audio")

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (platform mode: {PLATFORM})")


@bot.command()
async def join(ctx):
    """Joins the voice channel the command author is currently in."""
    if ctx.author.voice is None:
        await ctx.send("You need to be in a voice channel first.")
        return
    channel = ctx.author.voice.channel
    if ctx.voice_client is None:
        await channel.connect()
    else:
        await ctx.voice_client.move_to(channel)
    await ctx.send(f"Joined **{channel.name}**")


@bot.command()
async def stream(ctx):
    """Starts streaming the configured virtual audio device into the voice channel."""
    vc = ctx.voice_client
    if vc is None:
        await ctx.send("I'm not in a voice channel yet. Use `!join` first.")
        return
    if vc.is_playing():
        await ctx.send("Already streaming. Use `!stop` first if you want to restart.")
        return

    # Extra libopus-specific flags appended after "-vn":
    #   -application audio   -> music/general-audio optimized coding (vs. speech-tuned "voip")
    #   -vbr on               -> variable bitrate, better perceptual quality than CBR at the same average rate
    #   -compression_level 10 -> highest-effort encoding (slower, but best quality per bit; decode cost is unaffected)
    opus_flags = f"-vn -application {OPUS_APPLICATION} -vbr on -compression_level 10"

    try:
        if PLATFORM == "mac":
            # avfoundation: no video (skip), audio device index/name after the colon.
            # No codec= here: that param tells discord.py the *input* is already
            # Opus-encoded and to stream-copy it, which our raw device capture isn't.
            # Omitting it lets discord.py encode via libopus itself, controlled by
            # bitrate/application/VBR below.
            source = discord.FFmpegOpusAudio(
                source=AUDIO_DEVICE,
                bitrate=OPUS_BITRATE,
                before_options="-f avfoundation",
                options=opus_flags,
            )
        else:  # windows
            source = discord.FFmpegOpusAudio(
                source=f"audio={AUDIO_DEVICE}",
                bitrate=OPUS_BITRATE,
                before_options="-f dshow",
                options=opus_flags,
            )
    except Exception as e:
        await ctx.send(f"Failed to start FFmpeg source: {e}")
        return

    def after_playing(error):
        if error:
            print(f"Stream stopped with error: {error}")
        else:
            print("Stream ended.")

    vc.play(source, after=after_playing)
    await ctx.send("🔊 Streaming started.")


@bot.command()
async def stop(ctx):
    """Stops the current audio stream without leaving the channel."""
    vc = ctx.voice_client
    if vc and vc.is_playing():
        vc.stop()
        await ctx.send("Stopped streaming.")
    else:
        await ctx.send("Nothing is currently streaming.")


@bot.command()
async def leave(ctx):
    """Disconnects the bot from voice entirely."""
    if ctx.voice_client:
        await ctx.voice_client.disconnect()
        await ctx.send("Left the voice channel.")
    else:
        await ctx.send("I'm not in a voice channel.")


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit(
            "DISCORD_BOT_TOKEN is not set. Copy .env.example to .env and fill it in."
        )
    bot.run(TOKEN)
