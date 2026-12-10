#!/usr/bin/env python3
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="radio-effect-test-") as temporary:
        executable = Path(temporary) / "radio-effect-test"
        result = subprocess.run([
            "g++", "-std=c++11", "-I", str(ROOT / "include"),
            str(ROOT / "src" / "radio_effect.cpp"),
            str(ROOT / "tools" / "host_radio_effect_test.cpp"),
            "-o", str(executable),
        ], capture_output=True, text=True)
        if result.returncode != 0:
            print(f"FAIL: radio effect host build failed: {result.stderr[-2000:]}")
            return 1
        result = subprocess.run([str(executable)], capture_output=True, text=True)
        if result.stdout:
            print(result.stdout, end="")
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
