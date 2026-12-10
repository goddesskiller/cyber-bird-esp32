"""PBRD/1 bounded USB framing and stop-and-wait chunk tracking."""
from dataclasses import dataclass
import struct
import zlib

VERSION = 1
MAGIC = b"PBRD"
MAX_PAYLOAD = 65536
MAX_PATH = 128
MAX_TEXT = 2048
DEFAULT_CHUNK = 2048
HEADER = struct.Struct("<4sBBHIHHI")
ACK_PAYLOAD = struct.Struct("<BHIB")

REC_START = 1
REC_DATA = 2
REC_END = 3
FILE_BEGIN = 4
FILE_DATA = 5
FILE_END = 6
CACHE_QUERY = 7
RESULT = 8
ACK = 9
NACK = 10
ABORT = 11
LOG = 12
DETAIL_QUERY = 13
DETAIL_PROGRESS = 14
CALL_QUERY = 15
WORLD_QUERY = 16
MEDIA_QUERY = 17
LIVE_DETAIL = 18
LIVE_AUDIO_BEGIN = 19
LIVE_AUDIO_DATA = 20
LIVE_AUDIO_END = 21

DEVICE_TO_HOST = {REC_START, REC_DATA, REC_END, ACK, NACK, LOG}
HOST_TO_DEVICE = {FILE_BEGIN, FILE_DATA, FILE_END, CACHE_QUERY, RESULT,
                  DETAIL_QUERY, DETAIL_PROGRESS, CALL_QUERY, WORLD_QUERY, MEDIA_QUERY,
                  LIVE_DETAIL, LIVE_AUDIO_BEGIN, LIVE_AUDIO_DATA, LIVE_AUDIO_END,
                  ACK, NACK, ABORT, LOG}


@dataclass(frozen=True)
class Frame:
    type: int
    transaction: int
    sequence: int
    flags: int
    payload: bytes


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def pack_frame(frame_type: int, transaction: int, sequence: int,
               payload: bytes, flags: int = 0) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload exceeds PBRD/1 limit")
    if not 0 <= transaction <= 0xFFFFFFFF:
        raise ValueError("transaction out of range")
    if not 0 <= sequence <= 0xFFFF:
        raise ValueError("sequence out of range")
    if not 0 <= flags <= 0xFFFF:
        raise ValueError("flags out of range")
    header = HEADER.pack(MAGIC, VERSION, frame_type, flags,
                         transaction, sequence, 0, len(payload))
    return header + payload + struct.pack("<I", crc32(header + payload))


def pack_ack(frame_type: int, transaction: int, original_type: int,
             sequence: int, offset: int, error: int) -> bytes:
    if frame_type not in (ACK, NACK):
        raise ValueError("frame_type must be ACK or NACK")
    payload = ACK_PAYLOAD.pack(original_type, sequence, offset, error)
    return pack_frame(frame_type, transaction, 0, payload)


def validate_direction(frame: Frame, from_host: bool) -> None:
    allowed = HOST_TO_DEVICE if from_host else DEVICE_TO_HOST
    if frame.type not in allowed:
        raise ValueError(f"message type {frame.type} is invalid for this direction")


class FrameReader:
    def __init__(self):
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buffer.extend(data)
        frames = []
        while True:
            magic_index = self._buffer.find(MAGIC)
            if magic_index < 0:
                del self._buffer[:-3]
                break
            if magic_index > 0:
                del self._buffer[:magic_index]
            if len(self._buffer) < HEADER.size:
                break
            (magic, version, frame_type, flags, transaction, sequence,
             _reserved, payload_length) = HEADER.unpack_from(self._buffer)
            if version != VERSION or payload_length > MAX_PAYLOAD:
                del self._buffer[0]
                continue
            frame_size = HEADER.size + payload_length + 4
            if len(self._buffer) < frame_size:
                break
            body = bytes(self._buffer[:frame_size - 4])
            expected_crc = struct.unpack_from("<I", self._buffer, frame_size - 4)[0]
            if crc32(body) != expected_crc:
                del self._buffer[0]
                continue
            payload = bytes(self._buffer[HEADER.size:frame_size - 4])
            frames.append(Frame(frame_type, transaction, sequence, flags, payload))
            del self._buffer[:frame_size]
        return frames


class ChunkTracker:
    def __init__(self, transaction: int):
        self.transaction = transaction
        self.expected_sequence = 0
        self.offset = 0

    def accept(self, frame: Frame) -> bool:
        if frame.transaction != self.transaction:
            return False
        if frame.sequence != self.expected_sequence:
            return False
        self.offset += len(frame.payload)
        self.expected_sequence += 1
        return True

    def nack(self, frame: Frame, error: int) -> bytes:
        return pack_ack(NACK, self.transaction, frame.type,
                        self.expected_sequence, self.offset, error)
