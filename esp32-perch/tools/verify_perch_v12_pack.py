#!/usr/bin/env python3
import copy
import io
from pathlib import Path
import struct
import sys
import tempfile
import wave

import numpy as np
from PIL import Image

from perch_v12_pack import (
    build_live_detail_payload,
    build_v12_pack,
    validate_v12_package,
    validate_v12_root,
    v12_recipe_version,
)

failures = []
TOWER = "大杜鹃号，杭州塔台。联络建立。你的参考航线为西伯利亚至印度及东南亚，杭州为联络经停。请报告当前区域与飞行状态，保持频道畅通。"


def require(condition, message):
    if not condition:
        failures.append(message)


def run(name, check):
    try:
        check()
        print(f"PASS: {name}")
    except Exception as error:
        failures.append(f"{name}: {error}")


def expect_error(action, fragment):
    try:
        action()
    except Exception as error:
        require(fragment in str(error), f"expected {fragment!r} in {error!r}")
        return
    raise AssertionError("expected an exception")


def reference():
    return {
        "profile": {
            "slogan": "春天信使",
            "bodyText": "体长32–34cm，体重100–120g，翼展约55cm",
            "status": "LC",
            "diet": "主要捕食昆虫，也吃少量植物种子。",
            "habitat": "阔叶林、林缘、农田和山地灌木环境。",
            "identification": "灰色上体，下腹带斑纹，鸣声为重复的布谷声。",
            "threats": "栖息地变化与农药使用可能影响食物资源。",
        },
        "route": {
            "origin": {"label": "西伯利亚", "latitude": 60.0, "longitude": 100.0},
            "destination": {"label": "印度及东南亚", "latitude": 22.0, "longitude": 95.0},
            "stopovers": [
                {"label": "蒙古高原", "latitude": 47.0, "longitude": 105.0},
                {"label": "华中地区", "latitude": 30.0, "longitude": 112.0},
            ],
            "towerIndex": 1,
            "migrationWindow": "4–8月",
            "distanceText": "约2500km",
            "seasonalStatus": "南迁中",
            "movement": "migrant",
        },
        "tower": {"label": "杭州", "latitude": 30.2741, "longitude": 120.1551},
        "narration": TOWER,
    }


def recipe():
    return {
        "formatVersion": 2,
        "structureVersion": "migration-tower-1",
        "mapVersion": "map-test",
        "generatedAt": "2026-12-05",
        "dataSnapshot": "snapshot-test",
        "narrationModel": "MiniCPM5-15B-A2.5B",
        "voiceModel": "VoxCPM2",
        "generatorVersion": "10",
        "voiceReferenceSha256": "a" * 64,
        "voiceReferenceTextSha256": "b" * 64,
        "lyrebirdDir": "/private/not-written",
        "worldCrc": 0x12345678,
    }


def narration_pcm():
    return (np.sin(np.arange(48000, dtype=np.float32) * 0.02) * 5000).astype("<i2").tobytes()


def dependencies(root):
    sticker = root / "source-sticker.rgb565"
    sticker.write_bytes(bytes(range(256)) * 392)
    image = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="WEBP", lossless=True)
    return {"make_cache": lambda _name: {
        "sticker": sticker,
        "stickerWebp": buffer.getvalue(),
        "metadata": {
            "zh": "大杜鹃", "scientific": "Cuculus canorus",
            "matchScientific": "Cuculus canorus",
        },
    }}


def build(output, root, current_recipe=None):
    return build_v12_pack("Cuculus_canorus", reference(), narration_pcm(), output,
                          current_recipe or recipe(), dependencies=dependencies(root))


def test_full_package_and_cache():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        output = root / "birds"
        first = build(output, root)
        expected_background = ((16 & 0xF8) << 8) | ((62 & 0xFC) << 3) | (82 >> 3)
        actual_background = struct.unpack_from("<H", (first.directory / "sticker.rgb565").read_bytes())[0]
        require(actual_background == expected_background,
                f"transparent sticker pixel must match detail header: {actual_background:04x}")
        require(first.record_count == 5, f"expected five route nodes, got {first.record_count}")
        for name in ("sticker.rgb565", "map.bin", "profile.txt", "narration.wav", "package.txt"):
            require((first.directory / name).is_file(), f"missing {name}")
        require(not (first.directory / "monthly.bin").exists(), "monthly.bin must not be generated")
        map_data = (first.directory / "map.bin").read_bytes()
        require(map_data[:4] == b"PRTE", map_data[:4])
        require(struct.unpack_from("<I", map_data, 8)[0] == 5, "PRTE must contain five route nodes")
        roles = [struct.unpack_from("<HHBBH", map_data, 12 + index * 8)[3] for index in range(5)]
        require(roles == [1, 2, 3, 2, 4], roles)
        text = (first.directory / "profile.txt").read_text(encoding="utf-8")
        require("status=LC" in text and "origin=西伯利亚" in text and "destination=印度及东南亚" in text, text)
        require("months=4–8月" in text and "migrationWindow=4–8月" in text, text)
        require("tower=杭州" in text and "towerIndex=1" in text, text)
        require("distanceText=约2500km" in text and "seasonalStatus=南迁中" in text, text)
        require("recordBasis=AI参考，非观测轨迹" in text, text)
        require(f"narration={TOWER}" in text, "MiniCPM tower narration must be preserved verbatim")
        require("为你介绍大杜鹃" not in text, "legacy science narration template returned")
        with wave.open(str(first.directory / "narration.wav"), "rb") as handle:
            require(handle.getframerate() == 22050, handle.getframerate())
            require(handle.getnchannels() == 1, handle.getnchannels())
            require(handle.getsampwidth() == 2, handle.getsampwidth())
            require(handle.getnframes() == 22050, handle.getnframes())
        require((first.directory / "narration.wav").stat().st_size == 44 + 22050 * 2,
                "mono narration must be half the stereo PCM size")
        root_text = first.root_pointer.read_text(encoding="utf-8")
        require("formatVersion=2" in root_text, root_text)
        require(validate_v12_root(first.root_pointer.parent) == first.recipe_version, "root validation")
        manifest = (first.directory / "package.txt").read_text(encoding="utf-8")
        for token in ("dataSource=MiniCPM5-15B-A2.5B", "recordCount=5",
                      "structureVersion=migration-tower-1", "generatedAt=2026-12-05", "generatorVersion=10"):
            require(token in manifest, f"manifest lacks {token}")
        for forbidden in ("gbif", "taxonKey", "latestEventDate", "datasetKeys", "recordLicenses",
                          "monthly", "scanVideo", "inferVideo", "lyrebirdRevision"):
            require(forbidden not in manifest, f"observation/video metadata remains: {forbidden}")

        second = build(output, root)
        require(second.recipe_version == first.recipe_version, "same recipe should reuse package")
        third = build(output, root, dict(recipe(), generatedAt="2026-12-06"))
        require(third.recipe_version == first.recipe_version,
                "generation date must not invalidate an otherwise identical package")
        fourth = build(output, root, dict(recipe(), voiceReferenceTextSha256="c" * 64))
        require(fourth.recipe_version != first.recipe_version,
                "reference transcript hash must affect package version")
        require(first.directory.is_dir() and third.directory.is_dir(), "old package must remain")
        require("/private/" not in root_text and "/private/" not in third.root_pointer.read_text(encoding="utf-8"),
                "private path leaked into root")


def test_invalid_inputs():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        expect_error(lambda: build_v12_pack("Cuculus_canorus", {}, narration_pcm(), root,
                                            recipe(), dependencies=dependencies(root)), "missing")
        bad_audio = reference()
        expect_error(lambda: build_v12_pack("Cuculus_canorus", bad_audio, b"", root / "birds",
                                            recipe(), dependencies=dependencies(root)), "narration")
        bad_coordinates = reference()
        bad_coordinates["route"]["origin"]["latitude"] = 91
        expect_error(lambda: build_v12_pack("Cuculus_canorus", bad_coordinates, narration_pcm(),
                                            root / "birds", recipe(), dependencies=dependencies(root)), "latitude")
        result = build(root / "birds", root)
        map_path = result.directory / "map.bin"
        original = map_path.read_bytes()
        map_path.write_bytes(original[:-1])
        expect_error(lambda: validate_v12_package(result.directory), "map")
        map_path.write_bytes(original)
        (result.directory / "narration.wav").write_bytes(b"bad")
        expect_error(lambda: validate_v12_package(result.directory), "narration")


def test_root_recovery_and_shared_identity():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        output = root / "birds"
        first = build(output, root)
        second = build(output, root, dict(recipe(), voiceReferenceTextSha256="c" * 64))
        require(second.recipe_version != first.recipe_version, "fixture needs two recipes")
        third = build(output, root)
        require(validate_v12_root(third.root_pointer.parent) == first.recipe_version,
                "A→B→A must restore root A")
        third.root_pointer.unlink()
        fourth = build(output, root)
        require(fourth.root_pointer.is_file(), "missing root must be rebuilt")
        fourth.root_pointer.write_text("broken=true\n", encoding="utf-8")
        fifth = build(output, root)
        require(validate_v12_root(fifth.root_pointer.parent) == first.recipe_version,
                "corrupt root must be rebuilt from a valid package")
        shared = dict(recipe(), worldCrc=0x87654321, worldSha256="b" * 64,
                      clickSoundCrc=3, clickSoundSha256="e" * 64)
        require(v12_recipe_version(shared) == v12_recipe_version(recipe()),
                "shared world/click must not invalidate the bird's static recipe")
        changed_structure = dict(recipe(), structureVersion="gbif-records-1")
        require(v12_recipe_version(changed_structure) != v12_recipe_version(recipe()),
                "legacy GBIF structure must not hit the AI cache")
        changed_date = dict(recipe(), generatedAt="2026-12-06")
        require(v12_recipe_version(changed_date) == v12_recipe_version(recipe()),
                "generation date must not affect the persistent cache recipe")


def test_reference_is_validated_and_not_mutated():
    source = reference()
    original = copy.deepcopy(source)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        result = build_v12_pack("Cuculus_canorus", source, narration_pcm(), root / "birds",
                                recipe(), dependencies=dependencies(root))
        require(source == original, "caller-owned AI reference must not be mutated")
        manifest = (result.directory / "package.txt").read_text(encoding="utf-8")
        require("recordCount=5" in manifest, "recordCount must mean route nodes, not observations")


def test_live_detail_payload_layout():
    session = "0123456789abcdef"
    payload = build_live_detail_payload(reference(), session)
    require(len(payload) < 8192, "LIVE_DETAIL must fit one bounded frame")
    require(payload[:16] == session.encode("ascii"), "session prefix mismatch")
    count, map_size, profile_size, rate, channels, bits, reserved = struct.unpack_from("<IHHIBBH", payload, 16)
    require(count == 5, f"expected five route nodes, got {count}")
    require(rate == 22050 and channels == 1 and bits == 16 and reserved == 0,
            "live audio format must be 22050 Hz mono 16-bit")
    require(len(payload) == 32 + map_size + profile_size, "LIVE_DETAIL lengths do not match payload")
    map_data = payload[32:32 + map_size]
    profile = payload[32 + map_size:].decode("utf-8")
    require("distanceText=约2500km" not in profile,
            "live distance must be computed from route coordinates instead of copying a model guess")
    require("distanceText=约" in profile and "公里" in profile, profile)
    require(map_data[:4] == b"PRTE", "live map must remain PRTE")
    require(struct.unpack_from("<I", map_data, 8)[0] == count, "map/node count mismatch")
    for token in ("origin=西伯利亚", "destination=印度及东南亚", "tower=杭州", "narration=",
                  "departureDate=", "仿真", "recordBasis=AI参考，非观测轨迹"):
        require(token in profile, f"live profile lacks {token}")
    require(v12_recipe_version(dict(recipe(), sessionNonce="a" * 16)) !=
            v12_recipe_version(dict(recipe(), sessionNonce="b" * 16)),
            "sessionNonce must force a new live detail")


def main():
    run("LIVE_DETAIL payload and unique session", test_live_detail_payload_layout)
    run("full AI map/tower package and cache lifecycle", test_full_package_and_cache)
    run("invalid AI package inputs", test_invalid_inputs)
    run("root recovery and shared media identity", test_root_recovery_and_shared_identity)
    run("AI reference validation and immutability", test_reference_is_validated_and_not_mutated)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("V1.2 AI map/tower package checks passed")


if __name__ == "__main__":
    main()
