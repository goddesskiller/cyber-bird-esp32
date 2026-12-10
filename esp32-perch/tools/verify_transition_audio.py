#!/usr/bin/env python3
from pathlib import Path
import os
import sys
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("PERCH_VOICE_REFERENCE", "/voice")

failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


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


cache_h = (ROOT / "include/bird_cache.h").read_text(encoding="utf-8")
cache = (ROOT / "src/bird_cache.cpp").read_text(encoding="utf-8")
link = (ROOT / "src/birdnet_link.cpp").read_text(encoding="utf-8")
require('Serial.printf("linkLog:' not in link and 'link: client accepted' not in link
        and 'link: client stop' not in link,
        "temporary per-frame link diagnostics must not remain in the clean flow")
app = (ROOT / "src/app_birdnet.cpp").read_text(encoding="utf-8")
player = (ROOT / "src/detail_player.cpp").read_text(encoding="utf-8")
bridge = (ROOT / "tools/birdnet_bridge.py").read_text(encoding="utf-8")
require("CACHE_FILE_TOWER_TRANSITION = 17" in cache_h, "media kind 17 declaration is missing")
require("tower.wav" in cache and "tower.part" in cache, "tower media paths are missing")
require("kind <= CACHE_FILE_TOWER_TRANSITION" in link, "FILE_BEGIN must accept the tower media kind")
require("FILE_TOWER_TRANSITION = 17" in bridge, "host tower media kind is missing")
require("ensure_transition_audio" in bridge, "optional transition preparation helper must remain available")
run = bridge[bridge.find("    def run(self):"):]
require("ensure_transition_audio(self)" not in run,
        "startup must enter the listen loop without blocking on optional transition media")
require("s_transitionAt" not in app,
        "AI radar must not schedule transition narration; it belongs only to the linking page")
require("transitionAudioPlay" not in body(app, "void finishManualRecording"),
        "the second button must only enter AI, not play the linking narration")
start = body(player, "bool detailPlayerStart")
require("detailPlayerShowLinking" not in start, "detail start must not enter the obsolete black linking page")
require("detailPlayerPrepareLinking" not in player, "obsolete linking bitmap preparation must be removed")
setup = body(app, "void appBirdnetSetup")
require("detailPlayerPrepareLinking();" not in setup and "transitionAudioPrepare();" in setup,
        "setup must keep local transition PCM without preparing a black linking bitmap")
device = (ROOT / "src/transition_audio.cpp").read_text(encoding="utf-8")
device_h = (ROOT / "include/transition_audio.h").read_text(encoding="utf-8")
require("transitionAudioPrepare" in device and "transitionAudioPrepare" in device_h,
        "transition PCM setup preparation interface is missing")
play = body(device, "bool transitionAudioPlay")
require("heap_caps_malloc" in device and "memcpy(destination" in device,
        "transition playback must read PCM from PSRAM rather than the SD card")
require("s_sdfat.open" not in play and "s_file.read" not in play,
        "transition playback must not reopen or stream the WAV from TF")
require("transitionAudioStop" in body(player, "bool startNarration"),
        "formal narration must stop the transition stream first")
require('if (!audioStreamBusy() && !audioStreamStop()) return false;' in play and
        play.find("audioStreamStop()") < play.find("audioStreamStart"),
        "transition must close a naturally finished click reader before starting its PCM")
require("s_transitionStarted = transitionAudioPlay();" in app,
        "a failed transition start must remain retryable on the next detail progress")
require("s_transitionStarted = true;\n            transitionAudioPlay();" not in app,
        "transition success must not be marked before the audio stream actually starts")
require(0 <= bridge.find("self.send_detail_progress(version, 2, 65)") < bridge.find("for kind, filename in ("),
        "host must signal the transfer phase before sending narration resources")

try:
    import transition_audio
    import wave
    import zlib
except Exception as error:
    failures.append(f"transition_audio import failed: {error}")
else:
    pcm = b"".join((-1000).to_bytes(2, "little", signed=True) if index % 2 else
                   (1000).to_bytes(2, "little", signed=True) for index in range(4800))
    try:
        wav_data = transition_audio.build_transition_wav(pcm)
        with wave.open(str(ROOT / ".superpowers" / "transition-test.wav"), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(22050)
            handle.writeframes(wav_data)
        with wave.open(str(ROOT / ".superpowers" / "transition-test.wav"), "rb") as handle:
            require(handle.getframerate() == 22050, "transition WAV must be 22050 Hz")
            require(handle.getnchannels() == 2, "transition WAV must be stereo")
            require(handle.getsampwidth() == 2, "transition WAV must be 16-bit")
        require("已识别" not in transition_audio.TRANSITION_TEXT,
                "transition text must not claim recognition before BirdNET returns")
        require(transition_audio.TRANSITION_TEXT == "候鸟航班，杭州塔台正在与你建立联络，请保持收听。",
                "transition text must establish the tower-to-flight link approved by the user")
        require(transition_audio.TRANSITION_CACHE.name == "tower-transition-v3.wav",
                "transition cache must force the HiFi/speed version to regenerate")
    except Exception as error:
        failures.append(f"transition WAV generation failed: {error}")
    else:
        class DummyHost:
            query_media = mock.Mock(return_value=True)
            send_file = mock.Mock()

        host = DummyHost()
        with mock.patch.object(transition_audio, "TRANSITION_CACHE") as cache_path:
            cache_path.exists.return_value = True
            cache_path.read_bytes.return_value = wav_data
            with mock.patch("transition_audio.synthesize_voxcpm2") as speech:
                result = transition_audio.ensure_transition_audio(host)
        require(result is True, "an exact tower cache hit must succeed")
        speech.assert_not_called()
        host.send_file.assert_not_called()
        host.query_media.assert_called_once_with(
            transition_audio.FILE_TOWER_TRANSITION, zlib.crc32(wav_data) & 0xFFFFFFFF)

        class MissingHost:
            query_media = mock.Mock(return_value=False)
            send_file = mock.Mock()

        missing = MissingHost()
        with mock.patch.object(transition_audio, "TRANSITION_CACHE") as cache_path:
            cache_path.exists.return_value = False
            cache_path.read_bytes.return_value = wav_data
            with mock.patch("transition_audio.synthesize_voxcpm2", return_value=pcm) as speech, \
                    mock.patch("transition_audio._voice_reference_text", return_value="完整逐字稿"), \
                    mock.patch("transition_audio.build_transition_wav", return_value=wav_data):
                result = transition_audio.ensure_transition_audio(missing)
        require(result is True, "a missing tower cache must be rebuilt")
        speech.assert_called_once_with(transition_audio.TRANSITION_TEXT,
                                       Path(os.environ["PERCH_VOICE_REFERENCE"]),
                                       reference_text="完整逐字稿")
        missing.send_file.assert_called_once_with(
            transition_audio.FILE_TOWER_TRANSITION, "transition", cache_path, "0000000000000003")

for generated in (ROOT / ".superpowers" / "transition-test.wav",):
    generated.unlink(missing_ok=True)

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("transition audio checks passed: media kind, cache lifecycle, WAV format and linking order")
