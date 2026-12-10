#!/usr/bin/env python3
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave

from click_sound import convert_click

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def data_offset(data):
    offset = 12
    while offset + 8 <= len(data):
        kind = data[offset:offset + 4]
        size = struct.unpack_from("<I", data, offset + 4)[0]
        if kind == b"data":
            return offset + 8
        offset += 8 + size + (size & 1)
    raise ValueError("no data chunk")


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "source.wav"
        with wave.open(str(source), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x01\x00" * 800)
        converted = root / "click.wav"
        convert_click(source, converted)
        raw = converted.read_bytes()
        actual_offset = data_offset(raw)
        require(actual_offset > 44, f"fixture must exercise a non-44-byte WAV, got {actual_offset}")
        executable = root / "wav_pcm_test"
        compile_result = subprocess.run([
            "g++", "-std=c++11", "-I", str(ROOT / "tools" / "host_include"),
            "-I", str(ROOT / "include"), str(ROOT / "src" / "wav_pcm.cpp"),
            str(ROOT / "tools" / "host_wav_pcm_test.cpp"), "-o", str(executable),
        ], capture_output=True, text=True)
        require(compile_result.returncode == 0,
                f"host parser failed to build: {compile_result.stderr[-1000:]}")
        if compile_result.returncode == 0:
            result = subprocess.run([str(executable), str(converted), "2205"],
                                    capture_output=True, text=True)
            require(result.returncode == 0, f"valid ffmpeg WAV rejected: {result.stderr}{result.stdout}")
            require(f"offset={actual_offset}" in result.stdout, f"wrong data offset: {result.stdout}")
            require("frames=2205" in result.stdout, f"wrong frame count: {result.stdout}")
            require("channels=2" in result.stdout, f"stereo metadata missing: {result.stdout}")
            mono = root / "mono.wav"
            with wave.open(str(mono), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(22050)
                handle.writeframes(b"\x01\x00" * 2205)
            mono_result = subprocess.run([str(executable), str(mono), "2205"],
                                         capture_output=True, text=True)
            require(mono_result.returncode == 0, f"valid mono WAV rejected: {mono_result.stderr}{mono_result.stdout}")
            require("channels=1" in mono_result.stdout and "frames=2205" in mono_result.stdout,
                    f"wrong mono metadata: {mono_result.stdout}")
            require(subprocess.run([str(executable), str(converted), "1"], capture_output=True).returncode != 0,
                    "wrong expected frame count must be rejected")
            truncated = root / "truncated.wav"
            truncated.write_bytes(raw[:actual_offset + 8])
            require(subprocess.run([str(executable), str(truncated), "0"], capture_output=True).returncode != 0,
                    "truncated data chunk must be rejected")
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("WAV PCM checks passed: RIFF chunks, LIST/INFO, frame counts and truncation")


if __name__ == "__main__":
    main()
