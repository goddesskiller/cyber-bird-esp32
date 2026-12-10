#!/usr/bin/env python3
from pathlib import Path
import subprocess


def convert_click(source: Path, output: Path) -> None:
    source = Path(source)
    output = Path(output)
    if not source.is_file():
        raise ValueError("click source is missing")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        "-af", "aresample=22050,pan=stereo|c0=c0|c1=c0",
        "-ac", "2", "-ar", "22050", "-c:a", "pcm_s16le",
        str(output),
    ], check=True, capture_output=True, text=True)
