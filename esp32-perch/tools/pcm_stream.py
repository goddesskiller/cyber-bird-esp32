import struct

import numpy as np
from scipy.signal import firwin


class WavPcmDecoder:
    def __init__(self):
        self._buffer = bytearray()
        self._data_started = False
        self._raw = False

    def _drain(self):
        complete = len(self._buffer) - (len(self._buffer) & 1)
        if not complete:
            return b""
        output = bytes(self._buffer[:complete])
        del self._buffer[:complete]
        return output

    def feed(self, data):
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("audio chunks must be bytes")
        self._buffer.extend(data)
        if not self._data_started:
            if len(self._buffer) < 4:
                return b""
            if bytes(self._buffer[:4]) != b"RIFF":
                self._data_started = True
                self._raw = True
                return self._drain()
            if len(self._buffer) < 12:
                return b""
            if bytes(self._buffer[8:12]) != b"WAVE":
                raise ValueError("invalid RIFF/WAVE header")
            offset = 12
            format_valid = False
            while offset + 8 <= len(self._buffer):
                kind = bytes(self._buffer[offset:offset + 4])
                size = struct.unpack_from("<I", self._buffer, offset + 4)[0]
                if kind == b"fmt ":
                    if size < 16 or offset + 8 + 16 > len(self._buffer):
                        return b""
                    audio_format, channels, rate = struct.unpack_from("<HHI", self._buffer, offset + 8)
                    bits = struct.unpack_from("<H", self._buffer, offset + 8 + 14)[0]
                    if (audio_format, channels, rate, bits) != (1, 1, 48000, 16):
                        raise ValueError("WAV must be 48 kHz, 16-bit, mono PCM")
                    format_valid = True
                elif kind == b"data":
                    if not format_valid:
                        raise ValueError("WAV fmt chunk is missing")
                    self._data_started = True
                    del self._buffer[:offset + 8]
                    return self._drain()
                if size == 0xFFFFFFFF:
                    break
                next_offset = offset + 8 + size + (size & 1)
                if next_offset > len(self._buffer):
                    return b""
                offset = next_offset
            if offset + 8 > len(self._buffer):
                return b""
            raise ValueError("WAV has no data chunk")
        return self._drain()

    def finish(self):
        if not self._data_started:
            if self._buffer[:4] == b"RIFF":
                raise ValueError("WAV ended before its data chunk")
            self._data_started = True
            self._raw = True
        if len(self._buffer) & 1:
            raise ValueError("16-bit PCM has an odd trailing byte")
        return self._drain()


class StreamingResampler:
    UP = 147
    DOWN = 320
    MAX_FRAMES = 45 * 22050

    def __init__(self):
        coefficients = firwin(6401, 1 / self.DOWN, window=("kaiser", 5.0)).astype(np.float32)
        self._filter = np.concatenate((np.zeros(self.DOWN, dtype=np.float32), coefficients * self.UP))
        self._source = np.empty(0, dtype=np.float32)
        self._next_output = 0
        self._finished = False

    def _render(self, final):
        output = []
        total = (len(self._source) * self.UP + self.DOWN - 1) // self.DOWN
        while self._next_output < total:
            if self._next_output >= self.MAX_FRAMES:
                raise ValueError("narration exceeds 45 seconds")
            raw = self._next_output + 11
            source_max = raw * self.DOWN // self.UP
            if not final and source_max >= len(self._source):
                break
            source_max = min(source_max, len(self._source) - 1)
            source_min = max(0, (raw * self.DOWN - len(self._filter) + 1 + self.UP - 1) // self.UP)
            if source_min > source_max:
                break
            indices = np.arange(source_min, source_max + 1)
            output.append(np.dot(self._filter[raw * self.DOWN - indices * self.UP],
                                 self._source[indices]))
            self._next_output += 1
        if not output:
            return b""
        samples = np.asarray(output, dtype=np.float32)
        return (np.clip(samples * 0.85 * 32767, -32768, 32767).astype("<i2")).tobytes()

    def process(self, pcm):
        if self._finished:
            raise ValueError("cannot append after resampler finish")
        if not isinstance(pcm, (bytes, bytearray, memoryview)):
            raise TypeError("PCM chunks must be bytes")
        if len(pcm) & 1:
            raise ValueError("16-bit PCM has an odd byte count")
        if not pcm:
            return b""
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        self._source = np.concatenate((self._source, samples))
        return self._render(False)

    def finish(self):
        if self._finished:
            raise ValueError("resampler finished twice")
        self._finished = True
        return self._render(True)
