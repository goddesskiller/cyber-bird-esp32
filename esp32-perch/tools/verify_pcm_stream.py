#!/usr/bin/env python3
import base64
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import wave

import numpy as np
from scipy.signal import resample_poly

from modelbest_clients import stream_voxcpm2
from pcm_stream import StreamingResampler, WavPcmDecoder

failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def wav_bytes(pcm, *, rate=48000, channels=1):
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    data = bytearray(output.getvalue())
    if channels == 1 and rate == 48000:
        extra = b"LIST" + struct.pack("<I", 4) + b"INFO"
        data = data[:36] + extra + data[36:]
        data[4:8] = struct.pack("<I", len(data) - 8)
    return bytes(data)


def test_decoder_arbitrary_fragmentation():
    pcm = (np.arange(4800, dtype="<i2") * 13).tobytes()
    source = wav_bytes(pcm)
    for pattern in ([1] * len(source), [3, 1, 2, 7, 31, 64, 5, 1024, 11, 9999]):
        decoder = WavPcmDecoder()
        output = []
        offset = 0
        for size in pattern:
            if offset >= len(source):
                break
            output.append(decoder.feed(source[offset:offset + size]))
            offset += size
        output.append(decoder.feed(source[offset:]))
        output.append(decoder.finish())
        require(b"".join(output) == pcm, f"fragmented WAV changed PCM: {pattern[:8]}")
    bare = WavPcmDecoder()
    require(bare.feed(pcm[:1]) == b"", "odd bare PCM byte must be held")
    require(bare.feed(pcm[1:]) == pcm, "bare PCM must pass through")
    expect = False
    try:
        WavPcmDecoder().feed(wav_bytes(pcm, rate=8000))
    except ValueError:
        expect = True
    require(expect, "wrong sample rate must be rejected")
    expect = False
    try:
        WavPcmDecoder().feed(wav_bytes(pcm, channels=2))
    except ValueError:
        expect = True
    require(expect, "stereo stream must be rejected")


def test_streaming_resampler_matches_full():
    time = np.arange(24000, dtype=np.float32) / 48000
    samples = (np.sin(2 * np.pi * 733 * time) * 0.35 +
               np.sin(2 * np.pi * 1733 * time) * 0.1).astype(np.float32)
    source = (samples * 32767).astype("<i2").tobytes()
    resampler = StreamingResampler()
    output = []
    early_bytes = 0
    for size in (2, 6, 34, 1024, 4096, 4, 8000, 118, 9000):
        if not source:
            break
        take = min(size, len(source))
        chunk, source = source[:take], source[take:]
        rendered = resampler.process(chunk)
        output.append(rendered)
        early_bytes += len(rendered)
    if source:
        rendered = resampler.process(source)
        output.append(rendered)
        early_bytes += len(rendered)
    output.append(resampler.finish())
    actual = b"".join(output)
    quantized = np.frombuffer((samples * 32767).astype("<i2").tobytes(), dtype="<i2").astype(np.float32) / 32768.0
    expected = (np.clip(resample_poly(quantized, 147, 320) * 0.85 * 32767,
                        -32768, 32767).astype("<i2")).tobytes()
    require(early_bytes > 0, "no PCM was emitted before finish")
    require(len(actual) == len(expected), f"stream/full lengths differ: {len(actual)} vs {len(expected)}")
    if len(actual) == len(expected):
        left = np.frombuffer(actual, dtype="<i2").astype(np.int32)
        right = np.frombuffer(expected, dtype="<i2").astype(np.int32)
        worst = int(np.max(np.abs(left - right))) if left.size else 0
        require(worst <= 1, f"stream resampling differs by {worst} LSB")
    try:
        resampler.process(b"\x00")
    except ValueError:
        return
    failures.append("odd resampler input must be rejected")


class FakeSSEResponse:
    def __init__(self, events):
        self.events = events

    def __enter__(self):
        return iter(self.events)

    def __exit__(self, *args):
        return False


def test_vox_callback_streams_before_done():
    pcm = (np.arange(4800, dtype="<i2") * 7).tobytes()
    encoded = base64.b64encode(wav_bytes(pcm)).decode()
    events = [
        f'data: {{"type":"speech.audio.delta","audio":"{encoded[:17]}'.encode(),
        f'data: {encoded[17:37]}'.encode(),
        f'data: {encoded[37:]}"}}'.encode(),
        b"",
        b"data: [DONE]", b"",
    ]
    chunks = []
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))
        result = stream_voxcpm2("塔台", reference, on_pcm=chunks.append, api_key="unit-test-secret",
                                open_fn=lambda request, timeout: FakeSSEResponse(events))
    require(len(chunks) >= 1, "Vox callback was not invoked")
    require(result["frames"] == sum(len(chunk) for chunk in chunks) // 2,
            "returned frame count does not match streamed PCM")
    require(result["bytes"] == sum(len(chunk) for chunk in chunks),
            "returned byte count does not match streamed PCM")
    require(result["crc"] is not None, "stream CRC is missing")


def main():
    test_decoder_arbitrary_fragmentation()
    test_streaming_resampler_matches_full()
    test_vox_callback_streams_before_done()
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("PCM stream checks passed: arbitrary WAV/SSE splits, continuous resampling and early callbacks")


if __name__ == "__main__":
    main()
