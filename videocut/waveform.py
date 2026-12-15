"""Small, cached timeline envelope from a completed local export."""

from functools import lru_cache
import os
from pathlib import Path
import subprocess
import tempfile

from .media import tool


@lru_cache(maxsize=24)
def peaks(video: Path, root: Path):
    if not video.is_file() or not video.resolve().is_relative_to(root):
        raise KeyError("成片不可用。")
    # Downmix to unsigned mono PCM. Read in blocks so RAM is bounded on long clips.
    with tempfile.TemporaryFile() as pcm:
        subprocess.run([tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(video),
                        "-vn", "-ac", "1", "-ar", "4000", "-f", "u8", "-"],
                       stdout=pcm, stderr=subprocess.DEVNULL, timeout=180, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        size = pcm.tell()
        pcm.seek(0)
        step = max(1, (size + 479) // 480)
        samples = [max(max(block) - 128, 128 - min(block))
                   for block in iter(lambda: pcm.read(step), b"")]
        top = max(max(samples, default=0), 1)
        return [round(100 * (value / top) ** 0.65) for value in samples]
