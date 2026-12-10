#!/usr/bin/env python3
from pathlib import Path
import struct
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


header = read("include/audio.h")
source = read("src/audio_es8311.cpp")
for declaration in (
    "using AudioStreamReader = size_t (*)(void* context, uint8_t* destination, size_t bytes);",
    "audioStreamStart", "audioStreamPause", "audioStreamStop", "audioStreamBusy",
    "audioStreamPositionFrames", "audioStreamError", "audioStreamFinished", "audioStreamOwnedBy",
):
    require(declaration in header, f"audio.h lacks {declaration}")
for state in ("s_streamReader", "s_streamContext", "s_streamActive",
              "s_streamFinished", "s_streamPosition", "s_streamError"):
    require(state in source, f"audio stream lacks state {state}")
require(source.count("xTaskCreatePinnedToCore") == 1,
        "PCM must reuse the existing audioTask rather than adding an I2S writer")
require("syrinxRender" in source, "existing syrinx render path must remain")
require("received / 4" in source or "received / (2 * sizeof(int16_t))" in source,
        "stream position must advance in stereo frames")
require("s_streamPosition += frames" in source,
        "stream position must advance after successful I2S output")
require("received == 0" in source and "s_streamFinished = true" in source,
        "EOF must finish without replaying the previous buffer")
require("received > blockBytes" in source and "received % 4" in source,
        "reader must reject oversized and non-frame-aligned results")
require("memset" in source, "short reads must zero the remainder of the DMA buffer")
require("finishStream(1)" in source and "s_streamError = 2" in source,
        "read and bus errors must use distinct public codes")

start = body(source, "bool audioStreamStart")
require("audioRestorePlayback" in start, "stream start must restore the playback bus")
for token in ("audio: output enable failed ready=", "s_idleAck", "s_tx != nullptr",
              "s_playbackNeedsRestore", "s_lastWriteStatus"):
    require(token in start, f"output-enable diagnostics must expose the real failure state: {token}")
restore = body(source, "bool audioRestorePlayback")
require("reconfigurePlaybackBus" in restore and "i2s_del_channel(s_tx)" not in restore,
        "playback recovery must reuse the allocated TX DMA channel")
bus = body(source, "static bool reconfigurePlaybackBus()")
require("audioReleaseMicrophone" in bus and "i2s_channel_reconfig_std_clock(s_tx" in bus,
        "playback recovery must release RX and restore the persistent TX clock")
require("i2s_channel_reconfig_std_slot" not in bus,
        "runtime recovery must never reallocate the TX slot DMA")
require("ESP_ERR_INVALID_STATE" in source,
        "an already stopped channel must not make subsequent playback recovery fail permanently")
require("s_streamPosition = 0" in start and "s_streamError = 0" in start,
        "new streams must reset position and error")
require("audioSetRunning(true)" in start, "stream start must enable audio output")
require("enum class AudioStreamEffect : uint8_t { NONE, RADIO };" in header,
        "audio streams must expose NONE and RADIO effect modes")
require("AudioStreamEffect effect = AudioStreamEffect::NONE" in header,
        "existing click and syrinx callers must default to unprocessed audio")
require("s_streamEffect = effect;" in start and "radioEffectReset(s_radioState);" in start,
        "every stream start must select its mode and reset the radio state")
require("radioEffectApply(s_radioState, out, BLOCK_LEN);" in source,
        "the existing stream writer must apply the selected radio effect")
require("if (!error && s_streamEffect == AudioStreamEffect::RADIO)" in source and
        "radioEffectEnd(s_radioState" in source,
        "only natural radio EOF may emit the ending receiver click")
transition = read("src/transition_audio.cpp")
require("audioStreamStart(readTransition, nullptr, AudioStreamEffect::RADIO)" in transition,
        "tower linking narration must use the radio effect")
player = read("src/detail_player.cpp")
require("audioStreamStart(detailAudioRead, nullptr, AudioStreamEffect::RADIO)" in player,
        "detail tower narration must use the radio effect")

pause = body(source, "void audioStreamPause")
require("audioSetRunning(false)" in pause and "audioSetRunning(true)" in pause,
        "pause/resume must reuse the existing output gate")
require("s_streamPosition = 0" not in pause, "pause/resume must not reset the stream position")

stop = body(source, "bool audioStreamStop")
require("if (!waitAudioIdle())" in stop and "stream stop idle timeout" in stop,
        "stop timeout must leave the current reader and position alive")
require("s_streamReader = nullptr" in stop and "return true" in stop,
        "successful stop must clear the reader and report success")
require("bool audioStreamStop" in header, "audioStreamStop must report stop-timeout failure")
silence = body(source, "void audioEnterSafeSilence")
require("if (!waitAudioIdle()) return;" in silence,
        "safe silence must not clear the active reader after an idle timeout")
for signature in ("bool audioStreamStop", "void audioEnterSafeSilence"):
    section = body(source, signature)
    require("if (!s_streamReader && !s_streamActive && !s_running)" in section,
            f"{signature} must be idempotent after playback is already silent")
    require(section.find("if (!s_streamReader && !s_streamActive && !s_running)") <
            section.find("waitAudioIdle"),
            f"{signature} must skip redundant stop work before waiting for the writer")
    for token in ("s_streamActive = false", "s_streamPosition = 0",
                  "digitalWrite(board::PA_CTRL, LOW)"):
        require(token in section, f"{signature} lacks {token}")
    require("es8311_voice_mute" not in section,
            f"{signature} must use the PA gate without runtime codec I2C")
    require("waitAudioIdle" in section, f"{signature} must stop the writer before clearing the source")
require("s_i2s.end();" not in silence and "s_ready = false;" not in silence,
        "normal safe silence must keep the I2S bus allocated instead of forcing repeated init failures")
require("s_streamReader ||" in start,
        "a loaded reader must prevent another stream from starting after stop-timeout")

busy = body(source, "bool audioStreamBusy")
require("s_streamActive" in busy, "busy must report the loaded stream rather than wall time")
position = body(source, "uint32_t audioStreamPositionFrames")
require("return s_streamPosition" in position, "position must expose output frames")
error = body(source, "uint32_t audioStreamError")
require("return s_streamError" in error, "stream errors must be readable")

click = read("src/click_sound.cpp")
click_h = read("include/click_sound.h")
require("clickSoundBusy" in click and "clickSoundBusy" in click_h,
        "detail replay needs to query whether the click PCM is still playing")
click_play = body(click, "bool clickSoundPlay")
require("audioStreamStop" in click_play and click_play.find("audioStreamStop") < click_play.find("click_pcm_start"),
        "click must stop the previous stream before resetting embedded PCM")
require("audioStreamStart(clickAudioRead, (void*)click_pcm_start)" in click_play,
        "click must own the embedded reader context")
click_tick = body(click, "void clickSoundTick")
require("audioStreamFinished" in click_tick and "audioStreamOwnedBy(click_pcm_start)" in click_tick,
        "click close must distinguish natural EOF from stop-timeout")
require("s_stopFault = true" in click_play,
        "a failed stop must latch an explicit fault instead of leaving an unmarked stale click")
require("s_stopFault && !audioStreamBusy()" in click_tick,
        "only an explicitly failed stop may force stale click cleanup after the stream becomes inactive")
require("audioStreamError() || audioStreamFinished() || !audioStreamOwnedBy(click_pcm_start)" in click_tick,
        "natural EOF and ownership changes must retain their normal safe-close behavior")
require("s_sdfat" not in click and "sdLock" not in click and "s_clickFile" not in click,
        "embedded click must not access the SD card")
pcm = (ROOT / "assets/media/click.pcm").read_bytes()
samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
first_audible = next((index for index, value in enumerate(samples) if abs(value) >= 500), None)
require(first_audible is not None and first_audible / 2 / 22050 <= 0.010,
        "button feedback must reach an audible transient within 10 ms")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("audio stream checks passed: one I2S writer, sample clock, pause/resume, EOF and safe silence")
