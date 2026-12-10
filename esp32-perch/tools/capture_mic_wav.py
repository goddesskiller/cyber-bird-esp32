#!/usr/bin/env python3
import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path
import serial
import sys
import time
import wave

PCM_BYTES = 288000


def main():
    parser = argparse.ArgumentParser(description="Capture the opt-in ES7210 test stream as a WAV")
    parser.add_argument("--port", default="/dev/cu.usbmodem3101")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()

    with serial.Serial(args.port, 115200, timeout=0.2, exclusive=True) as port:
        port.dtr = False
        port.rts = True
        time.sleep(0.15)
        port.rts = False
        port.reset_input_buffer()
        port.dtr = True
        deadline = time.monotonic() + args.timeout
        expected = None
        while expected is None and time.monotonic() < deadline:
            line = port.readline()
            if not line:
                continue
            print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
            if line.startswith(b"MICPCM ") and not line.startswith(b"MICPCM END"):
                expected = int(line.split()[1])
                if expected != PCM_BYTES:
                    raise RuntimeError(f"unexpected PCM length: {expected}")
        if expected is None:
            raise TimeoutError("no MICPCM header received")

        pcm = bytearray()
        while len(pcm) < expected and time.monotonic() < deadline:
            chunk = port.read(expected - len(pcm))
            if chunk:
                pcm.extend(chunk)
        if len(pcm) != expected:
            raise TimeoutError(f"short PCM capture: {len(pcm)}/{expected}")
        print(port.readline().decode("utf-8", errors="replace").rstrip(), flush=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.out), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(pcm)

    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(abs(sample) for sample in samples)
    mean = sum(samples) / len(samples)
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    stats = {
        "path": str(args.out),
        "bytes": len(pcm),
        "seconds": len(samples) / 48000,
        "mean": round(mean, 3),
        "rms": round(rms, 3),
        "peak": peak,
        "nonzeroFraction": round(sum(sample != 0 for sample in samples) / len(samples), 6),
        "sha256": hashlib.sha256(pcm).hexdigest(),
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    if peak == 0:
        raise RuntimeError("capture is digital silence")
    if peak >= 32767:
        print("WARNING: capture reaches full scale and may be clipped", file=sys.stderr)


if __name__ == "__main__":
    main()
