#!/usr/bin/env python3
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import zlib

from bird_detail_pack import (
    _atomic_write,
    _file_fields,
    _normalize,
    _read_manifest,
    _resample,
    _safe_scientific,
    _validate_file,
    _validate_map,
    _validate_wav,
    _wav_bytes,
    _write_manifest,
)
from bird_map import RouteNode, encode_route, validate_route
from bird_sticker import rgb565_from_webp
from bird_profile import profile_to_text
from modelbest_clients import NARRATION_MODEL, _validate_bird_reference

AI_RECORD_BASIS = "AI参考，非观测轨迹；路线点为区域代表坐标"
AI_STRUCTURE_VERSION = "migration-tower-1"


@dataclass
class V12Pack:
    recipe_version: str
    directory: Path
    package_manifest: Path
    root_pointer: Path
    record_count: int
    narration_frames: int


def v12_recipe_version(recipe):
    derived = {
        "lyrebirdDir", "taxonKey", "latestEventDate", "truncated",
        "worldCrc", "worldSha256",
        "scanVideoCrc", "scanVideoSha256", "inferVideoCrc", "inferVideoSha256",
        "clickSoundCrc", "clickSoundSha256", "generatedAt",
    }
    public = {key: value for key, value in recipe.items() if key not in derived}
    canonical = json.dumps(public, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _project_route_point(item, role):
    return RouteNode(
        x=round((item["longitude"] + 180.0) * 1000.0 / 360.0),
        y=round((90.0 - item["latitude"]) * 400.0 / 180.0),
        radius=4 if role == 3 else 2,
        role=role,
    )


def _project_route(reference):
    route = reference["route"]
    index = route["towerIndex"]
    nodes = [_project_route_point(route["origin"], 1)]
    nodes.extend(_project_route_point(item, 2) for item in route["stopovers"][:index])
    nodes.append(_project_route_point(reference["tower"], 3))
    nodes.extend(_project_route_point(item, 2) for item in route["stopovers"][index:])
    nodes.append(_project_route_point(route["destination"], 4))
    return nodes


def route_distance_text(reference):
    route = reference["route"]
    points = [route["origin"]]
    points.extend(item for item in route["stopovers"]
                  if "杭州" not in item["label"] and "阳台" not in item["label"])
    points.append(route["destination"])
    total = 0.0
    for start, end in zip(points, points[1:]):
        lat1, lon1 = math.radians(start["latitude"]), math.radians(start["longitude"])
        lat2, lon2 = math.radians(end["latitude"]), math.radians(end["longitude"])
        hav = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
        total += 6371.0 * 2 * math.asin(min(1.0, math.sqrt(hav)))
    return f"约{max(100, round(total / 100) * 100)}公里"


def simulated_departure_date(route):
    if route["movement"] == "resident":
        return "全年（仿真）"
    match = re.search(r"(1[0-2]|[1-9])", route["migrationWindow"])
    if not match:
        raise ValueError("simulated departure requires a migration month")
    return f"{date.today().year}年{int(match.group(1))}月1日（仿真）"


def build_live_detail_payload(reference, session_version):
    if not isinstance(session_version, str) or len(session_version) != 16 or any(
            character not in "0123456789abcdef" for character in session_version):
        raise ValueError("live detail requires a 16-digit lowercase session")
    points = _project_route(reference)
    map_bytes = encode_route(points)
    route = reference["route"]
    place_labels = [route["origin"]["label"]]
    place_labels.extend(item["label"] for item in route["stopovers"][:route["towerIndex"]])
    place_labels.append(reference["tower"]["label"])
    place_labels.extend(item["label"] for item in route["stopovers"][route["towerIndex"]:])
    place_labels.append(route["destination"]["label"])
    profile_data = dict(reference["profile"])
    profile_data.update({
        "months": route["migrationWindow"],
        "places": "、".join(place_labels),
        "recordBasis": AI_RECORD_BASIS,
        "origin": route["origin"]["label"],
        "destination": route["destination"]["label"],
        "tower": reference["tower"]["label"],
        "towerIndex": route["towerIndex"],
        "migrationWindow": route["migrationWindow"],
        "distanceText": route_distance_text(reference),
        "seasonalStatus": route["seasonalStatus"],
        "movement": route["movement"],
        "departureDate": simulated_departure_date(route),
        "narration": reference["narration"],
    })
    profile_bytes = profile_to_text(profile_data).encode("utf-8")
    header = session_version.encode("ascii") + struct.pack(
        "<IHHIBBH", len(points), len(map_bytes), len(profile_bytes), 22050, 1, 16, 0)
    payload = header + map_bytes + profile_bytes
    if len(payload) > 8192:
        raise ValueError("LIVE_DETAIL exceeds the bounded frame")
    return payload


def validate_v12_package(directory):
    directory = Path(directory)
    manifest = _read_manifest(directory / "package.txt")
    if manifest.get("formatVersion") != "2":
        raise ValueError("invalid V1.2 package format")
    if manifest.get("structureVersion") != AI_STRUCTURE_VERSION:
        raise ValueError("invalid AI package structure")
    if manifest.get("dataSource") != NARRATION_MODEL:
        raise ValueError("invalid AI data source")
    if int(manifest.get("recordCount", "0")) < 1:
        raise ValueError("package has no AI map points")
    _validate_file(directory, manifest, "sticker", 224 * 224 * 2)
    map_data = _validate_file(directory, manifest, "map")
    map_count = len(validate_route(map_data))
    if map_count != int(manifest["recordCount"]):
        raise ValueError("recordCount must equal the AI map point count")
    profile = _validate_file(directory, manifest, "profile").decode("utf-8")
    fields = dict(line.split("=", 1) for line in profile.splitlines() if "=" in line)
    if fields.get("status") not in {"CR", "EN", "VU", "NT", "LC", "DD", "NE"}:
        raise ValueError("invalid conservation status")
    for field in ("slogan", "bodyText", "diet", "habitat", "identification", "months", "places", "narration"):
        if not fields.get(field):
            raise ValueError(f"missing profile field {field}")
    if not fields.get("recordBasis", "").startswith("AI参考，非观测轨迹"):
        raise ValueError("profile must identify AI reference, not observations")
    narration = _validate_file(directory, manifest, "narration")
    _validate_wav(narration, int(manifest["narrationFrames"]))
    return manifest


def validate_v12_root(root):
    root = Path(root)
    pointer = _read_manifest(root / "detail.txt")
    if pointer.get("formatVersion") != "2":
        raise ValueError("invalid V1.2 root format")
    recipe = pointer.get("recipeVersion", "")
    if pointer.get("package") != f"packages/{recipe}/package.txt":
        raise ValueError("V1.2 package pointer mismatch")
    package_path = root / pointer["package"]
    if zlib.crc32(package_path.read_bytes()) & 0xFFFFFFFF != int(pointer["packageCrc"], 16):
        raise ValueError("root packageCrc mismatch")
    manifest = validate_v12_package(package_path.parent)
    if manifest["recipeVersion"] != recipe or manifest["mapVersion"] != pointer.get("mapVersion"):
        raise ValueError("root and package recipe/map differ")
    if int(pointer.get("recordCount", "0")) != int(manifest["recordCount"]):
        raise ValueError("root and package recordCount differ")
    if int(pointer["narrationFrames"]) != int(manifest["narrationFrames"]):
        raise ValueError("root and package narrationFrames differ")
    return recipe


def _write_v12_root(bird_root, version, recipe, metadata, manifest):
    package_bytes = (bird_root / "packages" / version / "package.txt").read_bytes()
    pointer = {
        "formatVersion": 2,
        "structureVersion": recipe.get("structureVersion", AI_STRUCTURE_VERSION),
        "recipeVersion": version,
        "mapVersion": recipe["mapVersion"],
        "scientific": metadata["scientific"],
        "matchScientific": metadata.get("matchScientific", metadata["scientific"]),
        "package": f"packages/{version}/package.txt",
        "packageCrc": f"{zlib.crc32(package_bytes) & 0xFFFFFFFF:08x}",
        "recordCount": int(manifest["recordCount"]),
        "narrationFrames": int(manifest["narrationFrames"]),
        "dataSource": manifest["dataSource"],
    }
    if "worldCrc" in recipe:
        pointer["worldCrc"] = f"{int(recipe['worldCrc']) & 0xFFFFFFFF:08x}"
    pointer_path = bird_root / "detail.txt"
    _atomic_write(pointer_path,
                  ("\n".join(f"{key}={value}" for key, value in pointer.items()) + "\n").encode("utf-8"))
    if validate_v12_root(bird_root) != version:
        raise ValueError("committed V1.2 root points to the wrong recipe")
    return pointer_path


def update_v12_world_crc(root, world_crc, world_sha256=""):
    root = Path(root)
    recipe = validate_v12_root(root)
    pointer_path = root / "detail.txt"
    pointer = _read_manifest(pointer_path)
    pointer["worldCrc"] = f"{int(world_crc) & 0xFFFFFFFF:08x}"
    if world_sha256:
        pointer["worldSha256"] = world_sha256
    _atomic_write(pointer_path,
                  ("\n".join(f"{key}={value}" for key, value in pointer.items()) + "\n").encode("utf-8"))
    return validate_v12_root(root) == recipe


def build_v12_pack(scientific, reference, narration_pcm, output_root, recipe, *, dependencies=None):
    scientific = _safe_scientific(scientific)
    if not narration_pcm or len(narration_pcm) % 2:
        raise ValueError("narration PCM is empty or not 16-bit aligned")
    dependencies = dict(dependencies or {})
    if "make_cache" not in dependencies:
        from birdnet_bridge import make_cache
        dependencies["make_cache"] = make_cache
    cached = dependencies["make_cache"](scientific)
    metadata = cached["metadata"]
    reference = _validate_bird_reference(reference, metadata)
    version = v12_recipe_version(recipe)
    bird_root = Path(output_root) / scientific
    final_directory = bird_root / "packages" / version
    if final_directory.exists():
        manifest = validate_v12_package(final_directory)
        try:
            if validate_v12_root(bird_root) != version:
                raise ValueError("stale V1.2 root")
        except (ValueError, FileNotFoundError):
            _write_v12_root(bird_root, version, recipe, metadata, manifest)
        return V12Pack(version, final_directory, final_directory / "package.txt",
                       bird_root / "detail.txt", int(manifest["recordCount"]), int(manifest["narrationFrames"]))

    points = _project_route(reference)
    map_bytes = encode_route(points)
    route = reference["route"]
    place_labels = [route["origin"]["label"]]
    place_labels.extend(item["label"] for item in route["stopovers"][:route["towerIndex"]])
    place_labels.append(reference["tower"]["label"])
    place_labels.extend(item["label"] for item in route["stopovers"][route["towerIndex"]:])
    place_labels.append(route["destination"]["label"])
    profile_data = dict(reference["profile"])
    profile_data.update({
        "months": route["migrationWindow"],
        "places": "、".join(place_labels),
        "recordBasis": AI_RECORD_BASIS,
        "origin": route["origin"]["label"],
        "destination": route["destination"]["label"],
        "tower": reference["tower"]["label"],
        "towerIndex": route["towerIndex"],
        "migrationWindow": route["migrationWindow"],
        "distanceText": route["distanceText"],
        "seasonalStatus": route["seasonalStatus"],
        "movement": route["movement"],
        "narration": reference["narration"],
    })
    profile_bytes = profile_to_text(profile_data).encode("utf-8")
    voice = _normalize(_resample(narration_pcm, 48000) * 0.85)
    if len(voice) > 45 * 22050:
        raise ValueError("narration exceeds 45 seconds")
    narration_wav = _wav_bytes(voice, channels=1)
    sticker = rgb565_from_webp(cached["stickerWebp"], background=(16, 62, 82))
    if len(sticker) != 224 * 224 * 2:
        raise ValueError("invalid sticker size")

    temporary = bird_root / "packages" / f".{version}.tmp"
    if temporary.exists():
        import shutil
        shutil.rmtree(temporary)
    temporary.mkdir(parents=True)
    (temporary / "sticker.rgb565").write_bytes(sticker)
    (temporary / "map.bin").write_bytes(map_bytes)
    (temporary / "profile.txt").write_bytes(profile_bytes)
    (temporary / "narration.wav").write_bytes(narration_wav)
    manifest = {
        "formatVersion": 2,
        "structureVersion": recipe.get("structureVersion", AI_STRUCTURE_VERSION),
        "recipeVersion": version,
        "mapVersion": recipe["mapVersion"],
        "scientific": metadata["scientific"],
        "matchScientific": metadata.get("matchScientific", scientific),
        "dataSource": recipe["narrationModel"],
        "recordBasis": AI_RECORD_BASIS,
        "recordCount": len(points),
        "generatedAt": recipe["generatedAt"],
        "narrationFrames": len(voice),
        "sampleRate": 22050,
        "channels": 1,
        "bitsPerSample": 16,
        "sticker": "sticker.rgb565",
        **_file_fields("sticker", sticker),
        "map": "map.bin",
        **_file_fields("map", map_bytes),
        "profile": "profile.txt",
        **_file_fields("profile", profile_bytes),
        "narration": "narration.wav",
        **_file_fields("narration", narration_wav),
        "narrationModel": recipe["narrationModel"],
        "voiceModel": recipe["voiceModel"],
        "dataSnapshot": recipe["dataSnapshot"],
        "generatorVersion": recipe["generatorVersion"],
    }
    if "worldCrc" in recipe:
        manifest["worldCrc"] = f"{int(recipe['worldCrc']) & 0xFFFFFFFF:08x}"
    if "worldSha256" in recipe:
        manifest["worldSha256"] = recipe["worldSha256"]
    _write_manifest(temporary / "package.txt", manifest)
    validate_v12_package(temporary)
    final_directory.parent.mkdir(parents=True, exist_ok=True)
    temporary.rename(final_directory)

    pointer_path = _write_v12_root(bird_root, version, recipe, metadata, manifest)
    return V12Pack(version, final_directory, final_directory / "package.txt",
                   pointer_path, len(points), len(voice))
