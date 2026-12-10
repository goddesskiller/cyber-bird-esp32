#!/usr/bin/env python3
import struct
import unittest

from birdnet_protocol import (
    ACK,
    CALL_QUERY,
    DETAIL_PROGRESS,
    DETAIL_QUERY,
    LIVE_AUDIO_BEGIN,
    LIVE_AUDIO_DATA,
    LIVE_AUDIO_END,
    LIVE_DETAIL,
    MEDIA_QUERY,
    WORLD_QUERY,
    FILE_DATA,
    FILE_END,
    NACK,
    REC_START,
    ChunkTracker,
    FrameReader,
    pack_ack,
    pack_frame,
)


class ProtocolTests(unittest.TestCase):
    def test_round_trip_and_fragmentation(self):
        first = pack_frame(REC_START, 42, 0, b"48000")
        second = pack_frame(FILE_DATA, 42, 1, b"abc")
        reader = FrameReader()
        frames = []
        for byte in first + second:
            frames.extend(reader.feed(bytes([byte])))
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].type, REC_START)
        self.assertEqual(frames[0].transaction, 42)
        self.assertEqual(frames[0].payload, b"48000")
        self.assertEqual(frames[1].payload, b"abc")

    def test_bad_crc_and_garbage_recovery(self):
        valid = pack_frame(FILE_END, 7, 2, b"done")
        corrupted = bytearray(valid)
        corrupted[-1] ^= 0xFF
        reader = FrameReader()
        self.assertEqual(reader.feed(b"garbage" + corrupted), [])
        frames = reader.feed(valid)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].payload, b"done")

    def test_bad_version_and_length_do_not_allocate(self):
        reader = FrameReader()
        bad_version = pack_frame(FILE_DATA, 1, 0, b"x")
        bad_version = bad_version[:4] + b"\x63" + bad_version[5:]
        self.assertEqual(reader.feed(bad_version), [])
        huge = struct.pack("<4sBBHIHHI", b"PBRD", 1, FILE_DATA, 0, 1, 0, 0, 65537)
        self.assertEqual(reader.feed(huge), [])
        self.assertLessEqual(len(reader._buffer), 3)

    def test_duplicate_and_out_of_order_chunks(self):
        tracker = ChunkTracker(9)
        first = FrameReader().feed(pack_frame(FILE_DATA, 9, 0, b"ab"))[0]
        self.assertTrue(tracker.accept(first))
        self.assertFalse(tracker.accept(first))
        self.assertEqual(tracker.offset, 2)
        future = FrameReader().feed(pack_frame(FILE_DATA, 9, 2, b"cd"))[0]
        self.assertFalse(tracker.accept(future))
        self.assertEqual(tracker.offset, 2)
        third = FrameReader().feed(pack_frame(FILE_DATA, 9, 1, b"cd"))[0]
        self.assertTrue(tracker.accept(third))
        self.assertEqual(tracker.offset, 4)

    def test_ack_and_nack_payload(self):
        ack = pack_ack(ACK, 9, FILE_DATA, 3, 2048, 0)
        frames = list(FrameReader().feed(ack))
        self.assertEqual(len(frames), 1)
        original_type, sequence, offset, error = struct.unpack(
            "<BHIB", frames[0].payload
        )
        self.assertEqual((original_type, sequence, offset, error),
                         (FILE_DATA, 3, 2048, 0))
        nack = pack_ack(NACK, 9, FILE_DATA, 4, 1024, 7)
        _, _, offset, error = struct.unpack(
            "<BHIB", FrameReader().feed(nack)[0].payload
        )
        self.assertEqual((offset, error), (1024, 7))

    def test_ack_required_flag_round_trip(self):
        frame = FrameReader().feed(pack_frame(FILE_DATA, 7, 3, b"payload", flags=1))[0]
        self.assertEqual(frame.flags, 1)
        self.assertEqual(frame.sequence, 3)

    def test_detail_messages_are_host_to_device(self):
        from birdnet_protocol import validate_direction
        for message in (DETAIL_QUERY, DETAIL_PROGRESS, CALL_QUERY, WORLD_QUERY, MEDIA_QUERY,
                        LIVE_DETAIL, LIVE_AUDIO_BEGIN, LIVE_AUDIO_DATA, LIVE_AUDIO_END):
            frame = FrameReader().feed(pack_frame(message, 9, 0, b"x"))[0]
            validate_direction(frame, from_host=True)
            with self.assertRaises(ValueError):
                validate_direction(frame, from_host=False)

    def test_media_query_payload(self):
        frame = FrameReader().feed(pack_frame(MEDIA_QUERY, 9, 0, bytes([14]) + struct.pack("<I", 0x12345678)))[0]
        self.assertEqual(frame.payload[0], 14)
        self.assertEqual(struct.unpack("<I", frame.payload[1:])[0], 0x12345678)

    def test_payload_limit(self):
        with self.assertRaises(ValueError):
            pack_frame(FILE_DATA, 1, 0, b"x" * 65537)


if __name__ == "__main__":
    unittest.main()
