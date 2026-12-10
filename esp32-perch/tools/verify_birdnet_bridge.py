#!/usr/bin/env python3
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import urllib.error
import wave
import zlib
from unittest import mock

import numpy as np
from PIL import Image

from birdnet_bridge import (
    FILE_CALL,
    FILE_CALL_PACKAGE,
    FILE_DETAIL,
    FILE_MAP,
    FILE_MONTHLY,
    FILE_PROFILE,
    FILE_SCAN_VIDEO,
    FILE_INFER_VIDEO,
    FILE_CLICK_SOUND,
    FILE_TOWER_TRANSITION,
    DETAIL_FILE_KINDS,
    FILE_NARRATION,
    FILE_PACKAGE,
    FILE_VISUAL,
    FILE_WORLD,
    FILE_DETAIL_STICKER,
    FILE_STICKER,
    PCM_BYTES,
    RGB565_BYTES,
    DeviceAborted,
    Recognition,
    SerialBirdnetHost,
    SPECIES_URL,
    STICKERS_URL,
    capture_external_pcm,
    host_online_payload,
    _download,
    _json_resource,
    load_map,
    lookup_species_index,
    metadata_for,
    recognize_long_pcm,
    recognition_from_predictions,
    recognize_pcm,
    resolve_species_resources,
    rgb565_from_webp,
    save_recording_diagnostics,
    validate_complete_metadata,
)
from perch_v12_pack import v12_recipe_version
from birdnet_protocol import (
    ABORT, ACK, CACHE_QUERY, CALL_QUERY, DETAIL_PROGRESS, DETAIL_QUERY, WORLD_QUERY,
    FILE_BEGIN, FILE_DATA, FILE_END, LOG, NACK, REC_END,
    LIVE_AUDIO_BEGIN, LIVE_AUDIO_DATA, LIVE_AUDIO_END,
    Frame, FrameReader, pack_ack, pack_frame,
)


ALBUM_HTML = r'''
<h2>How big is the Swinhoe's White-eye?</h2>
<p>The Swinhoe's White-eye is about ≈11 cm long and weighs around 11 g.</p>
<p>It is most often recorded in China, United States and Singapore.</p>
<p>At the hotspots we track, it is recorded most in April, October, November and December (Northern Hemisphere).</p>
<p>eBird records via GBIF up to 2024-12-31. A record means someone listed it; more records partly mean more birders, not more birds.</p>
<p>Data: eBird (via GBIF, CC BY 4.0) · AVONET</p>
'''


class FakeCacheSerial:
    def __init__(self, hit, respond=True):
        self.buffer = bytearray()
        self.hit = hit
        self.respond = respond

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, length):
        data = bytes(self.buffer[:length])
        del self.buffer[:length]
        return data

    def write(self, _data):
        if not self.respond:
            return len(_data)
        offset = RGB565_BYTES if self.hit else 0
        error = 0 if self.hit else 1
        self.buffer.extend(pack_ack(ACK, 1, CACHE_QUERY, 0, offset, error))
        return len(_data)


class FakeFileSerial:
    def __init__(self):
        self.buffer = bytearray()
        self.frames = []
        self.reader = FrameReader()
        self.received = 0
        self.write_sizes = []
        self.writes = []

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, length):
        data = bytes(self.buffer[:length])
        del self.buffer[:length]
        return data

    def flush(self):
        pass

    def write(self, data):
        self.write_sizes.append(len(data))
        self.writes.append(bytes(data))
        frames = self.reader.feed(data)
        self.frames.extend(frames)
        for frame in frames:
            if frame.type == FILE_BEGIN:
                self.received = 0
                offset = 0
            elif frame.type == FILE_DATA:
                self.received += len(frame.payload)
                offset = self.received
            else:
                offset = self.received
            self.buffer.extend(pack_ack(ACK, frame.transaction, frame.type,
                                        frame.sequence, offset, 0))
        return len(data)


def make_file_host(transport="serial"):
    host = SerialBirdnetHost.__new__(SerialBirdnetHost)
    host.serial = FakeFileSerial()
    host.reader = FrameReader()
    host.queue = []
    host.transaction = 0
    host.ABORT = ABORT
    host.ACK = ACK
    host.NACK = NACK
    host.FILE_BEGIN = FILE_BEGIN
    host.FILE_DATA = FILE_DATA
    host.FILE_END = FILE_END
    host.CACHE_QUERY = CACHE_QUERY
    host.LOG = LOG
    host.pack_frame = pack_frame
    host.transport = transport
    return host


class SerialFileTests(unittest.TestCase):
    def test_file_data_chunks_are_bounded_to_256_bytes(self):
        serial = FakeFileSerial()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = serial
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.CACHE_QUERY = CACHE_QUERY
        host.LOG = LOG
        host.pack_frame = pack_frame
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 4)
            host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        chunks = [frame.payload for frame in serial.frames if frame.type == FILE_DATA]
        self.assertEqual(len(b"".join(chunks)), 1000)
        self.assertTrue(all(len(chunk) <= 256 for chunk in chunks))
        self.assertTrue(all(size <= 64 for size in serial.write_sizes))

    def test_large_chunks_and_serial_baud_are_configurable(self):
        serial = FakeFileSerial()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = serial
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.CACHE_QUERY = CACHE_QUERY
        host.LOG = LOG
        host.pack_frame = pack_frame
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 20)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "2048"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        chunks = [frame.payload for frame in serial.frames if frame.type == FILE_DATA]
        self.assertEqual(len(b"".join(chunks)), 5000)
        self.assertTrue(all(len(chunk) <= 2048 for chunk in chunks))
        self.assertLess(len(chunks), 5)

    def test_4096_byte_chunks_reduce_ack_round_trips(self):
        host = make_file_host("wifi")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 20)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "4096"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "8193"}), \
                    self.assertRaisesRegex(ValueError, "8192"):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        chunks = [frame.payload for frame in host.serial.frames if frame.type == FILE_DATA]
        self.assertEqual([len(chunk) for chunk in chunks], [4096, 904])
        self.assertEqual(len(b"".join(chunks)), 5000)

    def test_8192_byte_chunks_reduce_ack_round_trips(self):
        host = make_file_host("wifi")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 40)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "8192"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "8193"}), \
                    self.assertRaisesRegex(ValueError, "8192"):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        chunks = [frame.payload for frame in host.serial.frames if frame.type == FILE_DATA]
        self.assertEqual([len(chunk) for chunk in chunks], [8192, 1808])
        self.assertEqual(len(b"".join(chunks)), 10000)

    def test_file_data_uses_bounded_four_chunk_ack_batches(self):
        expected_waits = {1: 3, 4: 3, 5: 4, 8: 4, 9: 5}
        expected_flags = {
            1: [1], 4: [0, 0, 0, 1], 5: [0, 0, 0, 1, 1],
            8: [0, 0, 0, 1, 0, 0, 0, 1],
            9: [0, 0, 0, 1, 0, 0, 0, 1, 1],
        }
        for count, waits in expected_waits.items():
            host = make_file_host("wifi")
            host.wait_ack = mock.Mock(wraps=host.wait_ack)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "sample.bin"
                path.write_bytes(bytes(range(256)) * count)
                with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "256", "PERCH_ACK_ASYNC": "0"}):
                    host.send_file(FILE_STICKER, "Poecile atricapillus", path)
            self.assertEqual(host.wait_ack.call_count, waits, f"{count} chunks")
            frames = [frame for frame in host.serial.frames if frame.type == FILE_DATA]
            self.assertEqual([frame.flags for frame in frames], expected_flags[count],
                             f"incorrect ACK_REQUIRED flags for {count} chunks")
        host = make_file_host("wifi")
        host.wait_ack = mock.Mock(wraps=host.wait_ack)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(256)) * 4)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "256", "PERCH_ACK_BATCH": "1", "PERCH_ACK_ASYNC": "0"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        self.assertEqual(host.wait_ack.call_count, 6)
        self.assertTrue(all(frame.flags == 1 for frame in host.serial.frames
                            if frame.type == FILE_DATA))

    def test_pipelined_ack_waits_only_for_begin_and_end(self):
        host = make_file_host("wifi")
        host.wait_ack = mock.Mock(wraps=host.wait_ack)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(256)) * 9)
            with mock.patch.dict(os.environ, {"PERCH_FILE_CHUNK": "256", "PERCH_ACK_ASYNC": "1"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        self.assertEqual(host.wait_ack.call_count, 2)
        flags = [frame.flags for frame in host.serial.frames if frame.type == FILE_DATA]
        self.assertEqual(flags, [0, 0, 0, 1, 0, 0, 0, 1, 1])

    def test_wifi_frames_are_written_once_whole(self):
        host = make_file_host("wifi")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 4)
            host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        self.assertTrue(any(size > 64 for size in host.serial.write_sizes),
                        "Wi-Fi test must exercise a frame larger than 64 bytes")
        for data in host.serial.writes:
            self.assertEqual(len(FrameReader().feed(data)), 1,
                             "each Wi-Fi write must contain exactly one complete PBRD frame")

    def test_send_file_reports_successful_transfer_time(self):
        host = make_file_host("wifi")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 4)
            with mock.patch("builtins.print") as output:
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        messages = [call.args[0] for call in output.call_args_list]
        prefix = f"file complete: kind={FILE_STICKER} bytes=1000 elapsed="
        self.assertTrue(any(message.startswith(prefix) and message.endswith("s")
                            for message in messages), messages)

    def test_failed_transfer_does_not_report_completion(self):
        host = make_file_host("wifi")
        host.wait_ack = mock.Mock(side_effect=TimeoutError("late ACK"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(b"abc")
            with self.assertRaises(TimeoutError), mock.patch("builtins.print") as output:
                host.send_file(FILE_STICKER, "Cuculus canorus", path)
        messages = [call.args[0] for call in output.call_args_list]
        self.assertFalse(any(message.startswith("file complete:") for message in messages), messages)

    def test_serial_baud_is_configurable(self):
        with mock.patch("serial.Serial") as serial_class, \
                mock.patch.dict(os.environ, {"PERCH_SERIAL_BAUD": "460800", "PERCH_TRANSPORT": "serial"}):
            SerialBirdnetHost("/dev/test")
        serial_class.assert_called_once_with("/dev/test", 460800, timeout=0.02, exclusive=True)


class DetailSerialTests(unittest.TestCase):
    def host(self, serial):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = serial
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.CACHE_QUERY = CACHE_QUERY
        host.DETAIL_QUERY = DETAIL_QUERY
        host.DETAIL_PROGRESS = DETAIL_PROGRESS
        host.CALL_QUERY = CALL_QUERY
        host.WORLD_QUERY = WORLD_QUERY
        host.RESULT = 8
        host.LOG = LOG
        host.pack_frame = pack_frame
        return host

    def test_file_begin_keeps_legacy_and_appends_recipe_for_detail(self):
        serial = FakeFileSerial()
        host = self.host(serial)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(b"abc")
            host.send_file(FILE_STICKER, "Cuculus canorus", path)
            host.send_file(FILE_MAP, "Cuculus canorus", path,
                           recipe_version="0123456789abcdef")
        begins = [frame for frame in serial.frames if frame.type == FILE_BEGIN]
        self.assertEqual(len(begins[0].payload), 57)
        self.assertEqual(len(begins[1].payload), 73)
        self.assertEqual(begins[1].payload[-16:], b"0123456789abcdef")

    def test_detail_file_requires_valid_recipe(self):
        host = self.host(FakeFileSerial())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(b"abc")
            with self.assertRaises(ValueError):
                host.send_file(FILE_DETAIL_STICKER, "Cuculus canorus", path)
            with self.assertRaises(ValueError):
                host.send_file(FILE_MAP, "Cuculus canorus", path,
                               recipe_version="not-a-version")

    def test_detail_query_and_progress_payloads(self):
        serial = FakeFileSerial()
        host = self.host(serial)
        self.assertTrue(host.query_detail("Cuculus canorus", "map", "0123456789abcdef"))
        host.send_detail_progress("0123456789abcdef", 2, 45)
        query = next(frame for frame in serial.frames if frame.type == DETAIL_QUERY)
        self.assertEqual(len(query.payload), 129)
        self.assertEqual(query.payload[:15], b"Cuculus_canorus")
        self.assertEqual(query.payload[48:51], b"map")
        self.assertEqual(query.payload[-16:], b"0123456789abcdef")
        progress = next(frame for frame in serial.frames if frame.type == DETAIL_PROGRESS)
        self.assertEqual(progress.payload[:2], bytes([2, 45]))
        self.assertEqual(progress.payload[2:], b"0123456789abcdef")

    def test_call_and_world_queries(self):
        serial = FakeFileSerial()
        host = self.host(serial)
        self.assertTrue(host.query_call("Hemiprocne longipennis", "map", "0123456789abcdef"))
        self.assertTrue(host.query_world(0x12345678))
        call = next(frame for frame in serial.frames if frame.type == CALL_QUERY)
        self.assertEqual(len(call.payload), 129)
        self.assertEqual(call.payload[:15], b"Hemiprocne_long")
        self.assertEqual(call.payload[-16:], b"0123456789abcdef")
        world = next(frame for frame in serial.frames if frame.type == WORLD_QUERY)
        self.assertEqual(world.payload, b"\x78\x56\x34\x12")

    def test_result_contains_detail_status_and_recipe(self):
        serial = FakeFileSerial()
        host = self.host(serial)
        recognition = Recognition("Cuculus canorus", "Common Cuckoo", 0.9, 2, "map")
        host.send_result(recognition, 0, detail_status=3, recipe_version="0123456789abcdef",
                         recording_version="fedcba9876543210")
        result = next(frame for frame in serial.frames if frame.type == 8)
        text = result.payload.decode()
        self.assertIn("detailStatus=3", text)
        self.assertIn("recipeVersion=0123456789abcdef", text)
        self.assertIn("recordingVersion=fedcba9876543210", text)

    def test_transition_media_kind_is_registered(self):
        self.assertEqual(FILE_TOWER_TRANSITION, 17)
        self.assertIn(FILE_TOWER_TRANSITION, DETAIL_FILE_KINDS)


class V12PreparationTests(unittest.TestCase):
    def setUp(self):
        self.host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        self.host.query_detail = mock.Mock(return_value=True)
        self.host.query_world = mock.Mock(return_value=True)
        self.host.query_media = mock.Mock(return_value=True)
        self.host.send_file = mock.Mock()
        self.host.send_detail_progress = mock.Mock()
        self.recognition = Recognition("Cuculus canorus", "Common Cuckoo", 0.9, 2, "test-map")
        self.recipe = {
            "formatVersion": 3,
            "structureVersion": "migration-tower-1",
            "mapVersion": "test-map",
            "generatedAt": "2026-12-05",
            "worldCrc": 0x12345678,
            "clickSoundCrc": 0x33333333,
            "narrationModel": "MiniCPM5-15B-A2.5B",
            "voiceModel": "VoxCPM2",
            "dataSnapshot": "snapshot",
            "generatorVersion": "10",
        }
        self.host._v12_recipe = mock.Mock(return_value=(self.recipe, Path("/world.rgb565")))
        self.pack = mock.Mock()
        self.pack.recipe_version = "0123456789abcdef"
        self.pack.directory = Path("/package")
        self.pack.package_manifest = Path("/package.txt")
        self.pack.root_pointer = Path("/detail.txt")
        self.reference = {
            "profile": {
                "slogan": "春天信使", "bodyText": "体长30厘米", "status": "LC",
                "diet": "昆虫", "habitat": "林地", "identification": "布谷声",
                "threats": "暂无可靠资料",
            },
            "route": {
                "origin": {"label": "西伯利亚", "latitude": 60.0, "longitude": 100.0},
                "destination": {"label": "中国南方", "latitude": 22.0, "longitude": 110.0},
                "stopovers": [{"label": "蒙古高原", "latitude": 47.0, "longitude": 105.0}],
                "towerIndex": 1,
                "migrationWindow": "4–8月",
                "distanceText": "约2500km",
                "seasonalStatus": "南迁中",
                "movement": "migrant",
            },
            "tower": {"label": "杭州", "latitude": 30.2741, "longitude": 120.1551},
            "narration": "大杜鹃号，杭州塔台。联络建立。你的参考航线为西伯利亚至印度及东南亚，杭州为联络经停。请报告当前区域与飞行状态，保持频道畅通。",
        }

    def prepare(self, pack=None, error=None):
        cached = {"metadata": {"zh": "大杜鹃"}}
        with mock.patch.dict(os.environ, {"PERCH_VOICE_REFERENCE": "/voice"}), \
                mock.patch("birdnet_bridge.v12_recipe_version", return_value="0123456789abcdef"), \
                mock.patch("birdnet_bridge.build_v12_pack", return_value=pack or self.pack,
                           side_effect=error) as build, \
                mock.patch("birdnet_bridge.load_occurrences", create=True) as occurrences, \
                mock.patch("birdnet_bridge.generate_bird_reference", return_value=self.reference) as reference, \
                mock.patch("birdnet_bridge.synthesize_voxcpm2", return_value=b"pcm") as speech, \
                mock.patch("birdnet_bridge._voice_reference_text", return_value="完整逐字稿"), \
                mock.patch("birdnet_bridge.make_cache", return_value=cached), \
                mock.patch("birdnet_bridge.update_v12_world_crc") as world_update:
            self.world_update = world_update
            result = self.host.prepare_v12(self.recognition)
        return result, build, occurrences, reference, speech

    def test_recipe_does_not_need_lyrebird_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            voice = root / "clone.wav"
            voice.write_bytes(b"authorized-reference")
            voice_text = root / "clone.txt"
            voice_text.write_text("完整逐字稿", encoding="utf-8")
            world = root / "world.rgb565"
            world.write_bytes(bytes(480 * 192 * 2))
            env = {"PERCH_VOICE_REFERENCE": str(voice),
                   "PERCH_VOICE_REFERENCE_TEXT": str(voice_text),
                   "PERCH_WORLD_IMAGE": str(world)}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("birdnet_bridge.subprocess.check_output") as git:
                recipe, world_path = SerialBirdnetHost._v12_recipe(self.host, self.recognition)
        self.assertEqual(world_path, world)
        self.assertNotIn("lyrebirdDir", recipe)
        self.assertNotIn("lyrebirdRevision", recipe)
        self.assertEqual(recipe["generatorVersion"], "10")
        self.assertEqual(recipe["voiceReferenceTextSha256"],
                         hashlib.sha256("完整逐字稿".encode("utf-8")).hexdigest())
        git.assert_not_called()

    def sent_kinds(self):
        return [call.args[0] for call in self.host.send_file.call_args_list]

    def test_generation_date_and_structure_change_recipe_identity(self):
        self.assertEqual(v12_recipe_version(dict(self.recipe, generatedAt="2026-12-06")),
                         v12_recipe_version(self.recipe))
        self.assertNotEqual(v12_recipe_version(dict(self.recipe, structureVersion="gbif-records-1")),
                            v12_recipe_version(self.recipe))

    def test_shared_world_and_click_do_not_change_static_recipe_identity(self):
        changed = dict(self.recipe, worldCrc=0x87654321, worldSha256="a" * 64,
                       clickSoundCrc=3, clickSoundSha256="d" * 64)
        self.assertEqual(v12_recipe_version(changed), v12_recipe_version(self.recipe))

    def test_complete_cache_does_not_generate_or_send(self):
        result, build, occurrences, reference, speech = self.prepare()
        self.assertEqual(result, (0, "0123456789abcdef"))
        build.assert_not_called()
        occurrences.assert_not_called()
        reference.assert_not_called()
        speech.assert_not_called()
        self.host.send_file.assert_not_called()
        self.host.query_media.assert_not_called()
        self.assertEqual(self.host.query_detail.call_count, 1)
        self.assertEqual(self.host.query_world.call_count, 1)
        self.assertIn(mock.call("0123456789abcdef", 5, 50),
                      self.host.send_detail_progress.call_args_list)
        self.assertIn(mock.call("0123456789abcdef", 5, 100),
                      self.host.send_detail_progress.call_args_list)

    def test_missing_static_generates_once_and_commits_root_last(self):
        self.host.query_detail.return_value = False
        result, build, occurrences, reference, speech = self.prepare()
        self.assertEqual(result[0], 0)
        self.assertEqual(build.call_args.args[0], "Cuculus_canorus")
        self.assertEqual(build.call_args.args[1], self.reference)
        occurrences.assert_not_called()
        reference.assert_called_once()
        speech.assert_called_once_with(self.reference["narration"], Path("/voice"),
                                       reference_text="完整逐字稿")
        self.assertEqual(self.sent_kinds(), [
            FILE_DETAIL_STICKER, FILE_MAP, FILE_PROFILE,
            FILE_NARRATION, FILE_PACKAGE, FILE_DETAIL,
        ])
        self.assertNotIn(FILE_MONTHLY, self.sent_kinds())
        self.assertEqual(self.host.send_file.call_args_list[-1].args[0], FILE_DETAIL)

    def test_missing_world_sends_only_shared_background(self):
        self.host.query_world.return_value = False
        result, build, occurrences, reference, speech = self.prepare()
        self.assertEqual(result[0], 0)
        build.assert_not_called()
        occurrences.assert_not_called()
        reference.assert_not_called()
        speech.assert_not_called()
        self.assertEqual(self.sent_kinds(), [FILE_WORLD])
        self.world_update.assert_called_once()

    def test_generation_failure_marks_detail_unavailable(self):
        self.host.query_detail.return_value = False
        with mock.patch("builtins.print") as output:
            result, _build, _occurrences, _reference, _speech = self.prepare(error=RuntimeError("model failed"))
        self.assertEqual(result, (3, "0123456789abcdef"))
        self.host.send_file.assert_not_called()
        messages = [call.args[0] for call in output.call_args_list]
        self.assertTrue(any("stage=package failed" in message for message in messages), messages)

    def test_device_abort_is_not_swallowed(self):
        self.host.query_detail.return_value = False
        with self.assertRaises(DeviceAborted):
            self.prepare(error=DeviceAborted("device aborted"))


class LivePreparationTests(unittest.TestCase):
    def setUp(self):
        V12PreparationTests.setUp(self)
        self.host.send_live_detail = mock.Mock()
        self.approach = {
            "runway": "02", "altitudeM": 80, "distanceKm": 1.2,
            "groundSpeedKt": 24, "windDirection": "东南", "windSpeedMps": 3,
        }
        common = {
            "formatVersion": 3, "structureVersion": "balcony-landing-1",
            "generatorVersion": "11", "approach": self.approach,
        }
        self.live_recipes = [
            (dict(self.recipe, **common, sessionNonce="a" * 16), Path("/world.rgb565")),
            (dict(self.recipe, **common, sessionNonce="b" * 16), Path("/world.rgb565")),
        ]
        self.host._live_recipe = mock.Mock(side_effect=self.live_recipes)
        self.narration_tmp = tempfile.TemporaryDirectory()
        self.narration_env = mock.patch.dict(
            os.environ, {"PERCH_NARRATION_DIR": self.narration_tmp.name})
        self.narration_env.start()
        self.addCleanup(self.narration_env.stop)
        self.addCleanup(self.narration_tmp.cleanup)

    def test_every_recognition_generates_a_new_live_detail(self):
        with mock.patch("birdnet_bridge.make_cache", return_value={"metadata": {"zh": "大杜鹃"}}), \
                mock.patch("birdnet_bridge.generate_landing_reference", return_value=self.reference) as generate, \
                mock.patch("birdnet_bridge.build_live_detail_payload", return_value=b"live-detail", create=True) as build:
            first = self.host.prepare_live(self.recognition)
            second = self.host.prepare_live(self.recognition)
        self.assertEqual(first[0], 0)
        self.assertEqual(second[0], 0)
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(generate.call_count, 2)
        self.assertTrue(all(call.args[1:] != (5, 100)
                            for call in self.host.send_detail_progress.call_args_list),
                        self.host.send_detail_progress.call_args_list)
        self.assertEqual(build.call_count, 2)
        self.assertEqual(self.host.send_live_detail.call_count, 2)
        self.host.query_detail.assert_not_called()
        self.host.query_world.assert_not_called()
        self.host.send_file.assert_not_called()
        self.assertIs(self.host.live_reference, self.reference)
        self.assertEqual(generate.call_args.args[1], self.approach)

    def test_live_prepare_saves_every_vox_narration_for_subtitles(self):
        with mock.patch("birdnet_bridge.make_cache", return_value={"metadata": {"zh": "大杜鹃"}}), \
                mock.patch("birdnet_bridge.generate_landing_reference", return_value=self.reference), \
                mock.patch("birdnet_bridge.build_live_detail_payload", return_value=b"live-detail", create=True):
            first = self.host.prepare_live(self.recognition)
            second = self.host.prepare_live(self.recognition)
        self.assertEqual(first[0], 0)
        self.assertEqual(second[0], 0)
        files = sorted(Path(self.narration_tmp.name).glob("*.txt"))
        self.assertEqual(len(files), 2, files)
        contents = [path.read_text(encoding="utf-8") for path in files]
        for text in contents:
            self.assertIn(self.reference["narration"], text)
            self.assertIn("大杜鹃", text)
            self.assertIn("Cuculus canorus", text)
            self.assertIn("0.9000", text)
            self.assertIn("阳台02号跑道", text)
            self.assertIn("80米", text)
            self.assertIn("1.2公里", text)
            self.assertIn("24节", text)
            self.assertIn("东南风3米每秒", text)
        self.assertTrue(any("aaaaaaaa" in path.name for path in files), files)
        self.assertTrue(any("bbbbbbbb" in path.name for path in files), files)

    def test_live_prepare_does_not_flash_cache_between_model_states(self):
        with mock.patch("birdnet_bridge.make_cache", return_value={"metadata": {"zh": "大杜鹃"}}), \
                mock.patch("birdnet_bridge.generate_landing_reference", return_value=self.reference), \
                mock.patch("birdnet_bridge.build_live_detail_payload", return_value=b"live-detail", create=True):
            result = self.host.prepare_live(self.recognition)
        self.assertEqual(result[0], 0)
        phases = [call.args[1] for call in self.host.send_detail_progress.call_args_list]
        self.assertEqual(phases, [1], phases)

    def test_live_generation_failure_is_real(self):
        with mock.patch("birdnet_bridge.make_cache", return_value={"metadata": {"zh": "大杜鹃"}}), \
                mock.patch("birdnet_bridge.generate_landing_reference", side_effect=RuntimeError("model failed")):
            result = self.host.prepare_live(self.recognition)
        self.assertEqual(result[0], 3)
        self.host.send_live_detail.assert_not_called()

    def test_delivery_uses_live_prepare(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.prepare_live = mock.Mock(return_value=(0, "0123456789abcdef"))
        host.send_result = mock.Mock()
        host.stream_live_narration = mock.Mock()
        with mock.patch("birdnet_bridge.save_recording_diagnostics"):
            host.deliver_recording(b"pcm", self.recognition)
        host.prepare_live.assert_called_once_with(self.recognition)
        host.send_result.assert_called_once_with(self.recognition, 0, 0, "0123456789abcdef")
        host.stream_live_narration.assert_called_once_with()


class UdpTransportTests(unittest.TestCase):
    def test_udp_transactions_survive_bridge_restart_without_reuse(self):
        fake_serial = mock.Mock()
        with mock.patch.dict(os.environ, {"PERCH_TRANSPORT": "udp"}), \
                mock.patch("birdnet_bridge.UdpSerial", return_value=fake_serial), \
                mock.patch("birdnet_bridge.secrets.randbelow", return_value=123) as random, \
                mock.patch("birdnet_bridge.time.sleep"):
            host = SerialBirdnetHost("/dev/unused")
        random.assert_called_once_with(0xFFFFFFFE)
        self.assertEqual(host.transaction, 124)

    def test_udp_default_chunks_and_batch_ack(self):
        host = make_file_host("udp")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(256)) * 10)
            host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        frames = [frame for frame in host.serial.frames if frame.type == FILE_DATA]
        self.assertEqual([len(frame.payload) for frame in frames], [1200, 1200, 160])
        self.assertEqual([frame.flags for frame in frames], [0, 0, 1])

    def test_udp_batch_timeout_resends_without_duplicate_commit(self):
        host = make_file_host("udp")
        calls = {"data": 0}

        def flaky_ack(_transaction, original_type, _sequence, _offset, *args, **kwargs):
            if original_type == FILE_DATA and calls["data"] == 0:
                calls["data"] += 1
                raise TimeoutError("lost UDP ACK")

        host.wait_ack = mock.Mock(side_effect=flaky_ack)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(256)) * 4)
            with mock.patch.dict(os.environ, {"PERCH_UDP_CHUNK": "256"}):
                host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        frames = [frame for frame in host.serial.frames if frame.type == FILE_DATA]
        self.assertEqual(len(frames), 8)
        self.assertEqual(calls["data"], 1)
        self.assertEqual(host.wait_ack.call_count, 4)

    def test_udp_result_is_retried_until_ack(self):
        host = make_file_host("udp")
        host.write_frame = mock.Mock()
        host.wait_ack = mock.Mock(side_effect=[TimeoutError("lost result ACK"), None])
        recognition = Recognition("Cuculus canorus", "Common Cuckoo", 0.9, 2, "test-map")
        host.send_result(recognition, 0, 0, "0123456789abcdef")
        self.assertEqual(host.write_frame.call_count, 2)
        self.assertEqual(host.wait_ack.call_count, 2)

    def test_udp_end_timeout_resends_end(self):
        host = make_file_host("udp")
        failed = {"end": False}

        def flaky_ack(_transaction, original_type, _sequence, _offset, *args, **kwargs):
            if original_type == FILE_END and not failed["end"]:
                failed["end"] = True
                raise TimeoutError("lost END ACK")

        host.wait_ack = mock.Mock(side_effect=flaky_ack)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(b"payload")
            host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        ends = [frame for frame in host.serial.frames if frame.type == FILE_END]
        self.assertEqual(len(ends), 2)
        self.assertEqual(ends[0].payload, ends[1].payload)
        self.assertEqual(host.wait_ack.call_count, 4)

    def test_udp_nack_retries_current_message(self):
        host = make_file_host("udp")
        host.write_frame = mock.Mock()
        host.wait_ack = mock.Mock(side_effect=[RuntimeError("NACK sequence"), None])
        host.send_with_ack(FILE_END, 1, 0, 0, b"crc")
        self.assertEqual(host.write_frame.call_count, 2)
        self.assertEqual(host.wait_ack.call_count, 2)

    def test_udp_retry_exhaustion_is_not_complete(self):
        host = make_file_host("udp")
        host.write_frame = mock.Mock()
        host.wait_ack = mock.Mock(side_effect=TimeoutError("still lost"))
        with self.assertRaisesRegex(TimeoutError, "still lost"):
            host.send_with_ack(FILE_END, 1, 0, 0, b"crc")
        self.assertEqual(host.write_frame.call_count, 4)
        self.assertEqual(host.wait_ack.call_count, 4)


class LiveStreamingTests(unittest.TestCase):
    def test_udp_stream_uses_mtu_safe_chunks(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.transaction = 0
        host.live_version = "0123456789abcdef"
        host.live_reference = {"narration": "大杜鹃号，杭州塔台。允许降落阳台02号跑道。"}
        host.send_detail_progress = mock.Mock()
        host.write_frame = mock.Mock()
        host.wait_ack = mock.Mock(return_value=0)
        host.transport = "udp"
        pcm = bytes(range(256)) * 16

        def fake_stream(*args, **kwargs):
            kwargs["on_pcm"](pcm)
            return {"bytes": len(pcm), "frames": len(pcm) // 2,
                    "crc": f"{zlib.crc32(pcm) & 0xFFFFFFFF:08x}"}

        with mock.patch.dict(os.environ, {"PERCH_VOICE_REFERENCE": "/voice"}), \
                mock.patch("birdnet_bridge.stream_voxcpm2", side_effect=fake_stream):
            self.assertEqual(host.stream_live_narration(), 0)
        calls = [call for call in host.write_frame.call_args_list
                 if call.args[0] == LIVE_AUDIO_DATA]
        self.assertEqual([len(call.args[3]) for call in calls], [1200, 1200, 1200, 496])
        self.assertEqual([call.args[4] for call in calls], [0, 0, 0, 1])
        self.assertEqual(host.wait_ack.call_args_list[0].kwargs["timeout"], 6.0)
        self.assertNotIn(mock.call("0123456789abcdef", 5, 100),
                         host.send_detail_progress.call_args_list)

    def test_stream_sends_chunks_before_end_and_crc_at_end(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.transaction = 0
        host.live_version = "0123456789abcdef"
        host.live_reference = {"narration": "大杜鹃号，杭州塔台。允许降落阳台02号跑道。"}
        host.send_detail_progress = mock.Mock()
        host.write_frame = mock.Mock()
        host.transport = "udp"
        failed = {"data": False}

        def flaky_ack(_transaction, original_type, _sequence, _offset, *args, **kwargs):
            if original_type == LIVE_AUDIO_DATA and not failed["data"]:
                failed["data"] = True
                raise TimeoutError("lost live UDP ACK")

        host.wait_ack = mock.Mock(side_effect=flaky_ack)
        chunks = [bytes([index]) * 4096 for index in range(9)]
        crc = 0
        for chunk in chunks:
            crc = zlib.crc32(chunk, crc) & 0xFFFFFFFF

        def fake_stream(*args, **kwargs):
            for chunk in chunks:
                kwargs["on_pcm"](chunk)
            return {"bytes": 36864, "frames": 18432, "crc": f"{crc:08x}"}

        with mock.patch.dict(os.environ, {"PERCH_VOICE_REFERENCE": "/voice"}), \
                mock.patch("birdnet_bridge.stream_voxcpm2", side_effect=fake_stream) as stream:
            result = host.stream_live_narration()
        self.assertEqual(result, 0)
        stream.assert_called_once()
        calls = host.write_frame.call_args_list
        self.assertEqual(calls[0].args[0], LIVE_AUDIO_BEGIN)
        self.assertEqual(calls[-1].args[0], LIVE_AUDIO_END)
        data_calls = [call for call in calls if call.args[0] == LIVE_AUDIO_DATA]
        self.assertEqual([call.args[2] for call in data_calls], [0, 1, 2, 3] + list(range(31)))
        self.assertEqual([call.args[4] for call in data_calls],
                         [0, 0, 0, 1] + [int((sequence + 1) % 4 == 0 or sequence == 30)
                                        for sequence in range(31)])
        self.assertEqual([len(call.args[3]) for call in data_calls],
                         [1200] * 34 + [864])
        size, frames, expected_crc = struct.unpack("<III", calls[-1].args[3])
        self.assertEqual((size, frames, expected_crc), (36864, 18432, crc))
        self.assertEqual(calls[0].args[3][:16], b"0123456789abcdef")
        self.assertEqual(struct.unpack_from("<IBBH", calls[0].args[3], 16), (22050, 1, 16, 0))
        self.assertEqual(host.wait_ack.call_count, 11)


class SerialCacheTests(unittest.TestCase):
    def query(self, hit, respond=True):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = FakeCacheSerial(hit, respond)
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.CACHE_QUERY = CACHE_QUERY
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.LOG = LOG
        host.pack_frame = pack_frame
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.82, 1, "test-map")
        times = iter(range(32))
        with mock.patch("birdnet_bridge.time.monotonic", side_effect=lambda: next(times, 31)):
            try:
                return host.query_cache(recognition)
            except TimeoutError:
                return None

    def test_cache_hit_accepts_sticker_size_offset(self):
        self.assertTrue(self.query(hit=True))

    def test_cache_miss_returns_false(self):
        self.assertFalse(self.query(hit=False))

    def test_cache_timeout_returns_false_instead_of_crashing(self):
        self.assertIs(self.query(hit=True, respond=False), False)


class ResourceTests(unittest.TestCase):
    def test_swinhoe_metadata(self):
        recognition = Recognition("Zosterops simplex", "Swinhoe's White-eye", 0.91, 114, "test-map")
        species_row = {"authority": "Swinhoe, 1861",
                       "names": {"en": "Swinhoe's White-eye", "zh-Hans": "暗绿绣眼鸟"}}
        sticker_row = {"file": "stickers/Passeriformes/Zosteropidae/Zosterops_simplex.webp",
                       "page": "https://birdalbum.com/birds/swinhoes-white-eye/",
                       "license": "CC-BY-4.0"}
        meta = metadata_for(recognition, species_row, sticker_row, ALBUM_HTML)
        self.assertEqual(meta["zh"], "暗绿绣眼鸟")
        self.assertEqual(meta["scientific"], "Zosterops simplex")
        self.assertEqual(meta["authority"], "Swinhoe, 1861")
        self.assertEqual(meta["authorityYear"], "1861")
        self.assertEqual(meta["formatVersion"], 3)
        self.assertEqual(meta["speciesIndex"], 114)
        for field in ("en", "length", "mass", "months", "places", "recordCutoff",
                      "recordBasis", "capturedAt", "dataCredit"):
            self.assertNotIn(field, meta)
        self.assertIn("CC BY 4.0", meta["stickerCredit"])
        self.assertIn("SHA5B", meta["sourceCredit"])
        self.assertIn("CC BY-NC-SA 4.0", meta["sourceCredit"])
        self.assertIn("https://github.com/sha5b/Lyrebird", meta["sourceCredit"])

    def test_sticker_library_chinese_name_has_priority_with_local_fallback(self):
        recognition = Recognition("Cuculus canorus", "Common Cuckoo", 0.9, 9, "test-map")
        species_row = {"authority": "Linnaeus, 1758",
                       "names": {"en": "Common Cuckoo", "zh-Hans": "贴纸库杜鹃"}}
        sticker_row = {"page": "https://birdalbum.com/birds/common-cuckoo/"}
        meta = metadata_for(recognition, species_row, sticker_row, "")
        self.assertEqual(meta["zh"], "贴纸库杜鹃")
        species_row["names"].pop("zh-Hans")
        fallback = metadata_for(recognition, species_row, sticker_row, "")
        self.assertEqual(fallback["zh"], "大杜鹃")

    def test_null_sticker_page_is_accepted_without_inventing_credit(self):
        species_row, sticker_row = resolve_species_resources(
            "Crypturellus resonans",
            _json_resource(SPECIES_URL, "species.json"),
            _json_resource(STICKERS_URL, "stickers.json"),
        )
        self.assertIsNone(sticker_row["page"])
        recognition = Recognition("Crypturellus resonans", species_row["names"]["en"],
                                  0.8, -1, "test-map")
        meta = metadata_for(recognition, species_row, sticker_row, "")
        self.assertEqual(meta["zh"], species_row["names"]["en"])
        self.assertEqual(meta["authorityYear"], "2025")
        self.assertIn("暂无资料", meta["sourceCredit"])

    def test_chinese_album_metadata(self):
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.81, 1, "test-map")
        species_row = {"authority": "(Linnaeus, 1766)",
                       "names": {"en": "Black-capped Chickadee", "zh-Hans": "黑顶山雀"}}
        html = r'''
        <p class="dims"><span><b>12厘米</b><small>体长</small></span><span><b>11克</b><small>体重</small></span></p>
        <p>黑顶山雀体长约12厘米，体重约11克。</p>
        <p class="best"><b>4月、10–12月记录最多</b> <i>·</i> 最常在美国、加拿大和圣皮埃尔和密克隆群岛</p>
        <div class="bar pk"><span style="height:100%"></span><em>4</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>10</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>11</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>12</em></div>
        <p class="note">eBird记录（经GBIF），截至2024-12-31。</p>
        <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
        '''
        meta = metadata_for(recognition, species_row, {"page": "https://birdalbum.com/birds/black-capped-chickadee/"}, html)
        self.assertEqual(meta["authorityYear"], "1766")
        self.assertEqual(meta["formatVersion"], 3)
        for field in ("en", "length", "mass", "months", "places", "recordCutoff",
                      "recordBasis", "capturedAt", "dataCredit"):
            self.assertNotIn(field, meta)
        self.assertIn("CC BY 4.0", meta["stickerCredit"])

    def test_record_stats_are_not_identity_cache_data(self):
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.81, 1, "test-map")
        html = r'''
        <p>黑顶山雀体长约12厘米，体重约11克。</p>
        <p class="best"><b>5月记录最多</b> <i>·</i> 最常在美国、加拿大</p>
        <div class="bar pk"><span style="height:100%"></span><em>5</em></div>
        <p class="note">eBird记录（经GBIF），截至2024-12-31。</p>
        '''
        meta = metadata_for(recognition, {}, {}, html)
        for field in ("en", "length", "mass", "months", "places", "recordCutoff",
                      "recordBasis", "capturedAt", "dataCredit"):
            self.assertNotIn(field, meta)

    def test_missing_data_and_unknown_species(self):
        recognition = Recognition("Unknown bird", "Unknown", 0.2, -1, "test-map")
        meta = metadata_for(recognition, {}, {}, "")
        for field in ("en", "length", "mass", "months", "places", "recordCutoff",
                      "recordBasis", "capturedAt", "dataCredit"):
            self.assertNotIn(field, meta)
        self.assertEqual(meta["authorityYear"], "暂无资料")
        self.assertEqual(meta["speciesIndex"], -1)
        mapping = load_map()
        self.assertEqual(lookup_species_index("not a species", mapping), -1)
        self.assertEqual(lookup_species_index("zosterops_simplex", mapping), 114)

    def test_download_retries_transient_error_and_reuses_cache(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b"complete-data"

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.CACHE_ROOT", Path(directory)), \
                    mock.patch("birdnet_bridge.urllib.request.urlopen",
                               side_effect=[urllib.error.URLError("SSL EOF"), FakeResponse()]) as fetch, \
                    mock.patch("birdnet_bridge.time.sleep"):
                data = _download("https://example.test/data", "data.bin")
                self.assertEqual(data, b"complete-data")
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(_download("https://example.test/data", "data.bin"), b"complete-data")
                self.assertEqual(fetch.call_count, 2)

    def test_rgb565_conversion(self):
        image = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP")
        pixels = rgb565_from_webp(buffer.getvalue())
        self.assertEqual(len(pixels), 100352)
        self.assertEqual(pixels[:2], b"\x00\xf8")

    def test_rgb565_transparent_pixels_use_requested_background(self):
        image = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", lossless=True)
        data = buffer.getvalue()
        expected = ((16 & 0xF8) << 8) | ((62 & 0xFC) << 3) | (82 >> 3)
        self.assertEqual(int.from_bytes(rgb565_from_webp(data)[:2], "little"), expected)
        background = (16, 62, 82)
        expected = ((16 & 0xF8) << 8) | ((62 & 0xFC) << 3) | (82 >> 3)
        pixels = rgb565_from_webp(data, background=background)
        self.assertEqual(int.from_bytes(pixels[:2], "little"), expected)

    def test_rgb565_half_transparent_pixel_blends_background(self):
        image = Image.new("RGBA", (1, 1), (255, 0, 0, 128))
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", lossless=True)
        pixels = rgb565_from_webp(buffer.getvalue(), background=(16, 62, 82))
        expected_red = round(255 * 128 / 255 + 16 * 127 / 255)
        expected_green = round(62 * 127 / 255)
        expected_blue = round(82 * 127 / 255)
        expected = ((expected_red >> 3) << 11) | ((expected_green >> 2) << 5) | (expected_blue >> 3)
        self.assertEqual(int.from_bytes(pixels[:2], "little"), expected)

    def test_wait_ack_processes_device_timing_logs(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.ABORT = ABORT
        host.LOG = LOG
        host.ACK = ACK
        host.NACK = NACK
        host._live_timing = mock.Mock()
        original_type = 20
        ack = Frame(ACK, 7, 0, 0, struct.pack("<BHIB", original_type, 3, 1200, 0))
        host.next_frame = mock.Mock(side_effect=[
            Frame(LOG, 0, 0, 0, b"detail: sliced render 1037 ms maxSlice=132 ms"),
            Frame(LOG, 0, 0, 0, b"detail: live playback start"),
            ack,
        ])
        self.assertEqual(host.wait_ack(7, original_type, 3, 1200, timeout=1), 0)
        self.assertEqual(host._live_timing.method_calls, [
            mock.call.mark("detail_render", render_ms=1037),
            mock.call.mark("playback_start"),
            mock.call.finish("playing", force=False),
        ])

    def test_host_announcement_identifies_audio_owner(self):
        for mode, expected in (("device", b"host-online"), ("dji", b"host-audio-external"),
                               ("mac", b"host-audio-external")):
            with self.subTest(mode=mode), mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": mode}, clear=True):
                self.assertEqual(host_online_payload(), expected)

    def test_mac_input_uses_macbook_microphone_by_name(self):
        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "mac"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run") as run:
            run.side_effect = lambda command, **_kwargs: (_ for _ in ()).throw(RuntimeError("stop"))
            with self.assertRaisesRegex(RuntimeError, "stop"):
                capture_external_pcm()
        command = run.call_args.args[0]
        self.assertIn(":MacBook Pro麦克风", command)
        self.assertNotIn(":Wireless Mic Rx", command)

    def test_dji_default_input_uses_wireless_mic_by_name(self):
        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run") as run:
            run.side_effect = lambda command, **_kwargs: (_ for _ in ()).throw(RuntimeError("stop"))
            with self.assertRaisesRegex(RuntimeError, "stop"):
                capture_external_pcm()
        command = run.call_args.args[0]
        self.assertIn(":Wireless Mic Rx", command)
        self.assertNotIn(":1", command)

    def test_structured_prediction_result(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zosterops simplex_Swinhoe's White-eye", 0.91),
                    ("Parus minor_Japanese Tit", 0.42),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Zosterops simplex")
        self.assertEqual(result.english_name, "Swinhoe's White-eye")
        self.assertAlmostEqual(result.confidence, 0.91, places=5)
        self.assertEqual(result.species_index, 114)
        self.assertEqual(result.map_version, load_map()["mapVersion"])

    def test_supported_species_outranks_non_bird_and_unsupported(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Human vocal_Human vocal", 0.99),
                    ("Engine_Engine", 0.95),
                    ("Pica pica_Eurasian Magpie", 0.82),
                    ("Unknown bird_Unknown", 0.75),
                    ("Zosterops simplex_Swinhoe's White-eye", 0.70),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Pica pica")
        self.assertEqual(result.species_index, 241)
        self.assertAlmostEqual(result.confidence, 0.82, places=5)
        self.assertEqual(len(result.candidates), 5)
        self.assertEqual(result.candidates[0]["scientific_name"], "Human vocal")
        self.assertEqual(result.candidates[0]["species_index"], -1)

    def test_sticker_backed_bird_is_not_replaced_by_low_confidence_species(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Streptopelia chinensis_Spotted Dove", 0.7189481854438782),
                    ("Cygnus columbianus_Tundra Swan", 0.01913130097091198),
                    ("Streptopelia decaocto_Eurasian Collared-Dove", 0.01905978098511696),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Streptopelia chinensis")
        self.assertEqual(result.english_name, "Spotted Dove")
        self.assertEqual(result.species_index, -1)
        self.assertAlmostEqual(result.confidence, 0.718948, places=5)

    def test_close_candidates_prefer_china_distribution(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zenaida asiatica_White-winged Dove", 0.7330207824707031),
                    ("Streptopelia chinensis_Spotted Dove", 0.7233171463012695),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Streptopelia chinensis")
        self.assertAlmostEqual(result.confidence, 0.723317, places=5)

    def test_distant_candidates_keep_highest_confidence(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zenaida asiatica_White-winged Dove", 0.80),
                    ("Streptopelia chinensis_Spotted Dove", 0.70),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Zenaida asiatica")
        self.assertAlmostEqual(result.confidence, 0.80, places=5)

    def test_bird_without_complete_sticker_data_is_not_selected(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Unknown bird_Unknown", 0.85),
                    ("Pica pica_Eurasian Magpie", 0.82),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Pica pica")
        self.assertEqual(result.species_index, 241)

    def test_unsupported_predictions_fall_back_to_first(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Human vocal_Human vocal", 0.99),
                    ("Engine_Engine", 0.80),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Human vocal")
        self.assertEqual(result.species_index, -1)
        self.assertAlmostEqual(result.confidence, 0.99, places=5)
        self.assertEqual(len(result.candidates), 2)

    def test_recognize_pcm_requests_five_candidates(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Pica pica_Eurasian Magpie", 0.82),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        class FakeModel:
            def __init__(self):
                self.top_k = None

            def predict(self, _path, top_k, n_workers, default_confidence_threshold):
                self.top_k = top_k
                self.n_workers = n_workers
                self.threshold = default_confidence_threshold
                return FakePredictions()

        model = FakeModel()
        with mock.patch("birdnet_bridge.MODEL", model):
            recognize_pcm(bytes(PCM_BYTES))
        self.assertEqual(model.top_k, 5)
        self.assertEqual(model.n_workers, 1)
        self.assertEqual(model.threshold, 0.0)

    def test_empty_prediction_result(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([], dtype=[("species_name", object), ("confidence", np.float32)])

        with self.assertRaisesRegex(RuntimeError, "no predictions"):
            recognition_from_predictions(FakePredictions())


class DiagnosticsTests(unittest.TestCase):
    def recognition(self):
        candidates = [
            {"scientific_name": f"Candidate {index}", "english_name": f"Bird {index}",
             "confidence": 0.9 - index * 0.1, "species_index": -1}
            for index in range(5)
        ]
        return Recognition("Pica pica", "Eurasian Magpie", 0.82, 241, "test-map", candidates)

    def test_long_recording_selects_best_overlapping_window(self):
        results = [
            Recognition("Alpha one", "One", 0.20, 1, "test-map"),
            Recognition("Beta two", "Two", 0.90, 2, "test-map"),
            Recognition("Gamma three", "Three", 0.40, 3, "test-map"),
        ]
        with mock.patch("birdnet_bridge.recognize_pcm", side_effect=results) as recognize:
            best = recognize_long_pcm(bytes(PCM_BYTES * 2))
        self.assertEqual(best.scientific_name, "Beta two")
        self.assertEqual(recognize.call_count, 3)

    def test_long_recording_rejects_short_audio(self):
        with self.assertRaisesRegex(RuntimeError, "shorter than 3 seconds"):
            recognize_long_pcm(bytes(PCM_BYTES - 2))

    def test_board_input_does_not_require_dji_or_send_capture_error(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.send_result = mock.Mock()
        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "device"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.Popen") as popen:
            host.start_manual_capture()
        host.send_result.assert_not_called()
        popen.assert_not_called()

    def test_mac_manual_capture_uses_macbook_microphone(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.cancel_manual_capture = mock.Mock()
        temporary = mock.MagicMock()
        temporary.__enter__.return_value.name = "mac-manual.wav"
        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "mac"}, clear=True), \
                mock.patch("birdnet_bridge.tempfile.NamedTemporaryFile", return_value=temporary), \
                mock.patch("birdnet_bridge.subprocess.Popen") as popen:
            host.start_manual_capture()
        command = popen.call_args.args[0]
        self.assertIn(":MacBook Pro麦克风", command)
        self.assertNotIn(":Wireless Mic Rx", command)

    def test_external_inputs_ignore_board_pcm_to_avoid_duplicate_recognition(self):
        for mode in ("dji", "mac"):
            with self.subTest(mode=mode):
                host = SerialBirdnetHost.__new__(SerialBirdnetHost)
                pcm = bytes(range(256)) * 10
                host.rec_transaction = 7
                host.rec_size = len(pcm)
                host.rec_expected_sequence = 1
                host.pcm = bytearray(pcm)
                host.send_ack = mock.Mock()
                host.process_recording = mock.Mock()
                frame = Frame(REC_END, 7, 1, 0, struct.pack("<I", zlib.crc32(pcm) & 0xFFFFFFFF))
                with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": mode}, clear=True):
                    host.handle_rec_end(frame)
                host.process_recording.assert_not_called()
                self.assertIsNone(host.rec_transaction)

    def test_board_rec_end_processes_uploaded_pcm(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        pcm = bytes(range(256)) * 10
        host.rec_transaction = 7
        host.rec_size = len(pcm)
        host.rec_expected_sequence = 1
        host.pcm = bytearray(pcm)
        host.send_ack = mock.Mock()
        host.process_recording = mock.Mock()
        frame = Frame(REC_END, 7, 1, 0, struct.pack("<I", zlib.crc32(pcm) & 0xFFFFFFFF))
        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "device"}, clear=True):
            host.handle_rec_end(frame)
        host.process_recording.assert_called_once_with(pcm)

    def test_udp_keepalive_disconnect_waits_for_reconnect(self):
        class OfflineSocket:
            generation = 1

            def write(self, _data):
                raise RuntimeError("UDP bridge not connected")

            def read(self, _length):
                return b""

        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.transport = "udp"
        host.serial = OfflineSocket()
        host.LOG = LOG
        host.pack_frame = pack_frame
        host._wifi_generation = None
        host._last_udp_announce = 0
        host.queue = []
        host.reader = FrameReader()
        self.assertIsNone(host.next_frame(timeout=0.001))
        self.assertGreater(host._last_udp_announce, 0)

    def test_udp_periodic_keepalive_disconnect_waits_for_reconnect(self):
        class OfflineSocket:
            generation = 1

            def write(self, _data):
                raise RuntimeError("UDP bridge not connected")

            def read(self, _length):
                return b""

        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.transport = "udp"
        host.serial = OfflineSocket()
        host.LOG = LOG
        host.pack_frame = pack_frame
        host._wifi_generation = 1
        host._last_udp_announce = 0
        host.queue = []
        host.reader = FrameReader()
        self.assertIsNone(host.next_frame(timeout=0.001))
        self.assertGreater(host._last_udp_announce, 0)

    def test_manual_log_dispatches_capture_commands(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.start_manual_capture = mock.Mock()
        host.stop_manual_capture = mock.Mock()
        host.cancel_manual_capture = mock.Mock()
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record begin"))
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record end"))
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record cancel"))
        host.start_manual_capture.assert_called_once()
        host.stop_manual_capture.assert_called_once()
        host.cancel_manual_capture.assert_called_once()

    def test_reliable_manual_log_is_acknowledged_before_dispatch(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.ACK = ACK
        host.pack_ack = pack_ack
        host.serial = mock.Mock()
        host.start_manual_capture = mock.Mock()
        frame = Frame(LOG, 73, 0, 1, b"app: manual record begin")
        host.handle_device_log(frame)
        response = FrameReader().feed(host.serial.write.call_args.args[0])
        self.assertEqual(len(response), 1)
        self.assertEqual(response[0].type, ACK)
        self.assertEqual(response[0].transaction, 73)
        self.assertEqual(response[0].payload, struct.pack("<BHIB", LOG, 0, 0, 0))
        host.start_manual_capture.assert_called_once()

    def test_retried_manual_log_does_not_restart_capture(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.ACK = ACK
        host.pack_ack = pack_ack
        host.serial = mock.Mock()
        host.start_manual_capture = mock.Mock()
        frame = Frame(LOG, 74, 0, 1, b"app: manual record begin")
        host.handle_device_log(frame)
        host.handle_device_log(frame)
        host.start_manual_capture.assert_called_once()
        self.assertEqual(host.serial.write.call_count, 2)

    def test_manual_stop_without_start_reports_error_instead_of_waiting(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.manual_process = None
        host.manual_path = None
        host.send_result = mock.Mock()
        host._timing_finish = mock.Mock()
        host.stop_manual_capture()
        host.send_result.assert_called_once()
        recognition, cache_status = host.send_result.call_args.args
        self.assertEqual((recognition.scientific_name, recognition.confidence, cache_status),
                         ("Capture error", 0.0, 1))
        host._timing_finish.assert_called_once_with("capture_error", force=True)

    def test_stop_manual_capture_delivers_full_recording(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        process = mock.Mock()
        process.communicate.return_value = (b"", b"")
        host.manual_process = process
        host.deliver_recording = mock.Mock()
        pcm = bytes(PCM_BYTES * 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manual.wav"
            path.write_bytes(b"wav")
            host.manual_path = path
            with mock.patch("birdnet_bridge.read_wav_mono", return_value=pcm), \
                    mock.patch("birdnet_bridge.recognize_long_pcm", return_value=recognition):
                host.stop_manual_capture()
            self.assertFalse(path.exists())
        process.communicate.assert_called_once_with(b"q", timeout=15)
        host.deliver_recording.assert_called_once_with(pcm, recognition)
        self.assertIsNone(host.manual_process)
        self.assertIsNone(host.manual_path)

    def test_stop_timeout_kills_process_then_delivers_recording(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        process = mock.Mock()
        process.communicate.side_effect = subprocess.TimeoutExpired("ffmpeg", 15)
        host.manual_process = process
        host.deliver_recording = mock.Mock()
        pcm = bytes(PCM_BYTES * 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manual.wav"
            path.write_bytes(b"wav")
            host.manual_path = path
            with mock.patch("birdnet_bridge.read_wav_mono", return_value=pcm), \
                    mock.patch("birdnet_bridge.recognize_long_pcm", return_value=recognition):
                host.stop_manual_capture()
            self.assertFalse(path.exists())
        process.kill.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        host.deliver_recording.assert_called_once_with(pcm, recognition)

    def test_default_input_does_not_call_ffmpeg(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run") as run:
            self.assertIsNone(capture_external_pcm())
            run.assert_not_called()

    def test_dji_capture_reads_three_seconds(self):
        def fake_run(command, **_kwargs):
            output = Path(command[-1])
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(48000)
                wav.writeframes(bytes(range(256)) * 1500)
            return object()

        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji",
                                          "PERCH_AVFOUNDATION_DEVICE": ":0"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run", side_effect=fake_run) as run:
            pcm = capture_external_pcm()
        self.assertEqual(len(pcm), PCM_BYTES)
        self.assertEqual(pcm, (bytes(range(256)) * 1500)[:PCM_BYTES])
        command = run.call_args.args[0]
        self.assertIn("avfoundation", command)
        self.assertIn(":0", command)
        self.assertIn("4", command)

    def test_dji_capture_rejects_short_audio(self):
        def fake_run(command, **_kwargs):
            output = Path(command[-1])
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(48000)
                wav.writeframes(bytes(48000 * 2))
            return object()

        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "shorter than 3 seconds"):
                capture_external_pcm()

    def test_process_recording_uses_dji_pcm(self):
        recognition = self.recognition()
        external = bytes(PCM_BYTES)
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.prepare_v12 = mock.Mock(return_value=(1, ""))
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.capture_external_pcm", return_value=external), \
                    mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition) as recognize, \
                    mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji",
                                                  "PERCH_DIAGNOSTICS_DIR": directory}, clear=True):
                host.process_recording(bytes([0xFF]) * PCM_BYTES)
            recognize.assert_called_once_with(external)

    def test_process_recording_saves_wav_and_five_candidates(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.prepare_v12 = mock.Mock(return_value=(1, ""))
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition), \
                    mock.patch.dict(os.environ, {"PERCH_DIAGNOSTICS_DIR": directory}):
                host.process_recording(bytes(PCM_BYTES))
            wavs = list(Path(directory).glob("*.wav"))
            jsons = list(Path(directory).glob("*.json"))
            self.assertEqual(len(wavs), 1)
            self.assertEqual(len(jsons), 1)
            with wave.open(str(wavs[0]), "rb") as wav:
                self.assertEqual(wav.getframerate(), 48000)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getnframes(), 48000 * 3)
            payload = json.loads(jsons[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["recording"], wavs[0].name)
            self.assertEqual(payload["selected"]["scientific_name"], "Pica pica")
            self.assertNotIn("candidates", payload["selected"])
            self.assertEqual(len(payload["candidates"]), 5)
        host.send_result.assert_called_once()

    def test_supported_species_above_sixty_percent_prepares_result(self):
        recognition = Recognition("Pica pica", "Eurasian Magpie", 0.605296, 241, "test-map")
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.prepare_live = mock.Mock(return_value=(0, "0123456789abcdef"))
        host.send_result = mock.Mock()
        host.stream_live_narration = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition), \
                    mock.patch.dict(os.environ, {"PERCH_DIAGNOSTICS_DIR": directory}):
                host.process_recording(bytes(PCM_BYTES))
        host.query_cache.assert_called_once_with(recognition)
        host.prepare_live.assert_called_once()
        host.stream_live_narration.assert_called_once_with()
        host.send_result.assert_called_once_with(
            recognition, 0, 0, "0123456789abcdef")

    def test_below_sixty_percent_does_not_prepare_detail(self):
        recognition = Recognition("Pica pica", "Eurasian Magpie", 0.599999, 241, "test-map")
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock()
        host.prepare_live = mock.Mock()
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition), \
                    mock.patch.dict(os.environ, {"PERCH_DIAGNOSTICS_DIR": directory}):
                host.process_recording(bytes(PCM_BYTES))
        host.query_cache.assert_not_called()
        host.prepare_live.assert_not_called()
        host.send_result.assert_called_once_with(recognition, 1, 1, "")

    def test_failed_recognition_still_saves_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            wav_path, json_path = save_recording_diagnostics(bytes(PCM_BYTES), None, Path(directory))
            self.assertTrue(wav_path.exists())
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIsNone(payload["selected"])
            self.assertEqual(payload["candidates"], [])


class SpeciesResourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.species = _json_resource(SPECIES_URL, "species.json")
        cls.stickers = _json_resource(STICKERS_URL, "stickers.json")

    def test_exact_scientific_match(self):
        species, sticker = resolve_species_resources("Zosterops simplex", self.species, self.stickers)
        self.assertEqual(species["scientificName"], "Zosterops simplex")
        self.assertTrue(sticker["file"])

    def test_unique_english_match(self):
        species, sticker = resolve_species_resources("troglodytes troglodytes", self.species, self.stickers)
        self.assertEqual(species["scientificName"], "Nannus troglodytes")
        self.assertTrue(sticker["file"])

    def test_verified_aliases(self):
        aliases = {
            "parus minor": "Parus cinereus",
            "pachycephala fulvotincta": "Pachycephala calliope",
            "porphyrio poliocephalus": "Porphyrio porphyrio",
            "chrysococcyx lucidus": "Chalcites lucidus",
            "colluricincla rufogaster": "Colluricincla megarhyncha",
            "cercotrichas coryphoeus": "Tychaedon coryphoeus",
            "pachycephala fuliginosa": "Pachycephala pectoralis",
            "habia cristata": "Driophlox cristata",
            "mirafra affinis": "Plocealauda affinis",
            "bubulcus ibis": "Ardea ibis",
            "lanius melanoleucus": "Urolestes melanoleucus",
            "apus nipalensis": "Apus affinis",
            "cercotrichas signata": "Tychaedon signata",
            "corvus cornix": "Corvus corone",
            "porphyrio melanotus": "Porphyrio porphyrio",
            "cecropis striolata": "Cecropis daurica",
            "streptopelia chinensis": "Spilopelia chinensis",
        }
        self.assertEqual(len(aliases), 17)
        for original, canonical in aliases.items():
            with self.subTest(original=original):
                species, sticker = resolve_species_resources(original, self.species, self.stickers)
                self.assertEqual(species["scientificName"], canonical)
                self.assertTrue(sticker["file"])

    def test_unknown_and_multiple_english_matches_are_rejected(self):
        with self.assertRaises(ValueError):
            resolve_species_resources("not a bird", self.species, self.stickers)
        species = {"species": [
            {"scientificName": "Alpha one", "names": {"en": "Same bird"}},
            {"scientificName": "Beta two", "names": {"en": "Same bird"}},
        ]}
        stickers = {"stickers": []}
        with self.assertRaises(ValueError):
            resolve_species_resources("fake species", species, stickers)

    def test_local_chinese_name_and_canonical_metadata(self):
        species, sticker = resolve_species_resources("camaroptera brachyura", self.species, self.stickers)
        recognition = Recognition("Camaroptera brachyura", "Bleating Camaroptera", 0.9, 1576, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["zh"], "绿背拱翅莺")
        self.assertEqual(meta["speciesIndex"], 1576)
        species, sticker = resolve_species_resources("parus minor", self.species, self.stickers)
        recognition = Recognition("Parus minor", "Japanese great tit", 0.9, 0, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["scientific"], "Parus cinereus")
        self.assertEqual(meta["matchScientific"], "Parus minor")
        self.assertEqual(meta["speciesIndex"], 0)

    def test_spotted_dove_complete_metadata_allows_no_synthesis(self):
        species, sticker = resolve_species_resources("streptopelia chinensis", self.species, self.stickers)
        recognition = Recognition("Streptopelia chinensis", "Spotted Dove", 0.718948, -1, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["zh"], "珠颈斑鸠")
        self.assertEqual(meta["scientific"], "Spilopelia chinensis")
        self.assertEqual(meta["matchScientific"], "Streptopelia chinensis")
        self.assertEqual(meta["speciesIndex"], -1)
        validate_complete_metadata(meta, bytes(RGB565_BYTES))

    def test_complete_metadata_validation(self):
        species, sticker = resolve_species_resources("Zosterops simplex", self.species, self.stickers)
        recognition = Recognition("Zosterops simplex", "Swinhoe's White-eye", 0.91, 114, "test-map")
        valid = metadata_for(recognition, species, sticker, ALBUM_HTML)
        validate_complete_metadata(valid, bytes(RGB565_BYTES))
        for field, value in (("zh", ""), ("scientific", ""), ("authority", ""),
                             ("authorityYear", ""), ("speciesIndex", -2)):
            with self.subTest(field=field):
                invalid = dict(valid)
                invalid[field] = value
                with self.assertRaises(ValueError):
                    validate_complete_metadata(invalid, bytes(RGB565_BYTES))
        with self.assertRaises(ValueError):
            validate_complete_metadata(valid, b"")


if __name__ == "__main__":
    unittest.main()
