#!/usr/bin/env python3
import struct
import tempfile
from pathlib import Path
import wave

import numpy as np

from bird_detail_pack import (
    build_detail_pack,
    pcm_envelope,
    recipe_version,
    recording_version,
    shared_world_fields,
    validate_call_package,
    validate_root_pointer,
    validate_static_package,
)

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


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


def base_recipe():
    return {
        "formatVersion": 1,
        "mapVersion": "map-test",
        "dataSnapshot": "snapshot-test",
        "narrationModel": "MiniCPM5-15B-A2.5B",
        "voiceModel": "VoxCPM2",
        "lyrebirdRevision": "37fa8b1bad4b6012013182fa1f78ac3288aa1a77",
        "generatorVersion": "1",
        "voiceReferenceSha256": "a" * 64,
        "lyrebirdDir": "/private/should-not-be-written",
    }


def metadata():
    return {
        "zh": "灰腰凤头雨燕",
        "scientific": "Hemiprocne longipennis",
        "authority": "Rafinesque, 1802",
        "length": "暂无资料",
        "mass": "约43克",
        "months": "3月、7月记录最多（北半球）",
        "places": "马来西亚、泰国、新加坡记录较多",
        "recordBasis": "记录多不代表鸟更多",
        "recordCutoff": "2024-12-31",
        "mapVersion": "map-test",
    }


def test_versions_and_envelope():
    first = base_recipe()
    require(recipe_version(first) == recipe_version(dict(first)), "recipe is not stable")
    require(recipe_version(first) != recipe_version(dict(first, voiceModel="other")), "voice model not in recipe")
    require(recipe_version(first) != recipe_version(dict(first, narrationModel="other")), "narration model not in recipe")
    require(recording_version(b"one") == recording_version(b"one"), "recording hash is not stable")
    require(recording_version(b"one") != recording_version(b"two"), "recording hash must change")
    require(len(recording_version(b"one")) == 16, "recording version length")
    samples = np.ones(960, dtype=np.float32)
    buckets = pcm_envelope(samples, 96)
    require(len(buckets) == 96 and buckets.dtype == np.uint16, "envelope shape/dtype")
    require(np.all(buckets == 65535), f"unit RMS should be full scale: {buckets[:4]}")
    require(pcm_envelope(np.zeros(960, dtype=np.float32)).max() == 0, "silent envelope should be zero")
    expect_error(lambda: pcm_envelope(np.array([]), 96), "empty")


def fake_dependencies(sticker, voice_seconds=2.0, call_seconds=1.0):
    calls = {"cache": 0, "synth": 0, "narrate": 0, "voice": 0}

    def make_cache(name):
        calls["cache"] += 1
        return {
            "metadata": metadata(),
            "sticker": sticker,
            "albumHtml": (ROOT / "tools/fixtures/grey-rumped-treeswift-map.html").read_text(encoding="utf-8"),
        }

    def resynthesize(pcm, name):
        calls["synth"] += 1
        samples = np.sin(np.arange(int(48000 * call_seconds), dtype=np.float32) * 0.03) * 0.2
        return type("Synth", (), {
            "samples": samples,
            "sample_rate": 48000,
            "syllable_count": 2,
            "median_cosine": 0.7,
            "median_f0_error_percent": 5.0,
            "parameters": [],
        })()

    def narrate(data):
        calls["narrate"] += 1
        return {"narration": "灰腰凤头雨燕常出现在森林和林缘。", "captions": ["灰腰凤头雨燕", "森林和林缘"]}

    def synthesize(text, reference):
        calls["voice"] += 1
        count = int(48000 * voice_seconds)
        return (np.sin(np.arange(count, dtype=np.float32) * 0.02) * 5000).astype("<i2").tobytes()

    return calls, {
        "make_cache": make_cache,
        "resynthesize": resynthesize,
        "narrate": narrate,
        "synthesize": synthesize,
    }


def check_wav(path, expected_frames):
    with wave.open(str(path), "rb") as handle:
        require(handle.getframerate() == 22050, f"{path.name} sample rate")
        require(handle.getnchannels() == 2, f"{path.name} channels")
        require(handle.getsampwidth() == 2, f"{path.name} width")
        require(handle.getnframes() == expected_frames, f"{path.name} frames")
        pcm = handle.readframes(expected_frames)
    values = np.frombuffer(pcm, dtype="<i2")
    require(np.max(np.abs(values.astype(np.int32))) <= int(0.95 * 32767) + 1, f"{path.name} clipping")
    require(np.any(values != 0), f"{path.name} is silent")


def test_static_and_recording_lifecycle():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        sticker = root / "source-sticker.rgb565"
        sticker.write_bytes(bytes(range(256)) * 392)
        reference = root / "voice.wav"
        reference.write_bytes(b"authorized reference")
        output = root / "device"
        calls, dependencies = fake_dependencies(sticker)
        pcm1 = b"\0\0" * 48000
        first = build_detail_pack(
            "Hemiprocne_longipennis", pcm1,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies)
        require(first.static_generated and first.call_generated, "first build must generate both")
        require(calls == {"cache": 1, "synth": 1, "narrate": 1, "voice": 1}, calls)
        for name in ("sticker.rgb565", "map.bin", "narration.wav", "package.txt"):
            require((first.directory / name).is_file(), f"missing static {name}")
        for name in ("call.wav", "call-visual.bin", "call.txt"):
            require((first.call_directory / name).is_file(), f"missing call {name}")
        for obsolete in ("timeline.bin", "background.rgb565", "intro.wav"):
            require(not (first.directory / obsolete).exists(), f"obsolete {obsolete} generated")
        require((first.directory / "map.bin").stat().st_size == 12 + 43 * 8, "map must contain 43 points")
        require((first.call_directory / "call-visual.bin").stat().st_size == 192, "visual size")
        check_wav(first.directory / "narration.wav", first.narration_frames)
        check_wav(first.call_directory / "call.wav", first.call_frames)
        validate_static_package(first.directory)
        validate_call_package(first.call_directory)
        require(validate_root_pointer(first.root_pointer.parent) ==
                (first.recipe_version, first.recording_version), "root pointers differ")

        original_map = (first.directory / "map.bin").read_bytes()
        (first.directory / "map.bin").write_bytes(original_map[:-1] + bytes([original_map[-1] ^ 1]))
        expect_error(lambda: validate_static_package(first.directory), "CRC")
        (first.directory / "map.bin").write_bytes(original_map)

        pcm2 = b"\1\0" * 48000
        second = build_detail_pack(
            "Hemiprocne_longipennis", pcm2,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies)
        require(not second.static_generated and second.call_generated,
                "new recording must only regenerate call")
        require(calls["narrate"] == 1 and calls["voice"] == 1 and calls["synth"] == 2, calls)
        require(second.recording_version != first.recording_version, "recording version did not change")
        require(validate_root_pointer(second.root_pointer.parent) ==
                (second.recipe_version, second.recording_version), "pointer did not advance")

        third = build_detail_pack(
            "Hemiprocne_longipennis", pcm2,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies)
        require(not third.static_generated and not third.call_generated,
                "identical recording should fully hit cache")
        require(calls["synth"] == 2 and calls["narrate"] == 1 and calls["voice"] == 1, calls)
        require(first.call_directory.is_dir() and second.call_directory.is_dir(), "old call was removed")

        changed = dict(base_recipe(), narrationModel="other-model")
        fourth = build_detail_pack(
            "Hemiprocne_longipennis", pcm2,
            voice_reference=reference, output_root=output,
            recipe=changed, dependencies=dependencies)
        require(fourth.recipe_version != first.recipe_version, "static recipe did not change")
        require(fourth.static_generated and fourth.call_generated, "new static recipe must regenerate both")
        require(first.directory.is_dir() and fourth.directory.is_dir(), "old static package was removed")
        for path in (first.package_manifest, first.root_pointer, first.call_manifest):
            text = path.read_text(encoding="utf-8")
            require("/private/" not in text and "authorized reference" not in text, "private data in manifest")


def test_alias_metadata_propagates_to_detail_manifests():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        sticker = root / "source-sticker.rgb565"
        sticker.write_bytes(bytes(range(256)) * 392)
        reference = root / "voice.wav"
        reference.write_bytes(b"authorized reference")
        _calls, dependencies = fake_dependencies(sticker)
        original_cache = dependencies["make_cache"]

        def alias_cache(name):
            cached = original_cache(name)
            cached["metadata"] = dict(cached["metadata"],
                                      scientific="Parus cinereus",
                                      matchScientific="Parus minor")
            return cached

        dependencies["make_cache"] = alias_cache
        result = build_detail_pack(
            "Parus_minor", b"\0\0" * 48000,
            voice_reference=reference, output_root=root / "device",
            recipe=base_recipe(), dependencies=dependencies)
        for path in (result.package_manifest, result.root_pointer):
            text = path.read_text(encoding="utf-8")
            require("scientific=Parus cinereus" in text, f"canonical scientific missing in {path}")
            require("matchScientific=Parus minor" in text, f"alias missing in {path}")


def test_shared_world_recipe_fields():
    import hashlib
    import zlib
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        data = bytes(range(256)) * 720
        (root / "world.rgb565").write_bytes(data)
        fields = shared_world_fields(root)
        require(fields["worldSha256"] == hashlib.sha256(data).hexdigest(), "world SHA256 mismatch")
        require(fields["worldCrc"] == zlib.crc32(data) & 0xFFFFFFFF, "world CRC mismatch")
        (root / "world.rgb565").write_bytes(b"short")
        expect_error(lambda: shared_world_fields(root), "184320")


def test_selective_generation_guards():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        sticker = root / "source-sticker.rgb565"
        sticker.write_bytes(bytes(range(256)) * 392)
        reference = root / "voice.wav"
        reference.write_bytes(b"authorized reference")
        output = root / "device"
        calls, dependencies = fake_dependencies(sticker)
        pcm = b"\0\0" * 48000
        expect_error(lambda: build_detail_pack(
            "Hemiprocne_longipennis", pcm,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies,
            generate_static=False, generate_call=True), "static package is missing")
        require(calls["narrate"] == 0 and calls["voice"] == 0 and calls["synth"] == 0,
                "disabled static generation must not invoke models or Lyrebird")

        expect_error(lambda: build_detail_pack(
            "Hemiprocne_longipennis", pcm,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies,
            generate_static=True, generate_call=False), "recording package is missing")
        require(calls["narrate"] == 1 and calls["voice"] == 1 and calls["synth"] == 0,
                "disabled call generation must not invoke Lyrebird")

        result = build_detail_pack(
            "Hemiprocne_longipennis", pcm,
            voice_reference=reference, output_root=output,
            recipe=base_recipe(), dependencies=dependencies,
            generate_static=False, generate_call=True)
        require(not result.static_generated and result.call_generated,
                "existing static package must be reused while generating only the call")
        require(calls["narrate"] == 1 and calls["voice"] == 1 and calls["synth"] == 1, calls)
        require(validate_root_pointer(result.root_pointer.parent) ==
                (result.recipe_version, result.recording_version), "selective root pointer is invalid")


def test_invalid_media_and_map():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        sticker = root / "sticker"
        sticker.write_bytes(b"\0" * 100352)
        reference = root / "voice"
        reference.write_bytes(b"reference")
        _, dependencies = fake_dependencies(sticker, voice_seconds=46.0)
        expect_error(lambda: build_detail_pack(
            "Hemiprocne_longipennis", b"\0\0" * 48000,
            voice_reference=reference, output_root=root / "out46",
            recipe=base_recipe(), dependencies=dependencies), "45")
        _, dependencies = fake_dependencies(sticker, call_seconds=0.5)
        expect_error(lambda: build_detail_pack(
            "Hemiprocne_longipennis", b"\0\0" * 48000,
            voice_reference=reference, output_root=root / "out-short",
            recipe=base_recipe(), dependencies=dependencies), "1–4")
        _, dependencies = fake_dependencies(sticker)
        dependencies["make_cache"] = lambda name: {
            "metadata": metadata(), "sticker": sticker,
            "albumHtml": '<div class="map"><svg viewBox="0 0 1000 400"></svg></div>',
        }
        expect_error(lambda: build_detail_pack(
            "Hemiprocne_longipennis", b"\0\0" * 48000,
            voice_reference=reference, output_root=root / "out-map",
            recipe=base_recipe(), dependencies=dependencies), "map")


def main():
    run("recipe/recording versions and PCM envelope", test_versions_and_envelope)
    run("static and recording package lifecycle", test_static_and_recording_lifecycle)
    run("alias metadata propagation", test_alias_metadata_propagates_to_detail_manifests)
    run("shared world recipe fields", test_shared_world_recipe_fields)
    run("selective static/call generation guards", test_selective_generation_guards)
    run("invalid media and empty map rejection", test_invalid_media_and_map)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        raise SystemExit(1)
    print("bird detail map pack checks passed: static cache plus recording-specific synthesis")


if __name__ == "__main__":
    main()
