#!/usr/bin/env python3
import os
from pathlib import Path
import zlib

from bird_detail_pack import _normalize, _resample, _wav_bytes
from modelbest_clients import synthesize_voxcpm2

FILE_TOWER_TRANSITION = 17
TRANSITION_VERSION = "0000000000000003"
TRANSITION_TEXT = "候鸟航班，杭州塔台正在与你建立联络，请保持收听。"
ROOT = Path(__file__).resolve().parents[1]
TRANSITION_CACHE = ROOT / ".superpowers" / "birdnet-cache" / "voice" / "tower-transition-v3.wav"


def _voice_reference_text():
    value = os.environ.get("PERCH_VOICE_REFERENCE_TEXT", "")
    if not value:
        return None
    text = Path(value).read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError("voice reference text is empty")
    return text


def build_transition_wav(pcm: bytes) -> bytes:
    return _wav_bytes(_normalize(_resample(pcm, 48000) * 0.85))


def ensure_transition_audio(host) -> bool:
    try:
        if not TRANSITION_CACHE.exists():
            pcm = synthesize_voxcpm2(
                TRANSITION_TEXT, Path(os.environ["PERCH_VOICE_REFERENCE"]),
                reference_text=_voice_reference_text())
            TRANSITION_CACHE.parent.mkdir(parents=True, exist_ok=True)
            TRANSITION_CACHE.write_bytes(build_transition_wav(pcm))
        crc = zlib.crc32(TRANSITION_CACHE.read_bytes()) & 0xFFFFFFFF
        if host.query_media(FILE_TOWER_TRANSITION, crc):
            return True
        host.send_file(FILE_TOWER_TRANSITION, "transition", TRANSITION_CACHE, TRANSITION_VERSION)
        return True
    except Exception as error:
        print(f"transition audio error: {error}", flush=True)
        return False
