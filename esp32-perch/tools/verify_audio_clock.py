#!/usr/bin/env python3
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def text(path):
    file = ROOT / path
    if not file.exists():
        failures.append(f"missing {path}")
        return ""
    return file.read_text(encoding="utf-8")


def function_body(source, signature):
    start = source.find(signature)
    if start < 0:
        return ""
    brace = source.find("{", start + len(signature))
    if brace < 0:
        return ""
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[brace + 1:index]
    return ""


board = text("include/board_config.h")
require(re.search(r"I2S_DIN\s*=\s*10\s*;", board) is not None, "ES7210 DIN must be GPIO10")
require(re.search(r"I2S_MCLK\s*=\s*42\s*;", board) is not None, "shared MCLK must be GPIO42")
require(re.search(r"I2S_BCLK\s*=\s*9\s*;", board) is not None, "shared BCLK must be GPIO9")
require(re.search(r"I2S_LRCK\s*=\s*45\s*;", board) is not None, "shared LRCK must be GPIO45")

audio_h = text("include/audio.h")
for declaration in ("audioEnterSafeSilence", "audioRestorePlayback",
                    "audioConfigureMicrophone", "audioMicrophoneRead",
                    "audioMicrophoneLastError"):
    require(declaration in audio_h, f"audio.h lacks {declaration}")
require(re.search(r"BIRDNET_RESULT_VOLUME\s+0\.5f", audio_h) is not None,
        "result volume must remain 0.5")

audio = text("src/audio_es8311.cpp")
require(re.search(r"CODEC_VOLUME\s+85", audio) is not None, "codec volume must remain 85")
for token in ("static i2s_chan_handle_t s_tx = nullptr;",
              "static i2s_chan_handle_t s_rx = nullptr;"):
    require(token in audio, f"audio lacks explicit channel ownership: {token}")
require("I2SClass" not in audio,
        "audio must use the IDF channel API so RX can be released without destroying TX")
startup = function_body(audio, "static bool startPlaybackBus()")
for token in ("i2s_new_channel(&channelConfig, &s_tx, nullptr)",
              "i2s_channel_init_std_mode(s_tx", "i2s_channel_enable(s_tx)"):
    require(token in startup, f"persistent playback startup lacks {token}")
release = function_body(audio, "static bool audioReleaseMicrophone()")
for token in ("i2s_channel_disable(s_rx)", "i2s_del_channel(s_rx)", "s_rx = nullptr"):
    require(token in release, f"microphone cleanup lacks {token}")
playback = function_body(audio, "static bool reconfigurePlaybackBus()")
for token in ("audioReleaseMicrophone", "i2s_channel_reconfig_std_clock(s_tx",
              "i2s_channel_enable(s_tx)"):
    require(token in playback, f"playback restore lacks {token}")
require("i2s_channel_reconfig_std_slot" not in playback and "i2s_del_channel(s_tx)" not in playback,
        "playback restore must preserve the TX slot DMA and channel")
require("static bool s_playbackNeedsRestore = false;" in audio,
        "playback must track whether microphone use actually changed the shared bus")
require("if (!s_playbackNeedsRestore && s_tx) return true;" in playback,
        "an already correct playback bus must skip redundant disable/reconfigure/enable")
require(playback.find("if (!s_playbackNeedsRestore && s_tx) return true;") <
        playback.find("i2s_channel_disable(s_tx)"),
        "the no-op playback guard must precede any channel disable")
require("s_playbackNeedsRestore = true;" in function_body(audio, "bool audioConfigureMicrophone("),
        "microphone configuration must mark the playback clock for restoration")
restore = function_body(audio, "bool audioRestorePlayback()")
for stage in ("restore begin", "codec ready", "bus ready", "silence ready", "restore done"):
    require(f'Serial.println("audio: {stage}")' in restore,
            f"diagnostic {stage} must stay on serial instead of the critical UDP path")
require('linkLog("audio: restore' not in restore,
        "playback restore must not flood UDP with five diagnostic packets per button press")
require("s_playbackNeedsRestore = false;" in startup and
        "s_playbackNeedsRestore = false;" in playback,
        "successful playback configuration must clear the restoration requirement")
write_pcm = function_body(audio, "static size_t writePcm(")
require("portMAX_DELAY" not in write_pcm and "pdMS_TO_TICKS(250)" in write_pcm,
        "audio output must have a bounded 250 ms I2S write timeout instead of an indefinite wait")
microphone = function_body(audio, "bool audioConfigureMicrophone(")
for token in ("i2s_channel_disable(s_tx)",
              "i2s_new_channel(&channelConfig, nullptr, &s_rx)",
              "i2s_channel_init_std_mode(s_rx", "i2s_channel_enable(s_rx)",
              "I2S_SLOT_MODE_MONO", "I2S_STD_SLOT_LEFT"):
    require(token in microphone, f"on-demand microphone setup lacks {token}")
safe = function_body(audio, "void audioEnterSafeSilence()")
restore = function_body(audio, "bool audioRestorePlayback()")
if audio:
    require(bool(safe), "audioEnterSafeSilence is missing")
    require(bool(restore), "audioRestorePlayback is missing")
if safe:
    for token in ("s_running = false", "waitAudioIdle", "syrinxPanic", "writeSilence",
                  "digitalWrite(board::PA_CTRL, LOW)"):
        require(token in safe, f"safe silence lacks {token}")
    require(safe.find("s_running = false") < safe.find("writeSilence"),
            "render must stop before priming silence")
    require("s_i2s.end();" not in safe and "s_ready = false;" not in safe,
            "normal safe silence must keep the playback bus allocated")
if restore:
    require("reconfigurePlaybackBus" in restore, "restore must use the 22.05 kHz playback bus helper")
    require("writeSilence" in restore, "restore must prime silence")
    require("es8311_voice_mute" not in restore,
            "normal playback restore must not wait on the codec I2C lock")
    require("digitalWrite(board::PA_CTRL, LOW)" in restore, "restore must leave PA off")
    require("audioSetRunning(true)" not in restore, "restore must not auto-start audible playback")
    require("s_i2s.end();" not in restore and "i2s_del_channel(s_tx)" not in restore,
            "restore must reuse the allocated TX DMA channel after microphone capture")
    require("audioReleaseMicrophone" in playback and
            "i2s_channel_reconfig_std_clock" in playback and
            "i2s_channel_reconfig_std_slot" not in playback,
            "restore must release RX, then change only the persistent TX clock")
for signature in ("static void audioFault(", "static void finishStream(",
                  "void audioSetRunning(", "void audioEnterSafeSilence(",
                  "bool audioRestorePlayback("):
    operation = function_body(audio, signature)
    require("es8311_voice_mute" not in operation,
            f"{signature} must use the PA hardware gate without runtime codec I2C")
require("es8311_voice_mute(s_codec, true)" not in audio,
        "the codec must stay unmuted while the PA controls audible output")
codec_init = function_body(audio, "static bool codecInit()")
require("es8311_voice_mute(s_codec, false)" in codec_init,
        "codec initialization must unmute once while PA_CTRL is still low")

mic_h = text("include/mic_input.h")
require("micRecordWindow" in mic_h, "mic_input.h lacks micRecordWindow")
require("micWindowBuffer" in mic_h, "mic_input.h lacks reusable window buffer")
require("void (*onProgress)()" in mic_h, "recording must accept a radar progress callback")
require("288000" in mic_h, "microphone window must be 288000 bytes")

mic = text("src/mic_input.cpp")
record = function_body(mic, "size_t micRecordWindow(")
if mic:
    require("#define GAIN_33DB 10" in mic,
            "ES7210 baseline gain must remain the verified 33 dB value 10")
    require("regWrite(0x02, 0x81)" in mic,
            "ES7210 clock setup must restore the verified baseline after the A/B experiment")
    require("regWrite(0x06, 0x04)" in mic,
            "ES7210 power-down register must restore the verified baseline after the A/B experiment")
    for token in ("MIC_SAMPLE_RATE", "GAIN_33DB", "MALLOC_CAP_SPIRAM",
                  "heap_caps_malloc", "WARMUP_MS", "s_raw[i]", "audioEnterSafeSilence",
                  "audioRestorePlayback"):
        require(token in mic, f"mic input lacks {token}")
    require(mic.count("heap_caps_malloc") == 1, "window allocation must have one call site")
    require("s_window == nullptr" in mic, "window must be allocated only once")
if record:
    require(record.find("audioEnterSafeSilence") < record.find("audioConfigureMicrophone"),
            "safe silence must precede shared-bus microphone configuration")
    require(record.count("goto finish") >= 3, "all recording failures must share the restore path")
    require("finish:" in record, "recording needs one cleanup path")
    require(record.rfind("audioRestorePlayback") > record.find("finish:"),
            "cleanup must restore 22.05 kHz playback or safe silence")
    require("audioMicrophoneRead" in record and "audioMicrophoneLastError" in record,
            "microphone reads must use the audio-owned RX channel")
    require("bytes / sizeof(int16_t)" in record and "s_raw[i]" in record,
            "on-demand RX must provide the verified 48 kHz left-channel mono stream")
    require("I2SClass" not in mic and "s_rxReady" not in mic and
            "s_rx.begin" not in record and "s_rx.end" not in record,
            "microphone must never create, begin or end a second I2S bus")
    require("onProgress();" in record, "recording must service the radar while RX is blocked")

font = text("src/chinese_text.cpp")
font_begin = function_body(font, "void chineseTextBegin()")
width = function_body(font, "int chineseTextWidth(")
require("s_widthCacheText" in width and "s_widthCacheWeight" in width and "strcmp" in width,
        "repeated text measurement must reuse identical text/size/weight without changing glyph advances")
require("uint16_t* s_pixels = nullptr;" in font and
        "uint16_t s_pixels[480 * 64]" not in font,
        "the 61440-byte font bitmap must not occupy static internal RAM")
require("heap_caps_malloc(480 * 64 * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)" in font_begin,
        "the font bitmap must be allocated from PSRAM once during initialization")
galaxy = text("src/galaxy.cpp")
galaxy_init = function_body(galaxy, "void galaxyInit(")
require("static Trail* s_trail = nullptr;" in galaxy and
        "static Trail s_trail[TRAIL_TAGS]" not in galaxy,
        "the galaxy trail array must not occupy static internal RAM")
require("heap_caps_malloc(TRAIL_TAGS * sizeof(Trail), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)" in galaxy_init,
        "galaxy trails must be allocated from PSRAM once during initialization")
require("if (!s_trail) return;" in function_body(galaxy, "void galaxyReset()"),
        "galaxy reset must safely reject an unavailable PSRAM trail buffer")

platform = text("platformio.ini")
require(re.search(r"LYREBIRD_MIC_TEST=0", platform) is not None,
        "microphone hardware test path must be disabled by default")

main = text("src/main.cpp")
require("appBirdnetSetup" in main and "appBirdnetLoop" in main,
        "main must delegate microphone capture and playback to the BirdNET app")
app = text("src/app_birdnet.cpp")
require("app: manual record begin" in app and "app: manual record end" in app,
        "BirdNET app must delegate bounded manual capture to the DJI host")
require("linkSendPcm" in app,
        "the default board microphone must upload its PCM; host DJI tests cover the separate override")
require("chorusSetSlot(result.speciesIndex + 1)" in app,
        "playback must select the matched species past the all-birds slot")
require("chorusSetMode(MODE_CHORUS)" in app,
        "playback must reuse V1.0 single-species chorus timing")
require("audioSetVolume(BIRDNET_RESULT_VOLUME)" in app, "playback must restore 50% volume")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("audio clock checks passed: ES7210, one-time PCM buffer, safe restore, disabled test path")
