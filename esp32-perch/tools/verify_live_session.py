#!/usr/bin/env python3
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def read(path):
    file = ROOT / path
    if not file.exists():
        failures.append(f"missing {path}")
        return ""
    return file.read_text(encoding="utf-8")


def body(source, signature):
    start = source.find(signature)
    if start < 0:
        return ""
    opening = source.find("{", start + len(signature))
    if opening < 0:
        return ""
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1:index]
    return ""


header = read("include/live_session.h")
source = read("src/live_session.cpp")
link = read("src/birdnet_link.cpp")
player = read("src/detail_player.cpp")
app = read("src/app_birdnet.cpp")
protocol = read("tools/birdnet_protocol.py")

require("LIVE_DETAIL = 18" in protocol, "host protocol must define LIVE_DETAIL=18")
for name, value in (("LIVE_AUDIO_BEGIN", 19), ("LIVE_AUDIO_DATA", 20), ("LIVE_AUDIO_END", 21)):
    require(f"{name} = {value}" in protocol, f"host protocol must define {name}")
    require(f"{name} = {value}" in read("include/birdnet_link.h"),
            f"device protocol must define {name}")
require("LIVE_DETAIL = 18" in read("include/birdnet_link.h"), "device protocol must define LIVE_DETAIL=18")
for declaration in ("liveSessionBeginDetail", "liveSessionBeginAudio", "liveSessionWriteAudio",
                    "liveSessionEndAudio", "liveSessionAbortAudio", "liveSessionReady",
                    "liveSessionMatches", "liveSessionMap", "liveSessionProfile", "liveSessionReset"):
    require(declaration in header and declaration in source, f"live session lacks {declaration}")
require("LIVE_DETAIL_HEADER_BYTES = 32" in header, "LIVE_DETAIL must have a fixed 32-byte header")
require("LIVE_SESSION_MAP_MAX = 12 + 7 * 8" in header, "PRTE map must fit 3–7 nodes")
require("heap_caps_malloc" in source and "MALLOC_CAP_SPIRAM" in source,
        "dynamic map/profile must use bounded PSRAM storage")
for forbidden in ("cacheWriter", "/birds/", "profile.txt", "narration.wav", "detail.txt"):
    require(forbidden not in source, f"dynamic live session must not use TF cache: {forbidden}")
begin = body(source, "bool liveSessionBeginDetail")
for token in ("mapSize", "profileSize", "22050", "recordCount", "birdDetailValidateMap",
              "origin=", "destination=", "departureDate=", "narration=", "recordBasis=AI参考，非观测轨迹"):
    require(token in begin, f"LIVE_DETAIL validation lacks {token}")
require("case LIVE_DETAIL:" in link and "liveSessionBeginDetail" in link,
        "link must accept and validate LIVE_DETAIL")
for message in ("LIVE_AUDIO_BEGIN", "LIVE_AUDIO_DATA", "LIVE_AUDIO_END"):
    require(f"case {message}:" in link, f"link must accept {message}")
for token in ("liveSessionBeginAudio", "liveSessionWriteAudio", "liveSessionEndAudio",
              "liveAudioAbort", "ACK_REQUIRED"):
    require(token in link, f"live audio link lacks {token}")
require("sendAck" in body(link, "void handleLiveDetail") and "sendNack" in body(link, "void handleLiveDetail"),
        "LIVE_DETAIL must ACK valid data and NACK invalid data")
require("detailPlayerStartLive" in read("include/detail_player.h") and
        "detailPlayerStartLive" in player and "detailPlayerStartLive" in app,
        "RESULT must enter the live detail player")
start = body(player, "bool startDetail")
for token in ("liveSessionReady", "liveSessionMatches", "cacheReadSticker", "liveSessionMap",
              "liveSessionProfile", "world_rgb565_start"):
    require(token in start, f"live detail start lacks {token}")
for forbidden in ("cacheLookupWorld", "narration.wav", "profile.txt"):
    require(forbidden not in start, f"live detail must not read dynamic TF files: {forbidden}")
require("} else if (cacheLookupDetail" in start,
        "legacy package lookup must remain in the non-live fallback branch")
require("liveSessionReset" in app, "a new recognition must clear the previous live session")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("live session checks passed: bounded LIVE_DETAIL, dynamic PSRAM, identity-only TF and new-session reset")
