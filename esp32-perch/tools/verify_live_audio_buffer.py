#!/usr/bin/env python3
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as directory:
        executable = Path(directory) / "live_audio_test"
        result = subprocess.run([
            "g++", "-std=c++11", "-I", str(ROOT / "tools" / "host_include"),
            "-I", str(ROOT / "include"), str(ROOT / "src" / "live_audio_buffer.cpp"),
            str(ROOT / "src" / "crc32.cpp"), str(ROOT / "tools" / "host_live_audio_test.cpp"),
            "-o", str(executable),
        ], capture_output=True, text=True)
        if result.returncode:
            print(f"host live buffer failed to build:\n{result.stderr}")
            sys.exit(1)
        result = subprocess.run([str(executable)], capture_output=True, text=True)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        if result.returncode:
            sys.exit(1)
    source = (ROOT / "src" / "live_audio_buffer.cpp").read_text(encoding="utf-8")
    required = ("__sync_synchronize", "MALLOC_CAP_SPIRAM", "LIVE_AUDIO_PREBUFFER_BYTES",
                "LIVE_AUDIO_MAX_BYTES", "liveAudioRewind", "liveAudioUnderrun")
    for token in required:
        if token not in source:
            print(f"FAIL: live buffer lacks {token}")
            sys.exit(1)
    for forbidden in ("s_sdfat", "FsFile", "/birds/", "narration.wav"):
        if forbidden in source:
            print(f"FAIL: live audio must not depend on TF: {forbidden}")
            sys.exit(1)


if __name__ == "__main__":
    main()
