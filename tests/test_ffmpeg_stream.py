"""Exercise the bundled encoder through discord.py, without a Discord connection."""
import io
import math
import os
import struct
import tempfile
import threading
import unittest

import discord


@unittest.skipUnless(os.environ.get("UNDERTOW_TEST_FFMPEG"), "requires a freshly built FFmpeg")
class FFmpegStreamTests(unittest.TestCase):
    def test_piped_audio_produces_discord_opus_packets(self):
        pcm = b"".join(
            struct.pack("<ff", sample, sample)
            for sample in (0.25 * math.sin(2 * math.pi * 440 * n / 48000) for n in range(48000))
        )
        for mode in ("audio", "voip", "lowdelay"):
            with self.subTest(mode=mode), tempfile.TemporaryFile() as stderr:
                source = discord.FFmpegOpusAudio(
                    io.BytesIO(pcm), pipe=True, bitrate=128,
                    executable=os.environ["UNDERTOW_TEST_FFMPEG"], stderr=stderr,
                    before_options="-f f32le -ar 48000 -ac 2",
                    options=("-vn -af alimiter=limit=0.9:attack=5:release=200:asc=true:level=false "
                             f"-application {mode} -vbr on -compression_level 10"),
                )
                process = source._process
                watchdog = threading.Timer(15, process.kill)
                watchdog.daemon = True
                watchdog.start()
                packets = []
                try:
                    while packet := source.read():
                        packets.append(packet)
                    returncode = process.wait(timeout=5)
                finally:
                    watchdog.cancel()
                    source.cleanup()
                    for stream in (process.stdin, process.stdout):
                        if stream is not None:
                            stream.close()
                stderr.seek(0)
                diagnostic = stderr.read().decode("utf-8", errors="replace")
                self.assertTrue(source.is_opus())
                self.assertEqual(returncode, 0, diagnostic)
                self.assertGreaterEqual(len(packets), 45, diagnostic)
                self.assertLessEqual(len(packets), 55, diagnostic)


if __name__ == "__main__":
    unittest.main()
