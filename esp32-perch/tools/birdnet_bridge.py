#!/usr/bin/env python3
"""Offline BirdNET recognition and per-species cache generation for esp32-perch."""
import argparse
from dataclasses import dataclass, field
from datetime import date, datetime
import hashlib
import faulthandler
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import time
import urllib.request
import uuid
import wave
import zlib

from wifi_serial import WifiSerial
from udp_serial import UdpSerial
from perch_v12_pack import (
    build_live_detail_payload, build_v12_pack, update_v12_world_crc, v12_recipe_version,
)
from transition_audio import ensure_transition_audio
from live_timing import SessionTiming
from bird_sticker import rgb565_from_webp
from modelbest_clients import (
    NARRATION_MODEL, VOICE_MODEL, generate_bird_reference, generate_landing_reference,
    stream_voxcpm2, synthesize_voxcpm2,
)

ROOT = Path(__file__).resolve().parents[1]
CACHE_ROOT = Path(os.environ.get("PERCH_CACHE_DIR", ROOT / ".superpowers" / "birdnet-cache"))
DATA_SNAPSHOT = "fb4463b12e2d93c7dfc4335a1fc92203fb9173df"
DATA_ROOT = f"https://raw.githubusercontent.com/alchaincyf/huashu-bird-sticker/{DATA_SNAPSHOT}"
STICKERS_URL = f"{DATA_ROOT}/data/stickers.json"
SPECIES_URL = f"{DATA_ROOT}/data/species.json"
PCM_BYTES = 48000 * 3 * 2
RGB565_BYTES = 224 * 224 * 2
MISSING = "暂无资料"
MODEL = None
FILE_STICKER = 1
FILE_META = 2
FILE_MAP = 3
FILE_NARRATION = 4
FILE_CALL = 5
FILE_PACKAGE = 6
FILE_DETAIL = 7
FILE_DETAIL_STICKER = 8
FILE_VISUAL = 9
FILE_WORLD = 10
FILE_CALL_PACKAGE = 11
FILE_MONTHLY = 12
FILE_PROFILE = 13
FILE_SCAN_VIDEO = 14
FILE_INFER_VIDEO = 15
FILE_CLICK_SOUND = 16
FILE_TOWER_TRANSITION = 17
RESULT = 8
LIVE_DETAIL = 18
LIVE_AUDIO_BEGIN = 19
LIVE_AUDIO_DATA = 20
LIVE_AUDIO_END = 21
DETAIL_FILE_KINDS = {
    FILE_MAP, FILE_NARRATION, FILE_CALL, FILE_PACKAGE, FILE_DETAIL,
    FILE_DETAIL_STICKER, FILE_VISUAL, FILE_WORLD, FILE_CALL_PACKAGE,
    FILE_MONTHLY, FILE_PROFILE, FILE_SCAN_VIDEO, FILE_INFER_VIDEO, FILE_CLICK_SOUND,
    FILE_TOWER_TRANSITION,
}


@dataclass(frozen=True)
class Recognition:
    scientific_name: str
    english_name: str
    confidence: float
    species_index: int
    map_version: str
    candidates: list[dict] = field(default_factory=list)


def normalize_scientific(name: str) -> str:
    return " ".join(name.replace("_", " ").lower().split())


def load_map():
    return json.loads((ROOT / "assets" / "species-map.json").read_text(encoding="utf-8"))


def lookup_species_index(scientific_name: str, mapping=None) -> int:
    mapping = mapping or load_map()
    wanted = normalize_scientific(scientific_name)
    for entry in mapping["entries"]:
        if normalize_scientific(entry["scientificName"]) == wanted:
            return int(entry["speciesIndex"])
    return -1


SPECIES_ALIASES = {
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

NON_BIRD_LABELS = {
    "human vocal", "human non-vocal", "human humming",
    "engine", "power tools", "siren", "dog", "cat",
}

_RESOURCE_DOCUMENTS = None


def _local_chinese_names():
    text = (ROOT / "include" / "bird_names_zh.h").read_text(encoding="utf-8")
    names = [json.loads(value) for value in re.findall(r'^\s*("(?:[^"\\]|\\.)*")\s*,?\s*$', text, re.M)]
    if len(names) != 2423:
        raise RuntimeError(f"expected 2423 local Chinese names, found {len(names)}")
    return names


def _common_english_name(scientific_name: str) -> str:
    symbol = scientific_name.replace(" ", "_")
    text = (ROOT / "include" / "bird_data.h").read_text(encoding="utf-8")
    match = re.search(r'^\s*\{"([^"]+)",\s*\d+,\s*syl_' + re.escape(symbol) + r',', text, re.M)
    return match.group(1) if match else ""


def resolve_species_resources(scientific_name: str, species_document: dict,
                              sticker_document: dict) -> tuple[dict, dict]:
    species_by_name = {normalize_scientific(row["scientificName"]): row
                       for row in species_document["species"]}
    stickers_by_name = {normalize_scientific(row["scientificName"]): row
                        for row in sticker_document["stickers"]}

    def matched(name):
        key = normalize_scientific(name)
        species = species_by_name.get(key)
        sticker = stickers_by_name.get(key)
        if species and sticker and sticker.get("file"):
            return species, sticker
        return None

    exact = matched(scientific_name)
    if exact:
        return exact

    common = _common_english_name(scientific_name).strip().lower()
    english_matches = [row for row in species_document["species"]
                       if row.get("names", {}).get("en", "").strip().lower() == common]
    if len(english_matches) > 1:
        raise ValueError(f"ambiguous English name for {scientific_name}: {common}")
    if len(english_matches) == 1:
        result = matched(english_matches[0]["scientificName"])
        if result:
            return result
        raise ValueError(f"English match lacks sticker data: {english_matches[0]['scientificName']}")

    alias = SPECIES_ALIASES.get(normalize_scientific(scientific_name))
    if alias:
        result = matched(alias)
        if result:
            return result
        raise ValueError(f"alias lacks complete data: {scientific_name} -> {alias}")
    raise ValueError(f"no complete species resources for {scientific_name}")


def has_complete_species_resources(scientific_name: str) -> bool:
    global _RESOURCE_DOCUMENTS
    if _RESOURCE_DOCUMENTS is None:
        _RESOURCE_DOCUMENTS = (
            _json_resource(SPECIES_URL, "species.json"),
            _json_resource(STICKERS_URL, "stickers.json"),
        )
    try:
        resolve_species_resources(scientific_name, *_RESOURCE_DOCUMENTS)
        return True
    except (ValueError, OSError, KeyError, TypeError):
        return False


def has_china_distribution(scientific_name: str) -> bool:
    if not has_complete_species_resources(scientific_name):
        return False
    try:
        species_row, _ = resolve_species_resources(scientific_name, *_RESOURCE_DOCUMENTS)
    except (ValueError, OSError, KeyError, TypeError):
        return False
    distribution = species_row.get("range", {})
    return ("china" in distribution.get("text", "").lower() or
            "中国" in distribution.get("zh-Hans", ""))


def validate_complete_metadata(metadata: dict, rgb565: bytes) -> None:
    for field in ("zh", "scientific", "matchScientific", "authority", "authorityYear"):
        value = metadata.get(field)
        if not value or value == MISSING:
            raise ValueError(f"incomplete bird metadata: {field}")
    if metadata.get("speciesIndex", -1) < -1:
        raise ValueError("incomplete bird metadata: speciesIndex")
    if len(rgb565) != RGB565_BYTES:
        raise ValueError(f"invalid sticker size {len(rgb565)}")


def _download(url: str, cache_name: str) -> bytes:
    path = CACHE_ROOT / "http" / cache_name
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "esp32-perch/1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = response.read()
            path.write_bytes(data)
            return data
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(0.25 * (attempt + 1))
    raise RuntimeError("unreachable download retry state")


def _json_resource(url: str, cache_name: str):
    return json.loads(_download(url, cache_name).decode("utf-8"))


def _number(value: str) -> str:
    return str(int(float(value))) if float(value).is_integer() else value


def _month_ranges(indices) -> str:
    ranges = []
    start = previous = indices[0]
    for current in indices[1:] + [None]:
        if current is not None and current == previous + 1:
            previous = current
            continue
        ranges.append(f"{start}月" if start == previous else f"{start}–{previous}月")
        if current is not None:
            start = previous = current
    return "、".join(ranges)


def _months(html: str) -> str:
    indices = [int(match) for match in re.findall(
        r'class="bar pk"[^>]*>.*?<em>(\d{1,2})</em>', html, re.S)]
    if not indices:
        match = re.search(r"recorded most in ([^.]+?) \(Northern Hemisphere\)", html)
        if match:
            month_names = ["January", "February", "March", "April", "May", "June",
                           "July", "August", "September", "October", "November", "December"]
            indices = [month_names.index(name) + 1 for name in month_names
                       if re.search(rf"\b{name}\b", match.group(1))]
    indices = sorted(set(index for index in indices if 1 <= index <= 12))
    if not indices:
        return MISSING
    return _month_ranges(indices) + "记录最多（北半球）"


COUNTRIES = {
    "China": "中国", "United States": "美国", "Singapore": "新加坡",
    "Thailand": "泰国", "Malaysia": "马来西亚", "Vietnam": "越南",
    "Laos": "老挝", "South Korea": "韩国", "Taiwan": "中国台湾",
    "Hong Kong": "中国香港", "Japan": "日本", "India": "印度",
    "Indonesia": "印度尼西亚", "Australia": "澳大利亚", "Canada": "加拿大",
    "Mexico": "墨西哥", "Brazil": "巴西", "United Kingdom": "英国",
    "France": "法国", "Germany": "德国", "Spain": "西班牙",
    "Portugal": "葡萄牙", "Italy": "意大利", "Netherlands": "荷兰",
    "New Zealand": "新西兰", "South Africa": "南非", "Argentina": "阿根廷",
    "Chile": "智利", "Colombia": "哥伦比亚", "Peru": "秘鲁",
    "Ecuador": "厄瓜多尔", "Costa Rica": "哥斯达黎加", "Panama": "巴拿马",
    "Philippines": "菲律宾", "Saint Pierre and Miquelon": "圣皮埃尔和密克隆群岛",
}


def _places(html: str) -> str:
    match = re.search(r"most often recorded in ([^.]+)\.", html)
    if match:
        names = [part.strip() for part in re.split(r",| and ", match.group(1)) if part.strip()]
        if names:
            return "、".join(COUNTRIES.get(name, name) for name in names) + "记录较多"
    match = re.search(r"最常(?:在|于)([^<。]+)", html)
    if not match:
        return MISSING
    known = set(COUNTRIES.values())
    names = []
    for part in match.group(1).split("、"):
        part = part.strip()
        if not part:
            continue
        left, separator, right = part.partition("和")
        if separator and right in known:
            names.extend((left, right))
        else:
            names.append(part)
    if not names:
        return MISSING
    return "、".join(names) + "记录较多"


def _length_mass(html: str):
    length = re.search(r"about\s*≈?([0-9.]+)\s*cm\s*long", html)
    mass = re.search(r"weighs around\s*([0-9.]+)\s*g", html)
    if not length:
        length = re.search(r"Length\s*≈?\s*([0-9.]+)\s*cm", html)
    if not mass:
        mass = re.search(r"Weight\s*≈?\s*([0-9.]+)\s*g", html)
    if not length:
        length = re.search(r"体长[^0-9]{0,12}([0-9.]+)\s*厘米", html)
    if not mass:
        mass = re.search(r"体重[^0-9]{0,12}([0-9.]+)\s*克", html)
    length_text = f"约{_number(length.group(1))}厘米" if length else MISSING
    mass_text = f"约{_number(mass.group(1))}克" if mass else MISSING
    return length_text, mass_text


def _authority_year(authority: str) -> str:
    match = re.search(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)", authority or "")
    return match.group(1) if match else MISSING


def metadata_for(recognition: Recognition, species_row: dict,
                 sticker_row: dict, album_html: str) -> dict:
    names = species_row.get("names", {})
    authority = species_row.get("authority", MISSING)
    sticker_license = sticker_row.get("license", "")
    sticker_credit = "Bird Album / huashu-bird-sticker"
    if sticker_license:
        sticker_credit += f", {sticker_license.replace('-', ' ')}"
    elif "https://creativecommons.org/licenses/by/4.0/" in album_html:
        sticker_credit += ", CC BY 4.0"
    local_names = _local_chinese_names()
    local_zh = local_names[recognition.species_index] if 0 <= recognition.species_index < len(local_names) else ""
    return {
        "formatVersion": 3,
        "mapVersion": recognition.map_version,
        "zh": names.get("zh-Hans") or local_zh or recognition.english_name,
        "scientific": species_row.get("scientificName", recognition.scientific_name),
        "matchScientific": recognition.scientific_name,
        "authority": authority,
        "authorityYear": _authority_year(authority),
        "speciesIndex": recognition.species_index,
        "stickerCrc": "",
        "sourceSnapshot": DATA_SNAPSHOT,
        "stickerCredit": sticker_credit,
        "sourceCredit": ("Lyrebird / SHA5B, CC BY-NC-SA 4.0; "
                         "https://github.com/sha5b/Lyrebird; " + (sticker_row.get("page") or MISSING)),
    }


def read_wav_mono(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != 48000 or wav.getsampwidth() != 2:
            raise ValueError("WAV must be 48 kHz, 16-bit PCM")
        channels = wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    if channels == 1:
        return frames
    if channels == 2:
        from array import array
        return array("h", frames)[::2].tobytes()
    raise ValueError("WAV must be mono or stereo")


def audio_input_mode():
    return os.environ.get("PERCH_AUDIO_INPUT", "device").lower()


def uses_external_audio():
    return audio_input_mode() in ("dji", "mac")


def host_online_payload():
    return b"host-audio-external" if uses_external_audio() else b"host-online"


def external_audio_device():
    default = ":Wireless Mic Rx" if audio_input_mode() == "dji" else ":MacBook Pro麦克风"
    return os.environ.get("PERCH_AVFOUNDATION_DEVICE", default)


def capture_external_pcm():
    if not uses_external_audio():
        return None
    device = external_audio_device()
    with tempfile.NamedTemporaryFile(suffix=".wav") as handle:
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "avfoundation", "-i", device,
            "-t", "4", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", handle.name,
        ], check=True, capture_output=True, timeout=20)
        pcm = read_wav_mono(Path(handle.name))
    if len(pcm) < PCM_BYTES:
        raise RuntimeError(f"{audio_input_mode().upper()} recording shorter than 3 seconds")
    return pcm[:PCM_BYTES]


def recognition_from_predictions(predictions) -> Recognition:
    rows = predictions.to_structured_array()
    if not len(rows):
        raise RuntimeError("BirdNET returned no predictions")
    mapping = load_map()
    candidates = []
    for row in rows:
        species_name = str(row["species_name"])
        scientific, separator, english = species_name.partition("_")
        if not separator:
            english = scientific
        candidates.append({
            "scientific_name": scientific,
            "english_name": english,
            "confidence": float(row["confidence"]),
            "species_index": lookup_species_index(scientific, mapping),
        })
    eligible = []
    for candidate in candidates:
        if normalize_scientific(candidate["scientific_name"]) in NON_BIRD_LABELS:
            continue
        if (candidate["species_index"] >= 0 or
                has_complete_species_resources(candidate["scientific_name"])):
            eligible.append(candidate)
    if eligible:
        highest = max(candidate["confidence"] for candidate in eligible)
        close = [candidate for candidate in eligible if highest - candidate["confidence"] <= 0.02]
        chinese = [candidate for candidate in close if has_china_distribution(candidate["scientific_name"])]
        selected = max(chinese or close, key=lambda candidate: candidate["confidence"])
    else:
        selected = candidates[0]
    return Recognition(selected["scientific_name"], selected["english_name"],
                       selected["confidence"], selected["species_index"],
                       mapping["mapVersion"], candidates)


def _write_pcm_wav(path: Path, pcm: bytes):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(pcm)


def recognize_pcm(pcm: bytes) -> Recognition:
    if len(pcm) != PCM_BYTES:
        raise ValueError(f"expected {PCM_BYTES} PCM bytes, got {len(pcm)}")
    global MODEL
    if MODEL is None:
        import birdnet
        print("birdnet: model loading", flush=True)
        MODEL = birdnet.load("acoustic", "2.4", "tf", library="litert")
        print("birdnet: model ready", flush=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        path = Path(handle.name)
        _write_pcm_wav(path, pcm)
    try:
        predictions = MODEL.predict(str(path), top_k=5, n_workers=1,
                                    default_confidence_threshold=0.0)
        return recognition_from_predictions(predictions)
    finally:
        path.unlink(missing_ok=True)


def recognize_long_pcm(pcm: bytes) -> Recognition:
    if len(pcm) < PCM_BYTES:
        raise RuntimeError("External recording shorter than 3 seconds")
    best = None
    step = PCM_BYTES // 2
    for offset in range(0, len(pcm) - PCM_BYTES + 1, step):
        result = recognize_pcm(pcm[offset:offset + PCM_BYTES])
        if best is None or result.confidence > best.confidence:
            best = result
    return best


def save_recording_diagnostics(pcm: bytes, recognition, directory=None):
    root = Path(directory) if directory is not None else Path(os.environ.get(
        "PERCH_DIAGNOSTICS_DIR", ROOT / ".superpowers" / "birdnet-diagnostics"))
    root.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("%Y%m%dT%H%M%S.%f")
    wav_path = root / f"{stem}.wav"
    json_path = root / f"{stem}.json"
    _write_pcm_wav(wav_path, pcm)
    selected = None
    if recognition is not None:
        selected = {
            "scientific_name": recognition.scientific_name,
            "english_name": recognition.english_name,
            "confidence": recognition.confidence,
            "species_index": recognition.species_index,
            "map_version": recognition.map_version,
        }
    payload = {
        "recording": wav_path.name,
        "selected": selected,
        "candidates": recognition.candidates if recognition is not None else [],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return wav_path, json_path


def _safe_name(scientific_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", scientific_name)


def make_cache(scientific_name: str, output_root=None, source_root=None) -> dict:
    mapping = load_map()
    species_index = lookup_species_index(scientific_name, mapping)
    if source_root is None:
        index = _json_resource(STICKERS_URL, "stickers.json")
        species_document = _json_resource(SPECIES_URL, "species.json")
    else:
        source_root = Path(source_root)
        index = json.loads((source_root / "data" / "stickers.json").read_text(encoding="utf-8"))
        species_document = json.loads((source_root / "data" / "species.json").read_text(encoding="utf-8"))
    species_row, sticker_row = resolve_species_resources(scientific_name, species_document, index)
    page = sticker_row.get("page", "")
    album_url = page.replace("birdalbum.com/birds/", "birdalbum.com/zh/birds/") if page else ""
    album_html = "" if source_root is not None else (
        _download(album_url, f"{_safe_name(scientific_name)}.html").decode("utf-8") if album_url else "")
    recognition = Recognition(scientific_name, species_row.get("names", {}).get("en", scientific_name),
                              0.0, species_index, mapping["mapVersion"])
    metadata = metadata_for(recognition, species_row, sticker_row, album_html)
    if source_root is not None:
        snapshot = (source_root / "data" / "species.json").read_bytes() + (source_root / "data" / "stickers.json").read_bytes()
        metadata["sourceSnapshot"] = f"local-{hashlib.sha256(snapshot).hexdigest()}"
    pixels = ((source_root / sticker_row["file"]).read_bytes() if source_root is not None
              else _download(f"{DATA_ROOT}/{sticker_row['file']}", _safe_name(sticker_row["file"]))) if sticker_row.get("file") else b""
    rgb565 = rgb565_from_webp(pixels) if pixels else b""
    metadata["stickerCrc"] = f"{zlib.crc32(rgb565) & 0xFFFFFFFF:08x}"
    validate_complete_metadata(metadata, rgb565)

    directory = Path(output_root) if output_root else CACHE_ROOT / "birds"
    directory = directory / _safe_name(scientific_name)
    directory.mkdir(parents=True, exist_ok=True)
    sticker_path = directory / "sticker.rgb565"
    meta_path = directory / "meta.txt"
    sticker_path.write_bytes(rgb565)
    meta_path.write_text("\n".join(f"{key}={str(value).replace(chr(10), ' ')}"
                                     for key, value in metadata.items()) + "\n", encoding="utf-8")
    return {"directory": directory, "sticker": sticker_path, "meta": meta_path,
            "metadata": metadata, "albumHtml": album_html, "stickerWebp": pixels}


def _voice_reference_text():
    value = os.environ.get("PERCH_VOICE_REFERENCE_TEXT", "")
    if not value:
        return None
    text = Path(value).read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError("voice reference text is empty")
    return text


def make_landing_approach(previous_runway=None):
    runways = ["01", "02", "03", "04"]
    if previous_runway in runways:
        runways.remove(previous_runway)
    return {
        "runway": secrets.choice(runways),
        "altitudeM": 30 + secrets.randbelow(151),
        "distanceKm": round(0.4 + secrets.randbelow(22) / 10, 1),
        "groundSpeedKt": 18 + secrets.randbelow(15),
        "windDirection": secrets.choice(("东", "南", "西", "北", "东南", "东北", "西南", "西北")),
        "windSpeedMps": 1 + secrets.randbelow(6),
    }


def save_live_narration(recognition, recipe, reference):
    directory = Path(os.environ.get("PERCH_NARRATION_DIR", CACHE_ROOT / "narrations"))
    directory.mkdir(parents=True, exist_ok=True)
    session = recipe["sessionNonce"]
    timestamp = datetime.now().astimezone()
    filename = (f"{timestamp:%Y%m%d-%H%M%S}-{_safe_name(session)[:8]}-"
                f"{_safe_name(recognition.scientific_name)}.txt")
    path = directory / filename
    approach = recipe["approach"]
    text = "\n".join([
        f"生成时间: {timestamp.isoformat(timespec='seconds')}",
        f"鸟种: {recognition.english_name}",
        f"学名: {recognition.scientific_name}",
        f"BirdNET置信度: {recognition.confidence:.4f}",
        f"会话: {session}",
        f"阳台{approach['runway']}号跑道",
        f"高度: {approach['altitudeM']}米",
        f"进近距离: {approach['distanceKm']:.1f}公里",
        f"地速: {approach['groundSpeedKt']}节",
        f"风: {approach['windDirection']}风{approach['windSpeedMps']}米每秒",
        "",
        "VoxCPM2实际合成文案:",
        reference["narration"],
        "",
    ])
    path.write_text(text, encoding="utf-8")
    print(f"narration saved: {path}", flush=True)
    return path


class DeviceAborted(Exception):
    pass


class SerialBirdnetHost:
    transport = "serial"

    def __init__(self, port_name):
        import serial
        from birdnet_protocol import (
            ABORT, ACK, CACHE_QUERY, CALL_QUERY, DETAIL_PROGRESS, DETAIL_QUERY, WORLD_QUERY,
            MEDIA_QUERY, FILE_BEGIN, FILE_DATA, FILE_END, LOG, NACK,
            REC_DATA, REC_END, REC_START, RESULT, FrameReader, pack_ack, pack_frame,
        )
        self.ABORT = ABORT
        self.ACK = ACK
        self.CACHE_QUERY = CACHE_QUERY
        self.DETAIL_QUERY = DETAIL_QUERY
        self.DETAIL_PROGRESS = DETAIL_PROGRESS
        self.CALL_QUERY = CALL_QUERY
        self.WORLD_QUERY = WORLD_QUERY
        self.MEDIA_QUERY = MEDIA_QUERY
        self.FILE_BEGIN = FILE_BEGIN
        self.FILE_DATA = FILE_DATA
        self.FILE_END = FILE_END
        self.LOG = LOG
        self.NACK = NACK
        self.REC_DATA = REC_DATA
        self.REC_END = REC_END
        self.REC_START = REC_START
        self.RESULT = RESULT
        self.pack_ack = pack_ack
        self.pack_frame = pack_frame
        self.transport = os.environ.get("PERCH_TRANSPORT", "serial").lower()
        if self.transport in ("wifi", "udp"):
            host = os.environ.get("PERCH_WIFI_HOST", "perch.local")
            port = int(os.environ.get("PERCH_WIFI_PORT", "8765"))
            self.serial = UdpSerial(host, port) if self.transport == "udp" else WifiSerial(host, port)
        else:
            self.serial = serial.Serial(port_name, int(os.environ.get("PERCH_SERIAL_BAUD", "115200")),
                                        timeout=0.02, exclusive=True)
        self.serial.dtr = False
        self.serial.rts = True
        time.sleep(0.15)
        self.serial.rts = False
        self.serial.reset_input_buffer()
        self.serial.dtr = True
        self.reader = FrameReader()
        self._wifi_generation = None
        self.queue = []
        self.transaction = secrets.randbelow(0xFFFFFFFE) + 1 if self.transport == "udp" else 0
        self._last_runway = None
        self._live_timing = None
        self.rec_transaction = None
        self.rec_size = 0
        self.rec_expected_sequence = 1
        self.pcm = bytearray()
        self.manual_process = None
        self.manual_path = None

    def next_transaction(self):
        self.transaction = (self.transaction + 1) & 0xFFFFFFFF
        if self.transaction == 0:
            self.transaction = 1
        return self.transaction

    def announce_host(self):
        try:
            self.write_frame(self.LOG, 0, 0, host_online_payload())
        except RuntimeError as exc:
            print(f"UDP keepalive deferred: {exc}; will retry", flush=True)
        self._last_udp_announce = time.monotonic()

    def next_frame(self, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            generation = getattr(self.serial, "generation", None)
            if generation is not None and generation != self._wifi_generation:
                self._wifi_generation = generation
                self.reader = type(self.reader)()
                if self.transport == "udp":
                    self.announce_host()
            if self.transport == "udp" and time.monotonic() - getattr(
                    self, "_last_udp_announce", 0) >= 5:
                self.announce_host()
            if self.queue:
                return self.queue.pop(0)
            data = self.serial.read(65535 if self.transport == "udp" else max(1, self.serial.in_waiting))
            if data:
                self.queue.extend(self.reader.feed(data))
        return None

    def send_ack(self, frame, error=0, offset=None):
        if offset is None:
            offset = len(self.pcm)
        self.serial.write(self.pack_ack(self.ACK, frame.transaction, frame.type,
                                        frame.sequence, offset, error))

    def send_nack(self, frame, error, offset=None):
        if offset is None:
            offset = len(self.pcm)
        print(f"HOST NACK: type={frame.type} transaction={frame.transaction} "
              f"sequence={frame.sequence} expected={self.rec_expected_sequence} error={error}", flush=True)
        self.serial.write(self.pack_ack(self.NACK, frame.transaction, frame.type,
                                        frame.sequence, offset, error))

    def wait_ack(self, transaction, original_type, sequence, offset, timeout=30, accepted_offsets=None):
        offsets = (offset,) if accepted_offsets is None else accepted_offsets
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.next_frame(max(0.01, deadline - time.monotonic()))
            if frame is None:
                break
            if frame.type == self.ABORT:
                raise DeviceAborted("device aborted transaction")
            if frame.type == self.LOG:
                self.handle_device_log(frame)
                continue
            if frame.type not in (self.ACK, self.NACK):
                continue
            if frame.transaction != transaction or len(frame.payload) != 8:
                continue
            original, acknowledged_sequence, acknowledged_offset, error = struct.unpack(
                "<BHIB", frame.payload)
            if original == original_type and acknowledged_sequence == sequence and acknowledged_offset in offsets:
                if frame.type == self.NACK:
                    raise RuntimeError(f"NACK type={original_type} sequence={sequence} error={error}")
                if error:
                    raise RuntimeError(f"ACK error type={original_type} error={error}")
                return error
        raise TimeoutError(f"ACK timeout type={original_type} sequence={sequence} offset={offset}")

    def handle_rec_start(self, frame):
        if len(frame.payload) != 12:
            self.send_nack(frame, 1)
            return
        sample_rate, total_bytes, _crc = struct.unpack("<III", frame.payload)
        if sample_rate != 48000 or total_bytes != PCM_BYTES:
            self.send_nack(frame, 1)
            return
        self.rec_transaction = frame.transaction
        self.rec_size = total_bytes
        print(f"HOST REC_START: transaction={frame.transaction}", flush=True)
        self.rec_expected_sequence = 1
        self.pcm = bytearray()
        self.send_ack(frame, offset=0)

    def handle_rec_data(self, frame):
        if frame.sequence == 1:
            print(f"HOST REC_DATA: transaction={frame.transaction} sequence=1", flush=True)
        if frame.transaction != self.rec_transaction:
            self.send_nack(frame, 1)
            return
        if frame.sequence < self.rec_expected_sequence:
            self.send_ack(frame)
            return
        if frame.sequence != self.rec_expected_sequence or len(self.pcm) + len(frame.payload) > self.rec_size:
            self.send_nack(frame, 2)
            return
        self.pcm.extend(frame.payload)
        self.rec_expected_sequence += 1
        self.send_ack(frame)

    def handle_rec_end(self, frame):
        expected_crc = struct.unpack("<I", frame.payload)[0] if len(frame.payload) == 4 else None
        valid = (frame.transaction == self.rec_transaction and
                 frame.sequence == self.rec_expected_sequence and
                 len(self.pcm) == self.rec_size and expected_crc == zlib.crc32(self.pcm) & 0xFFFFFFFF)
        if not valid:
            self.send_nack(frame, 3)
            self.rec_transaction = None
            return
        self.send_ack(frame, offset=len(self.pcm))
        pcm = bytes(self.pcm)
        self.rec_transaction = None
        if uses_external_audio():
            return
        self.process_recording(pcm)

    def query_cache(self, recognition):
        transaction = self.next_transaction()
        name = _safe_name(recognition.scientific_name).encode("ascii")[:47]
        map_version = recognition.map_version.encode("ascii")[:64]
        payload = name.ljust(48, b"\0") + map_version.ljust(65, b"\0")
        self.serial.write(self.pack_frame(self.CACHE_QUERY, transaction, 0, payload))
        try:
            self.wait_ack(transaction, self.CACHE_QUERY, 0, 0,
                          accepted_offsets=(0, RGB565_BYTES))
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"cache miss: {error}", flush=True)
            return False

    def query_detail(self, scientific_name, map_version, recipe_version):
        if not re.fullmatch(r"[0-9a-f]{16}", recipe_version):
            raise ValueError("invalid detail recipeVersion")
        transaction = self.next_transaction()
        name = _safe_name(scientific_name).encode("ascii")[:47]
        mapping = map_version.encode("ascii")[:64]
        recipe = recipe_version.encode("ascii")
        payload = name.ljust(48, b"\0") + mapping.ljust(65, b"\0") + recipe
        self.serial.write(self.pack_frame(self.DETAIL_QUERY, transaction, 0, payload))
        try:
            self.wait_ack(transaction, self.DETAIL_QUERY, 0, 0)
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"detail cache miss: {error}", flush=True)
            return False

    def query_call(self, scientific_name, map_version, recording_version):
        if not re.fullmatch(r"[0-9a-f]{16}", recording_version):
            raise ValueError("invalid recordingVersion")
        transaction = self.next_transaction()
        name = _safe_name(scientific_name).encode("ascii")[:47]
        mapping = map_version.encode("ascii")[:64]
        recording = recording_version.encode("ascii")
        payload = name.ljust(48, b"\0") + mapping.ljust(65, b"\0") + recording
        self.serial.write(self.pack_frame(self.CALL_QUERY, transaction, 0, payload))
        try:
            self.wait_ack(transaction, self.CALL_QUERY, 0, 0)
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"call cache miss: {error}", flush=True)
            return False

    def query_world(self, expected_crc):
        transaction = self.next_transaction()
        self.serial.write(self.pack_frame(self.WORLD_QUERY, transaction, 0,
                                        struct.pack("<I", expected_crc & 0xFFFFFFFF)))
        try:
            self.wait_ack(transaction, self.WORLD_QUERY, 0, 0)
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"world cache miss: {error}", flush=True)
            return False

    def query_media(self, kind, expected_crc):
        transaction = self.next_transaction()
        payload = bytes([kind]) + struct.pack("<I", expected_crc & 0xFFFFFFFF)
        self.serial.write(self.pack_frame(self.MEDIA_QUERY, transaction, 0, payload))
        try:
            self.wait_ack(transaction, self.MEDIA_QUERY, 0, 0)
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"media cache miss: kind={kind} {error}", flush=True)
            return False

    def send_detail_progress(self, recipe_version, phase, percent):
        if not re.fullmatch(r"[0-9a-f]{16}", recipe_version):
            raise ValueError("invalid detail recipeVersion")
        if not 0 <= phase <= 255 or not 0 <= percent <= 100:
            raise ValueError("invalid detail progress")
        payload = bytes([phase, percent]) + recipe_version.encode("ascii")
        self.serial.write(self.pack_frame(
            self.DETAIL_PROGRESS, self.next_transaction(), 0, payload))

    def send_live_detail(self, recipe_version, payload):
        if not re.fullmatch(r"[0-9a-f]{16}", recipe_version):
            raise ValueError("invalid live session")
        transaction = self.next_transaction()
        self.send_with_ack(LIVE_DETAIL, transaction, 0, 0, payload)

    def write_frame(self, frame_type, transaction, sequence, payload, flags=0):
        frame = self.pack_frame(frame_type, transaction, sequence, payload, flags)
        if getattr(self, "transport", "serial") in ("wifi", "udp"):
            if self.serial.write(frame) != len(frame):
                raise RuntimeError(f"short datagram write type={frame_type}")
            return
        for offset in range(0, len(frame), 64):
            part = frame[offset:offset + 64]
            if self.serial.write(part) != len(part):
                raise RuntimeError(f"short serial write type={frame_type} offset={offset}")

    def send_with_ack(self, frame_type, transaction, sequence, offset, payload,
                      flags=0, batch=None, ack_timeout=None):
        if self.transport != "udp":
            if batch is not None:
                raise ValueError("batch retransmission is only valid for UDP")
            self.write_frame(frame_type, transaction, sequence, payload, flags)
            self.wait_ack(transaction, frame_type, sequence, offset)
            return
        timeout = (float(os.environ.get("PERCH_UDP_ACK_TIMEOUT", "1"))
                   if ack_timeout is None else float(ack_timeout))
        retries = int(os.environ.get("PERCH_UDP_RETRIES", "3"))
        if timeout <= 0 or not 0 <= retries <= 10:
            raise ValueError("invalid UDP ACK timeout or retry limit")
        frames = batch if batch is not None else [(sequence, payload, flags)]
        for attempt in range(retries + 1):
            try:
                for item_sequence, item_payload, item_flags in frames:
                    self.write_frame(frame_type, transaction, item_sequence,
                                     item_payload, item_flags)
                self.wait_ack(transaction, frame_type, sequence, offset, timeout=timeout)
                return
            except (TimeoutError, RuntimeError) as error:
                if attempt == retries:
                    raise
                print(f"UDP retry: type={frame_type} sequence={sequence} "
                      f"attempt={attempt + 2}/{retries + 1} error={error}", flush=True)

    def send_file(self, kind, scientific_name, path, recipe_version=None):
        started = time.monotonic()
        detail = kind in DETAIL_FILE_KINDS
        if detail and (not isinstance(recipe_version, str) or
                       not re.fullmatch(r"[0-9a-f]{16}", recipe_version)):
            raise ValueError("detail file requires a 16-digit recipeVersion")
        if not detail and recipe_version is not None:
            raise ValueError("legacy sticker/meta cannot carry a recipeVersion")
        data = Path(path).read_bytes()
        print(f"sending file: kind={kind} bytes={len(data)}", flush=True)
        crc = zlib.crc32(data) & 0xFFFFFFFF
        transaction = self.next_transaction()
        name = _safe_name(scientific_name).encode("ascii")[:47]
        payload = bytes([kind]) + name.ljust(48, b"\0") + struct.pack("<II", len(data), crc)
        if detail:
            payload += recipe_version.encode("ascii")
        self.send_with_ack(self.FILE_BEGIN, transaction, 0, 0, payload)
        udp = self.transport == "udp"
        chunk_size = int(os.environ.get("PERCH_UDP_CHUNK" if udp else "PERCH_FILE_CHUNK",
                                        "1200" if udp else "256"))
        if not 256 <= chunk_size <= 8192:
            raise ValueError("file chunk must be between 256 and 8192")
        batch_size = int(os.environ.get("PERCH_ACK_BATCH", "4"))
        if not 1 <= batch_size <= 4:
            raise ValueError("PERCH_ACK_BATCH must be between 1 and 4")
        pipelined_ack = os.environ.get("PERCH_ACK_ASYNC", "1") == "1"
        sequence = 0
        udp_batch = []
        for offset in range(0, len(data), chunk_size):
            chunk = data[offset:offset + chunk_size]
            ack_required = (sequence + 1) % batch_size == 0 or offset + len(chunk) == len(data)
            if udp:
                udp_batch.append((sequence, chunk, int(ack_required)))
                if ack_required:
                    self.send_with_ack(self.FILE_DATA, transaction, sequence,
                                       offset + len(chunk), chunk, batch=udp_batch)
                    udp_batch = []
            else:
                self.write_frame(self.FILE_DATA, transaction, sequence, chunk, int(ack_required))
                if ack_required and not pipelined_ack:
                    self.wait_ack(transaction, self.FILE_DATA, sequence, offset + len(chunk))
                elif ack_required:
                    self.next_frame(0.05)
            if sequence % 32 == 0:
                print(f"file progress: kind={kind} offset={offset + len(chunk)}/{len(data)}", flush=True)
            sequence += 1
        self.send_with_ack(self.FILE_END, transaction, sequence, len(data), struct.pack("<I", crc))
        print(f"file complete: kind={kind} bytes={len(data)} "
              f"elapsed={time.monotonic() - started:.3f}s", flush=True)

    def send_result(self, recognition, cache_status, detail_status=1, recipe_version="",
                    recording_version=""):
        if recipe_version and not re.fullmatch(r"[0-9a-f]{16}", recipe_version):
            raise ValueError("invalid detail recipeVersion")
        if recording_version and not re.fullmatch(r"[0-9a-f]{16}", recording_version):
            raise ValueError("invalid recordingVersion")
        transaction = self.next_transaction()
        lines = [
            f"scientific={recognition.scientific_name}",
            f"en={recognition.english_name}",
            f"confidence={recognition.confidence:.8f}",
            f"speciesIndex={recognition.species_index}",
            f"mapVersion={recognition.map_version}",
            f"cacheStatus={cache_status}",
            f"detailStatus={detail_status}",
        ]
        if recipe_version:
            lines.append(f"recipeVersion={recipe_version}")
        if recording_version:
            lines.append(f"recordingVersion={recording_version}")
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        if len(payload) > 2048:
            raise ValueError("result too large")
        if self.transport == "udp":
            self.send_with_ack(RESULT, transaction, 0, 0, payload)
        else:
            self.serial.write(self.pack_frame(RESULT, transaction, 0, payload))

    def start_manual_capture(self):
        if not uses_external_audio():
            return
        self.cancel_manual_capture()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            self.manual_path = Path(handle.name)
        device = external_audio_device()
        self.manual_process = subprocess.Popen([
            "ffmpeg", "-y", "-v", "error", "-f", "avfoundation", "-i", device,
            "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(self.manual_path),
        ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        print(f"{audio_input_mode()}: manual recording started", flush=True)

    def cancel_manual_capture(self):
        process = getattr(self, "manual_process", None)
        path = getattr(self, "manual_path", None)
        self.manual_process = None
        self.manual_path = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        if path is not None:
            Path(path).unlink(missing_ok=True)

    def stop_manual_capture(self):
        process = self.manual_process
        path = self.manual_path
        self.manual_process = None
        self.manual_path = None
        self._begin_timing()
        if process is None or path is None:
            print("manual: missing capture begin; reporting capture error", flush=True)
            self._timing_finish("capture_error", force=True)
            try:
                self.send_result(Recognition("Capture error", "Capture error", 0.0, -1, ""), 1)
            except Exception as send_error:
                print(f"manual recording result error: {send_error}", flush=True)
            return
        faulthandler.dump_traceback_later(20, repeat=False)
        try:
            try:
                print(f"{audio_input_mode()}: capture communicate start", flush=True)
                process.communicate(b"q", timeout=15)
                print(f"{audio_input_mode()}: capture communicate done", flush=True)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            print(f"{audio_input_mode()}: wav decode start", flush=True)
            pcm = read_wav_mono(path)
            print(f"{audio_input_mode()}: wav decode done bytes={len(pcm)}", flush=True)
            print(f"{audio_input_mode()}: inference start bytes={len(pcm)}", flush=True)
            faulthandler.dump_traceback_later(20, repeat=False)
            recognition = recognize_long_pcm(pcm)
            faulthandler.cancel_dump_traceback_later()
            print(f"{audio_input_mode()}: inference complete", flush=True)
            self.deliver_recording(pcm, recognition)
        except Exception as error:
            print(f"manual recording error: {error}", flush=True)
            self._timing_finish("capture_error", force=True)
            try:
                self.send_result(Recognition("Capture error", "Capture error", 0.0, -1, ""), 1)
            except Exception as send_error:
                print(f"manual recording result error: {send_error}", flush=True)
        finally:
            faulthandler.cancel_dump_traceback_later()
            path.unlink(missing_ok=True)

    def _begin_timing(self):
        previous = getattr(self, "_live_timing", None)
        if previous is not None:
            previous.finish("aborted", force=True)
        self._live_timing = SessionTiming(output_dir=CACHE_ROOT / "narrations")

    def _timing_mark(self, event, **metadata):
        trace = getattr(self, "_live_timing", None)
        if trace is not None:
            trace.mark(event, **metadata)

    def _timing_set_session(self, session, approach, chinese_name):
        trace = getattr(self, "_live_timing", None)
        if trace is not None:
            trace.set_session(session, approach, chinese_name=chinese_name)

    def _timing_finish(self, outcome, *, force=False):
        trace = getattr(self, "_live_timing", None)
        if trace is not None:
            return trace.finish(outcome, force=force)
        return False

    def handle_device_log(self, frame):
        message = frame.payload.decode("utf-8", errors="replace")
        if frame.flags & 1:
            self.send_ack(frame, offset=0)
        print(message, flush=True)
        if message in ("app: manual record begin", "app: manual record end",
                       "app: manual record cancel"):
            command = (frame.transaction, message)
            if frame.transaction and getattr(self, "_last_manual_command", None) == command:
                print("manual: duplicate control ignored", flush=True)
                return
            self._last_manual_command = command
        if message == "detail: live playback start":
            self._timing_mark("playback_start")
            self._timing_finish("playing")
        elif message.startswith("detail: sliced render "):
            match = re.match(r"detail: sliced render (\d+) ms", message)
            if match:
                self._timing_mark("detail_render", render_ms=int(match.group(1)))
        if message == "app: manual record begin":
            self.start_manual_capture()
        elif message == "app: manual record end":
            self.stop_manual_capture()
        elif message == "app: manual record cancel":
            self.cancel_manual_capture()

    def process_recording(self, pcm):
        self._begin_timing()
        pcm = capture_external_pcm() or pcm
        try:
            print(f"host: inference start bytes={len(pcm)}", flush=True)
            faulthandler.dump_traceback_later(20, repeat=False)
            recognition = recognize_pcm(pcm)
            faulthandler.cancel_dump_traceback_later()
            print("host: inference complete", flush=True)
        except Exception:
            save_recording_diagnostics(pcm, None)
            self._timing_finish("recognition_error", force=True)
            raise
        finally:
            faulthandler.cancel_dump_traceback_later()
        self.deliver_recording(pcm, recognition)

    def _detail_recipe(self, recognition):
        reference_text = _voice_reference_text()
        voice_value = os.environ.get("PERCH_VOICE_REFERENCE", "")
        if not voice_value:
            raise RuntimeError("PERCH_VOICE_REFERENCE is required for bird detail")
        voice_reference = Path(voice_value)
        if not voice_reference.is_file():
            raise RuntimeError("authorized voice reference is missing")
        world_path = Path(os.environ.get("PERCH_WORLD_IMAGE", CACHE_ROOT / "birds" / "world.rgb565"))
        world = world_path.read_bytes()
        if len(world) != 480 * 192 * 2:
            raise RuntimeError("shared world RGB565 must be 184320 bytes")
        recipe = {
            "formatVersion": 1,
            "mapVersion": recognition.map_version,
            "dataSnapshot": DATA_SNAPSHOT,
            "narrationModel": NARRATION_MODEL,
            "voiceModel": VOICE_MODEL,
            "generatorVersion": "1",
            "voiceReferenceSha256": hashlib.sha256(voice_reference.read_bytes()).hexdigest(),
            "worldSha256": hashlib.sha256(world).hexdigest(),
            "worldCrc": zlib.crc32(world) & 0xFFFFFFFF,
        }
        if reference_text is not None:
            recipe["voiceReferenceTextSha256"] = hashlib.sha256(reference_text.encode("utf-8")).hexdigest()
        return recipe, world_path

    def _v12_recipe(self, recognition):
        recipe, world_path = self._detail_recipe(recognition)
        recipe.update({
            "formatVersion": 2,
            "structureVersion": "migration-tower-1",
            "generatorVersion": "10",
            "generatedAt": date.today().isoformat(),
        })
        return recipe, world_path

    def _live_recipe(self, recognition):
        recipe, world_path = self._v12_recipe(recognition)
        approach = make_landing_approach(self._last_runway)
        self._last_runway = approach["runway"]
        recipe.update({
            "formatVersion": 3,
            "structureVersion": "balcony-landing-1",
            "generatorVersion": "11",
            "sessionNonce": uuid.uuid4().hex[:16],
            "generatedAt": datetime.now().isoformat(timespec="seconds"),
            "approach": approach,
        })
        return recipe, world_path

    def prepare_v12(self, recognition):
        version = ""
        stage = "recipe"
        try:
            recipe, world_path = self._v12_recipe(recognition)
            version = v12_recipe_version(recipe)
            self.send_detail_progress(version, 0, 5)
            static_ready = self.query_detail(
                recognition.scientific_name, recognition.map_version, version)
            world_ready = self.query_world(recipe["worldCrc"])
            if static_ready and world_ready:
                self.send_detail_progress(version, 5, 50)
                self.send_detail_progress(version, 5, 100)
                return 0, version

            pack = None
            if not static_ready:
                self.send_detail_progress(version, 1, 20)
                scientific = _safe_name(recognition.scientific_name)
                stage = "metadata"
                cached = make_cache(scientific)
                stage = "minicpm"
                reference = generate_bird_reference(cached["metadata"])
                self.send_detail_progress(version, 2, 40)
                stage = "voxcpm2"
                narration_pcm = synthesize_voxcpm2(
                    reference["narration"], Path(os.environ["PERCH_VOICE_REFERENCE"]),
                    reference_text=_voice_reference_text())
                stage = "package"
                pack = build_v12_pack(
                    scientific, reference, narration_pcm, CACHE_ROOT / "birds", recipe,
                    dependencies={"make_cache": lambda _name: cached})
                if pack.recipe_version != version:
                    raise RuntimeError("V1.2 package recipe differs from static query")
                self.send_detail_progress(version, 2, 65)
                stage = "transfer"
                for kind, filename in (
                    (FILE_DETAIL_STICKER, "sticker.rgb565"),
                    (FILE_MAP, "map.bin"),
                    (FILE_PROFILE, "profile.txt"),
                    (FILE_NARRATION, "narration.wav"),
                ):
                    self.send_file(kind, recognition.scientific_name,
                                   pack.directory / filename, version)
                self.send_file(FILE_PACKAGE, recognition.scientific_name,
                               pack.package_manifest, version)
            if not world_ready:
                self.send_detail_progress(version, 3, 78)
                self.send_file(FILE_WORLD, recognition.scientific_name, world_path, version)
                update_v12_world_crc(
                    CACHE_ROOT / "birds" / _safe_name(recognition.scientific_name),
                    recipe["worldCrc"], recipe.get("worldSha256", ""))
            if not static_ready:
                self.send_detail_progress(version, 4, 95)
                self.send_file(FILE_DETAIL, recognition.scientific_name,
                               pack.root_pointer, version)
            self.send_detail_progress(version, 5, 100)
            return 0, version
        except DeviceAborted:
            raise
        except Exception as error:
            print(f"V1.2 stage={stage} failed: {error}", flush=True)
            print(f"V1.2 resource error: {error}", flush=True)
            return 3, version

    def prepare_live(self, recognition):
        version = ""
        stage = "recipe"
        self._timing_mark("prepare_start")
        try:
            recipe, _world_path = self._live_recipe(recognition)
            version = v12_recipe_version(recipe)
            self.send_detail_progress(version, 1, 20)
            stage = "minicpm"
            cached = make_cache(_safe_name(recognition.scientific_name))
            self._timing_set_session(recipe["sessionNonce"], recipe["approach"],
                                     cached["metadata"].get("zh", ""))
            reference = generate_landing_reference(cached["metadata"], recipe["approach"])
            self._timing_mark("minicpm")
            stage = "live-detail"
            save_live_narration(recognition, recipe, reference)
            payload = build_live_detail_payload(reference, version)
            self.send_live_detail(version, payload)
            self._timing_mark("detail_ack")
            self.live_reference = reference
            self.live_version = version
            return 0, version
        except DeviceAborted:
            raise
        except Exception as error:
            print(f"LIVE stage={stage} failed: {error}", flush=True)
            print(f"LIVE resource error: {error}", flush=True)
            return 3, version

    def stream_live_narration(self):
        started = time.monotonic()
        self._timing_mark("vox_start")
        version = self.live_version
        transaction = self.next_transaction()
        sequence = 0
        size = 0
        crc = 0
        pending = bytearray()
        udp_batch = []
        chunk_size = int(os.environ.get("PERCH_UDP_CHUNK", "1200")) if self.transport == "udp" else 8192
        if not 256 <= chunk_size <= 8192:
            raise ValueError("live audio chunk must be between 256 and 8192")
        first_chunk = True
        self.send_detail_progress(version, 2, 40)
        try:
            self.send_with_ack(LIVE_AUDIO_BEGIN, transaction, 0, 0,
                               version.encode("ascii") + struct.pack("<IBBH", 22050, 1, 16, 0),
                               ack_timeout=float(os.environ.get("PERCH_UDP_LIVE_BEGIN_TIMEOUT", "6")))

            def send_chunk(chunk, final):
                nonlocal sequence, size, crc, first_chunk, udp_batch
                for offset in range(0, len(chunk), chunk_size):
                    part = bytes(chunk[offset:offset + chunk_size])
                    last = final and offset + len(part) == len(chunk)
                    ack_required = last or (sequence + 1) % 4 == 0
                    if self.transport == "udp":
                        udp_batch.append((sequence, part, int(ack_required)))
                        if ack_required:
                            self.send_with_ack(LIVE_AUDIO_DATA, transaction, sequence,
                                               size + len(part), part, batch=udp_batch)
                            udp_batch = []
                    else:
                        self.write_frame(LIVE_AUDIO_DATA, transaction, sequence, part, int(ack_required))
                        if ack_required and os.environ.get("PERCH_ACK_ASYNC", "1") != "1":
                            self.wait_ack(transaction, LIVE_AUDIO_DATA, sequence, size + len(part))
                        elif ack_required:
                            self.next_frame(0.05)
                    size += len(part)
                    crc = zlib.crc32(part, crc) & 0xFFFFFFFF
                    if first_chunk:
                        first_chunk = False
                        self._timing_mark("first_chunk")
                        self.send_detail_progress(version, 2, 65)
                        print(f"live first chunk: bytes={size} elapsed={time.monotonic() - started:.3f}s",
                              flush=True)
                    sequence += 1

            def on_pcm(pcm):
                pending.extend(pcm)
                while len(pending) >= chunk_size:
                    chunk = bytes(pending[:chunk_size])
                    del pending[:chunk_size]
                    send_chunk(chunk, False)

            result = stream_voxcpm2(
                self.live_reference["narration"], Path(os.environ["PERCH_VOICE_REFERENCE"]),
                on_pcm=on_pcm, reference_text=_voice_reference_text())
            if pending:
                send_chunk(bytes(pending), True)
            if result["bytes"] != size or result["frames"] != size // 2 or result["crc"] != f"{crc:08x}":
                raise RuntimeError("live audio byte/frame/CRC mismatch")
            self.send_with_ack(LIVE_AUDIO_END, transaction, sequence, size,
                               struct.pack("<III", size, size // 2, crc))
            self._timing_mark("stream_complete")
            self._timing_finish("playing")
            print(f"live stream complete: bytes={size} elapsed={time.monotonic() - started:.3f}s",
                  flush=True)
            return 0
        except DeviceAborted:
            raise
        except Exception as error:
            print(f"LIVE audio stage failed: {error}", flush=True)
            try:
                self.write_frame(self.ABORT, self.next_transaction(), 0, b"")
            except Exception:
                pass
            return 3

    def deliver_recording(self, pcm, recognition):
        trace = getattr(self, "_live_timing", None)
        if trace is not None:
            trace.set_recognition(recognition)
        self._timing_mark("birdnet")
        save_recording_diagnostics(pcm, recognition)
        summary = dict(recognition.__dict__)
        summary.pop("candidates", None)
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        cache_status = 1
        if recognition.confidence >= 0.60:
            if not self.query_cache(recognition):
                try:
                    cached = make_cache(recognition.scientific_name)
                    sticker_size = cached["sticker"].stat().st_size
                    if sticker_size != RGB565_BYTES:
                        raise RuntimeError(f"invalid sticker size {sticker_size}")
                    self.send_file(FILE_STICKER, recognition.scientific_name, cached["sticker"])
                    self.send_file(FILE_META, recognition.scientific_name, cached["meta"])
                    cache_status = 0
                except Exception as error:
                    cache_status = 4 if "error=4" in str(error) else 3
                    print(f"resource error: {error}", flush=True)
            else:
                cache_status = 0
        self._timing_mark("cache")
        detail_status = 1
        detail_recipe = ""
        if cache_status == 0:
            detail_status, detail_recipe = self.prepare_live(recognition)
        self.send_result(recognition, cache_status, detail_status, detail_recipe)
        if detail_status != 0:
            outcome = "low_confidence" if recognition.confidence < 0.60 else "detail_unavailable"
            self._timing_finish(outcome, force=True)
        elif self.stream_live_narration() != 0:
            self._timing_finish("audio_failed", force=True)

    def run(self):
        while True:
            frame = self.next_frame()
            if frame is None:
                print("waiting for device...", flush=True)
                continue
            try:
                if frame.type == self.REC_START:
                    self.handle_rec_start(frame)
                elif frame.type == self.REC_DATA:
                    self.handle_rec_data(frame)
                elif frame.type == self.REC_END:
                    self.handle_rec_end(frame)
                elif frame.type == self.ABORT:
                    raise DeviceAborted("device aborted")
                elif frame.type == self.LOG:
                    self.handle_device_log(frame)
            except DeviceAborted:
                self.cancel_manual_capture()
                self.rec_transaction = None
                self.rec_size = 0
                self.rec_expected_sequence = 1
                self.pcm = bytearray()
                print("device transaction aborted; listening again", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", help="48 kHz mono WAV to identify")
    parser.add_argument("--cache", action="store_true", help="also generate sticker/meta cache")
    parser.add_argument("--listen", action="store_true", help="listen for PBRD/1 device recordings")
    parser.add_argument("--port", default="/dev/cu.usbmodem3101")
    args = parser.parse_args()
    if args.listen:
        SerialBirdnetHost(args.port).run()
        return
    if not args.self_test:
        parser.error("--self-test is required unless --listen is used")
    result = recognize_pcm(read_wav_mono(Path(args.self_test)))
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
    if args.cache and result.confidence >= 0.60:
        print(json.dumps(make_cache(result.scientific_name), ensure_ascii=False,
                         default=str, indent=2))


if __name__ == "__main__":
    main()
