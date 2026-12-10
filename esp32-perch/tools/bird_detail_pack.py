#!/usr/bin/env python3
import argparse
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import wave
import zlib

import numpy as np
from scipy.signal import resample_poly

from bird_map import MAP_HEADER, MAP_POINT, encode_hotspots, parse_hotspots
from modelbest_clients import NARRATION_MODEL, VOICE_MODEL

SAMPLE_RATE = 22050
STICKER_BYTES = 224 * 224 * 2
VISUAL_BUCKETS = 96
RECIPE_KEYS = (
    "formatVersion", "mapVersion", "dataSnapshot", "narrationModel", "voiceModel",
    "lyrebirdRevision", "generatorVersion", "voiceReferenceSha256", "worldSha256", "worldCrc",
)


@dataclass
class DetailPack:
    recipe_version: str
    recording_version: str
    directory: Path
    call_directory: Path
    package_manifest: Path
    call_manifest: Path
    root_pointer: Path
    duration_ms: int
    audio_frames: int
    narration_frames: int
    call_frames: int
    static_generated: bool
    call_generated: bool


def recipe_version(recipe: dict) -> str:
    missing = [key for key in (
        "formatVersion", "mapVersion", "dataSnapshot", "narrationModel", "voiceModel",
        "lyrebirdRevision", "generatorVersion", "voiceReferenceSha256",
    ) if key not in recipe]
    if missing:
        raise ValueError(f"missing recipe fields: {missing}")
    public = {key: recipe[key] for key in RECIPE_KEYS if key in recipe}
    canonical = json.dumps(public, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def recording_version(pcm: bytes) -> str:
    if not isinstance(pcm, (bytes, bytearray)) or not pcm:
        raise ValueError("recording PCM is empty")
    return hashlib.sha256(bytes(pcm)).hexdigest()[:16]


def shared_world_fields(output_root):
    data = (Path(output_root) / "world.rgb565").read_bytes()
    if len(data) != 480 * 192 * 2:
        raise ValueError("shared world RGB565 must be 184320 bytes")
    return {
        "worldSha256": hashlib.sha256(data).hexdigest(),
        "worldCrc": zlib.crc32(data) & 0xFFFFFFFF,
    }


def pcm_envelope(samples: np.ndarray, buckets: int = VISUAL_BUCKETS) -> np.ndarray:
    if buckets != VISUAL_BUCKETS:
        raise ValueError("exactly 96 envelope buckets are required")
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or samples.size == 0:
        raise ValueError("envelope input is empty or not mono")
    if not np.all(np.isfinite(samples)):
        raise ValueError("envelope input is not finite")
    result = np.zeros(buckets, dtype=np.float32)
    for index, chunk in enumerate(np.array_split(samples, buckets)):
        if chunk.size:
            result[index] = np.sqrt(np.mean(chunk * chunk))
    return np.clip(np.rint(result * 65535.0), 0, 65535).astype(np.uint16)


def _safe_scientific(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", value):
        raise ValueError("invalid scientific cache name")
    if ".." in value:
        raise ValueError("scientific cache name cannot contain ..")
    return value


def _resample(pcm, source_rate):
    if source_rate != 48000:
        raise ValueError("source audio must be 48 kHz")
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if samples.size == 0:
        raise ValueError("source audio is empty")
    return resample_poly(samples, 147, 320).astype(np.float32)


def _resample_float(samples, source_rate):
    if source_rate != 48000:
        raise ValueError("synthesis must be 48 kHz")
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or samples.size == 0 or not np.all(np.isfinite(samples)):
        raise ValueError("synthesis samples must be finite mono audio")
    return resample_poly(samples, 147, 320).astype(np.float32)


def _normalize(samples):
    samples = np.asarray(samples, dtype=np.float32)
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    if peak > 0.95:
        samples = samples * (0.95 / peak)
    return samples


def _wav_bytes(samples, channels=2):
    pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype("<i2")
    if channels == 1:
        data = pcm16.tobytes()
    elif channels == 2:
        data = np.repeat(pcm16, 2).tobytes()
    else:
        raise ValueError("WAV must be mono or stereo")
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(data)
    return output.getvalue()


def _write_manifest(path, fields):
    lines = []
    for key, value in fields.items():
        lines.append(f"{key}={str(value).replace(chr(10), ' ').replace(chr(13), ' ')}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_manifest(path):
    result = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def _atomic_write(path, data):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".part")
    with temporary.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _validate_file(directory, manifest, key, expected_size=None):
    name = manifest.get(key)
    if not name or name.startswith("/") or ".." in Path(name).parts:
        raise ValueError(f"unsafe package path for {key}")
    path = directory / name
    if not path.is_file():
        raise ValueError(f"missing package file: {name}")
    size = int(manifest[f"{key}Size"])
    expected_crc = int(manifest[f"{key}Crc"], 16)
    data = path.read_bytes()
    if len(data) != size or (expected_size is not None and size != expected_size):
        raise ValueError(f"package size mismatch for {key}")
    if zlib.crc32(data) & 0xFFFFFFFF != expected_crc:
        raise ValueError(f"package CRC mismatch for {key}")
    return data


def _validate_wav(data, expected_frames):
    with wave.open(io.BytesIO(data), "rb") as handle:
        if (handle.getframerate() != SAMPLE_RATE or handle.getnchannels() not in (1, 2) or
                handle.getsampwidth() != 2 or handle.getnframes() != expected_frames):
            raise ValueError("invalid package WAV format")


def _validate_map(data):
    if len(data) < MAP_HEADER.size:
        raise ValueError("map is truncated")
    magic, version, reserved, count = MAP_HEADER.unpack_from(data)
    if magic != b"PMAP" or version != 1 or reserved != 0 or count == 0:
        raise ValueError("invalid map header")
    if len(data) != MAP_HEADER.size + count * MAP_POINT.size:
        raise ValueError("map point count mismatch")
    for index in range(count):
        x, y, radius, flags, reserved = MAP_POINT.unpack_from(data, MAP_HEADER.size + index * MAP_POINT.size)
        if x > 1000 or y > 400 or radius == 0 or flags != 0 or reserved != 0:
            raise ValueError("invalid map point")


def validate_static_package(directory: Path) -> dict:
    directory = Path(directory)
    manifest = _read_manifest(directory / "package.txt")
    if manifest.get("formatVersion") != "1" or not re.fullmatch(r"[0-9a-f]{16}", manifest.get("recipeVersion", "")):
        raise ValueError("invalid static package version")
    _validate_file(directory, manifest, "sticker", STICKER_BYTES)
    _validate_map(_validate_file(directory, manifest, "map"))
    narration = _validate_file(directory, manifest, "narration")
    _validate_wav(narration, int(manifest["narrationFrames"]))
    return manifest


def validate_call_package(directory: Path) -> dict:
    directory = Path(directory)
    manifest = _read_manifest(directory / "call.txt")
    if manifest.get("formatVersion") != "1" or not re.fullmatch(r"[0-9a-f]{16}", manifest.get("recordingVersion", "")):
        raise ValueError("invalid recording package version")
    call = _validate_file(directory, manifest, "call")
    _validate_wav(call, int(manifest["callFrames"]))
    visual = _validate_file(directory, manifest, "visual", VISUAL_BUCKETS * 2)
    if len(visual) != VISUAL_BUCKETS * 2:
        raise ValueError("invalid visual bucket count")
    if float(manifest["resynthesisCosine"]) < 0.45 or abs(float(manifest["f0ErrorPercent"])) > 20.0:
        raise ValueError("recording package fails synthesis quality gate")
    return manifest


def validate_root_pointer(root: Path) -> tuple[str, str]:
    root = Path(root)
    pointer = _read_manifest(root / "detail.txt")
    if pointer.get("formatVersion") != "1":
        raise ValueError("unsupported root pointer version")
    recipe = pointer.get("recipeVersion", "")
    recording = pointer.get("recordingVersion", "")
    package_name = pointer.get("package", "")
    call_name = pointer.get("callPackage", "")
    if package_name != f"packages/{recipe}/package.txt":
        raise ValueError("static package pointer mismatch")
    if call_name != f"packages/{recipe}/calls/{recording}/call.txt":
        raise ValueError("call package pointer mismatch")
    package_path = root / package_name
    call_path = root / call_name
    if zlib.crc32(package_path.read_bytes()) & 0xFFFFFFFF != int(pointer["packageCrc"], 16):
        raise ValueError("root packageCrc mismatch")
    if zlib.crc32(call_path.read_bytes()) & 0xFFFFFFFF != int(pointer["callPackageCrc"], 16):
        raise ValueError("root callPackageCrc mismatch")
    static_manifest = validate_static_package(package_path.parent)
    call_manifest = validate_call_package(call_path.parent)
    if static_manifest["recipeVersion"] != recipe or call_manifest["recordingVersion"] != recording:
        raise ValueError("root pointer and package versions differ")
    if call_manifest["recipeVersion"] != recipe or static_manifest["mapVersion"] != call_manifest["mapVersion"]:
        raise ValueError("static and call recipe/map versions differ")
    return recipe, recording


def _default_dependencies(recipe):
    from birdnet_bridge import make_cache
    from detail_lyrebird import resynthesize_recording
    from modelbest_clients import generate_narration, synthesize_voxcpm2
    return {
        "make_cache": make_cache,
        "resynthesize": lambda pcm, name: resynthesize_recording(
            pcm, name, lyrebird_dir=Path(recipe["lyrebirdDir"])),
        "narrate": generate_narration,
        "synthesize": synthesize_voxcpm2,
    }


def _file_fields(name, data):
    return {
        f"{name}Size": len(data),
        f"{name}Crc": f"{zlib.crc32(data) & 0xFFFFFFFF:08x}",
    }


def _build_static(directory, cached, recipe, dependencies):
    metadata = cached["metadata"]
    points = parse_hotspots(cached["albumHtml"])
    if not points:
        raise ValueError("Bird Album map has no hotspots")
    map_bytes = encode_hotspots(points)
    narration = dependencies["narrate"](metadata)
    voice_pcm = dependencies["synthesize"](narration["narration"], dependencies["voice_reference"])
    voice = _normalize(_resample(voice_pcm, 48000) * 0.85)
    if len(voice) > 45 * SAMPLE_RATE:
        raise ValueError("narration exceeds 45 seconds")
    narration_wav = _wav_bytes(voice)
    sticker = Path(cached["sticker"]).read_bytes()
    if len(sticker) != STICKER_BYTES:
        raise ValueError("invalid sticker size")
    directory.mkdir(parents=True)
    (directory / "sticker.rgb565").write_bytes(sticker)
    (directory / "map.bin").write_bytes(map_bytes)
    (directory / "narration.wav").write_bytes(narration_wav)
    manifest = {
        "formatVersion": 1,
        "recipeVersion": recipe_version(recipe),
        "mapVersion": recipe["mapVersion"],
        "scientific": metadata.get("scientific", "unknown"),
        "matchScientific": metadata.get("matchScientific", metadata.get("scientific", "unknown")),
        "narrationFrames": len(voice),
        "sampleRate": SAMPLE_RATE,
        "channels": 2,
        "bitsPerSample": 16,
        "sticker": "sticker.rgb565",
        **_file_fields("sticker", sticker),
        "map": "map.bin",
        **_file_fields("map", map_bytes),
        "narration": "narration.wav",
        **_file_fields("narration", narration_wav),
        "narrationModel": recipe["narrationModel"],
        "voiceModel": recipe["voiceModel"],
        "lyrebirdRevision": recipe["lyrebirdRevision"],
        "dataSnapshot": recipe["dataSnapshot"],
        "generatorVersion": recipe["generatorVersion"],
        "recordCutoff": metadata.get("recordCutoff", "暂无资料"),
    }
    if "worldSha256" in recipe:
        manifest["worldSha256"] = recipe["worldSha256"]
    if "worldCrc" in recipe:
        manifest["worldCrc"] = f"{int(recipe['worldCrc']) & 0xFFFFFFFF:08x}"
    _write_manifest(directory / "package.txt", manifest)
    validate_static_package(directory)
    return manifest


def _build_call(directory, pcm, scientific_name, recipe, dependencies):
    synthesis = dependencies["resynthesize"](pcm, scientific_name)
    if not 1.0 <= len(synthesis.samples) / synthesis.sample_rate <= 4.0:
        raise ValueError("synthesized bird call must be 1–4 seconds")
    call = _normalize(_resample_float(synthesis.samples, synthesis.sample_rate) * 0.90)
    call_wav = _wav_bytes(call)
    visual = pcm_envelope(call).astype("<u2").tobytes()
    directory.mkdir(parents=True)
    (directory / "call.wav").write_bytes(call_wav)
    (directory / "call-visual.bin").write_bytes(visual)
    manifest = {
        "formatVersion": 1,
        "recipeVersion": recipe_version(recipe),
        "recordingVersion": recording_version(pcm),
        "mapVersion": recipe["mapVersion"],
        "scientific": scientific_name,
        "callFrames": len(call),
        "sampleRate": SAMPLE_RATE,
        "channels": 2,
        "bitsPerSample": 16,
        "call": "call.wav",
        **_file_fields("call", call_wav),
        "visual": "call-visual.bin",
        **_file_fields("visual", visual),
        "syllableCount": synthesis.syllable_count,
        "resynthesisCosine": f"{synthesis.median_cosine:.6f}",
        "f0ErrorPercent": f"{synthesis.median_f0_error_percent:.4f}",
        "lyrebirdRevision": recipe["lyrebirdRevision"],
    }
    _write_manifest(directory / "call.txt", manifest)
    validate_call_package(directory)
    return manifest


def build_detail_pack(
    scientific_name: str,
    pcm: bytes,
    *,
    voice_reference: Path,
    output_root: Path,
    recipe: dict,
    dependencies: dict,
    generate_static: bool = True,
    generate_call: bool = True,
) -> DetailPack:
    scientific_name = _safe_scientific(scientific_name)
    voice_reference = Path(voice_reference)
    if not voice_reference.is_file():
        raise ValueError("voice reference is missing")
    dependencies = dict(dependencies or _default_dependencies(recipe))
    dependencies["voice_reference"] = voice_reference
    cached = dependencies["make_cache"](scientific_name)
    metadata = cached["metadata"]
    if metadata.get("mapVersion") and metadata["mapVersion"] != recipe["mapVersion"]:
        raise ValueError("mapVersion differs between cache and recipe")
    recipe = dict(recipe, voiceReferenceSha256=hashlib.sha256(voice_reference.read_bytes()).hexdigest())
    version = recipe_version(recipe)
    recording = recording_version(pcm)
    bird_root = Path(output_root) / scientific_name
    final_directory = bird_root / "packages" / version

    static_generated = False
    if final_directory.exists():
        static_manifest = validate_static_package(final_directory)
    elif not generate_static:
        raise FileNotFoundError("static package is missing and generation is disabled")
    else:
        temporary = bird_root / "packages" / f".{version}.tmp"
        if temporary.exists():
            shutil.rmtree(temporary)
        static_manifest = _build_static(temporary, cached, recipe, dependencies)
        final_directory.parent.mkdir(parents=True, exist_ok=True)
        temporary.rename(final_directory)
        static_generated = True

    call_directory = final_directory / "calls" / recording
    call_generated = False
    if call_directory.exists():
        call_manifest = validate_call_package(call_directory)
    elif not generate_call:
        raise FileNotFoundError("recording package is missing and generation is disabled")
    else:
        temporary_call = final_directory / "calls" / f".{recording}.tmp"
        if temporary_call.exists():
            shutil.rmtree(temporary_call)
        call_manifest = _build_call(temporary_call, pcm, scientific_name, recipe, dependencies)
        call_directory.parent.mkdir(parents=True, exist_ok=True)
        temporary_call.rename(call_directory)
        call_generated = True

    package_bytes = (final_directory / "package.txt").read_bytes()
    call_bytes = (call_directory / "call.txt").read_bytes()
    pointer = {
        "formatVersion": 1,
        "recipeVersion": version,
        "recordingVersion": recording,
        "mapVersion": recipe["mapVersion"],
        "scientific": metadata.get("scientific", scientific_name),
        "matchScientific": metadata.get("matchScientific", metadata.get("scientific", scientific_name)),
        "package": f"packages/{version}/package.txt",
        "packageCrc": f"{zlib.crc32(package_bytes) & 0xFFFFFFFF:08x}",
        "callPackage": f"packages/{version}/calls/{recording}/call.txt",
        "callPackageCrc": f"{zlib.crc32(call_bytes) & 0xFFFFFFFF:08x}",
        "audioFrames": static_manifest["narrationFrames"],
        "narrationFrames": static_manifest["narrationFrames"],
        "callFrames": call_manifest["callFrames"],
    }
    if "worldCrc" in recipe:
        pointer["worldCrc"] = f"{int(recipe['worldCrc']) & 0xFFFFFFFF:08x}"
    pointer_path = bird_root / "detail.txt"
    _atomic_write(pointer_path,
                  ("\n".join(f"{key}={value}" for key, value in pointer.items()) + "\n").encode("utf-8"))
    validate_root_pointer(bird_root)
    narration_frames = int(static_manifest["narrationFrames"])
    return DetailPack(
        recipe_version=version,
        recording_version=recording,
        directory=final_directory,
        call_directory=call_directory,
        package_manifest=final_directory / "package.txt",
        call_manifest=call_directory / "call.txt",
        root_pointer=pointer_path,
        duration_ms=round(narration_frames * 1000 / SAMPLE_RATE),
        audio_frames=narration_frames,
        narration_frames=narration_frames,
        call_frames=int(call_manifest["callFrames"]),
        static_generated=static_generated,
        call_generated=call_generated,
    )


def _read_recording(path):
    with wave.open(str(path), "rb") as handle:
        if handle.getframerate() != 48000 or handle.getsampwidth() != 2:
            raise ValueError("input WAV must be 48 kHz, 16-bit PCM")
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    if channels == 1:
        return frames
    if channels == 2:
        return np.frombuffer(frames, dtype="<i2").reshape(-1, 2)[:, 0].tobytes()
    raise ValueError("input WAV must be mono or stereo")


def _revision(path):
    return subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scientific", required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--voice-reference", type=Path, default=os.environ.get("PERCH_VOICE_REFERENCE"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lyrebird-dir", type=Path, default=os.environ.get("PERCH_LYREBIRD_DIR"))
    args = parser.parse_args()
    if not args.voice_reference or not args.lyrebird_dir:
        parser.error("--voice-reference and --lyrebird-dir are required")
    from birdnet_bridge import DATA_SNAPSHOT, load_map
    recipe = {
        "formatVersion": 1,
        "mapVersion": load_map()["mapVersion"],
        "dataSnapshot": DATA_SNAPSHOT,
        "narrationModel": NARRATION_MODEL,
        "voiceModel": VOICE_MODEL,
        "lyrebirdRevision": _revision(args.lyrebird_dir),
        "generatorVersion": "1",
        "lyrebirdDir": str(args.lyrebird_dir),
        **shared_world_fields(args.output),
    }
    result = build_detail_pack(
        args.scientific, _read_recording(args.input),
        voice_reference=args.voice_reference, output_root=args.output,
        recipe=recipe, dependencies=None)
    print(json.dumps({
        "recipeVersion": result.recipe_version,
        "recordingVersion": result.recording_version,
        "directory": str(result.directory),
        "callDirectory": str(result.call_directory),
        "staticGenerated": result.static_generated,
        "callGenerated": result.call_generated,
        "narrationFrames": result.narration_frames,
        "callFrames": result.call_frames,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
