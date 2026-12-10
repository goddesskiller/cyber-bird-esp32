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


header = read("include/app_birdnet.h")
source = read("src/app_birdnet.cpp")
for state in ("RADAR_IDLE", "RECORDING", "UPLOADING", "INFERRING", "RESULT", "SAFE_SILENCE"):
    require(state in header, f"missing app state {state}")
for interface in ("appBirdnetSetup", "appBirdnetLoop", "appBirdnetButton"):
    require(interface in header, f"missing {interface}")
    require(interface in source, f"implementation lacks {interface}")
require("app: manual record begin" in source and "app: manual record end" in source,
        "GPIO18 must explicitly start and stop manual DJI capture")
require("app: manual record cancel" in source and "3000" in source,
        "recordings shorter than 3 seconds must cancel before TX")
require("30000" in source, "manual recording must stop automatically after 30 seconds")
require("250" in source, "manual stop must pass through a visible TX preparation phase")
require('#include "mic_input.h"' in source and "micRecordWindow" in body(source, "void finishManualRecording")
        and "linkSendPcm" in body(source, "void finishManualRecording"),
        "the default board microphone must record and upload PCM while DJI remains a host-side override")
require("linkPoll" in source, "app must poll recognition results")
require("linkService();" in body(source, "void appBirdnetLoop"),
        "main loop must service WiFi and mDNS even while idle")
loop_body = body(source, "void appBirdnetLoop")
require("linkService();\n    linkPoll(serviceRadar);" in loop_body,
        "idle radar must answer host cache queries and bound each live/file drain with radar service")
require("serviceRadar();" in body(source, "void appBirdnetLoop"),
        "main loop must share the same throttled radar service")
require("120000" in source, "inference and resource transfer need an independent timeout")
for token in ("s_window", "s_recordStarted", "startAttempt", "finishManualRecording", "linkAbort",
              "宿主断开或识别超时", "资料获取失败", "TF 读写失败", "暂无该鸟合成音"):
    require(token in source, f"manual/resilience path lacks {token}")
require("RadarState state{radarPhase(s_state), s_window" in source,
        "radar must expose the current window counter")
require("case RECORDING: return RadarPhase::REC;" in source,
        "microphone recording must keep the REC status")
require("case UPLOADING: return RadarPhase::AI;" in source,
        "upload and inference must both display AI")
require("RadarPhase::TX" not in source and "RadarPhase::TX" not in read("include/radar_ui.h"),
        "TX must be removed from the radar state machine and phase enum")
require("RadarPhase::LISTEN" not in source,
        "redundant LISTEN status must not reappear during upload")
button = body(source, "void appBirdnetButton")
require("setState(RADAR_IDLE)" in button, "result button must return to radar without recording")
require("radarUiReset" in button, "result-to-radar transition must clear old result text and credits")
require("startAttempt" in button, "button must start a bounded attempt or abort/restart")
require("finishManualRecording" in button, "second GPIO18 press must stop the current recording")

setup = body(source, "void appBirdnetSetup")
require("chorusSetEnabled(false)" in setup, "startup must not auto-play chorus")
require("audioSetRunning(false)" in setup or "audioEnterSafeSilence" in setup,
        "startup must remain silent")
require("linkInit" in setup, "setup must initialize the bounded USB link")
require("INPUT_PULLUP" in setup, "GPIO18 must use the onboard pull-up")
require("radarVideo" not in setup, "startup must use the programmatic radar, not a video")
loop = body(source, "void appBirdnetLoop")
require("buttonsUpdate();" not in loop,
        "touch polling must remain disabled")
require("buttonsBegin();" not in read("src/main.cpp"),
        "touch controller initialization must be disabled; GPIO18 remains independent")

drawing = body(source, "void drawResult")
require("result.confidence < 0.60f" not in drawing and "置信度不足 未播放" not in drawing,
        "a displayed result must not be marked as rejected merely because confidence is below 60 percent")
result = body(source, "void acceptResult")
require("retry next window" not in result and "recordWindow" not in result,
        "low confidence must not restart recording automatically")
require("cacheLookup(result.scientificName, result.mapVersion" in result,
        "result path must verify the complete cache before playback or drawing")
require("status != CACHE_HIT" in result and "setState(RADAR_IDLE)" in result
        and "radarUiReset()" in result,
        "missing or incomplete cache must return to radar instead of showing placeholders")
require(result.find("cacheLookup(result.scientificName") < result.find("chorusSetSlot"),
        "cache validation must happen before playback starts")
require(result.find("status != CACHE_HIT") < result.find("drawResult(result)"),
        "cache failure must return before the result page is drawn")
require("if (result.confidence < 0.60f) {" in result,
        "confidence below 60 percent must take the dedicated LOW CONF path")
for token in ("speciesIndex >= 0", "SPECIES_COUNT",
              "chorusSetSlot", "chorusSetMode(MODE_CHORUS)", "galaxySetSpecies",
              "audioSetVolume(BIRDNET_RESULT_VOLUME)", "audioSetRunning(true)"):
    require(token in result, f"result path lacks {token}")
require("audioEnterSafeSilence" in result, "rejected results must remain silent")
require("linkLog" in result, "device must report whether solo playback started or was rejected")
require("s_resultHasSynthesis = playable" in result,
        "each result must record whether its bounded synthesis canvas is active")
require("chorusSetSlot(result.speciesIndex + 1)" in result,
        "zero-based BirdNET species must map past the all-birds slot to the correct solo species")

for state in ("DETAIL_PREPARING", "DETAIL_PLAYING", "DETAIL_PAUSED"):
    require(state in header, f"missing detail app state {state}")
require('#include "detail_player.h"' in source, "app must use the map/call player")
require("result.detailStatus == 0" in result,
        "complete detail packages must take the detail path before legacy solo")
require("detailPlayerStartLive(result.scientificName, result.mapVersion, result.recipeVersion)" in result,
        "detail start must validate identity and live session through the player")
require(result.find("result.detailStatus == 0") < result.find("chorusSetSlot"),
        "detail playback must be selected before legacy synthesis")
require("detailPlayerError" in result and "drawResult(result)" in result,
        "detail validation failure must retain the V1.1 result fallback")
require("linkTakeDetailProgress" in source and "DETAIL_PREPARING" in source,
        "host progress must enter the detail preparation state")
require("1200000" in source, "detail generation needs a twenty-minute progress-refreshed timeout")
preparing = body(source, "void appBirdnetLoop")
require("linkTakeResult" in preparing and "acceptResult(result)" in preparing,
        "DETAIL_PREPARING must consume both successful and fallback RESULT frames")
require("detailPlayerTick" in body(source, "void appBirdnetLoop"),
        "cached detail playback must continue without the host")
app_loop = body(source, "void appBirdnetLoop")
require("detailProgress.phase == 1" in app_loop and "MiniCPM5" in app_loop,
        "phase 1 must identify the MiniCPM5 generation stage")
require("detailProgress.phase == 2 && detailProgress.percent < 65" in app_loop
        and "VoxCPM2" in app_loop,
        "phase 2 before transfer must identify the VoxCPM2 synthesis stage")
require('"WAV UDP"' not in app_loop and 's_errorDetail = "DETAIL"' not in app_loop,
        "resource transfer and detail completion must preserve the current model-stage label")
require("detailProgress.phase == 5 && detailProgress.percent == 50" in app_loop
        and "CACHE HIT" in app_loop,
        "phase5 percent=50 must identify a static+world cache hit")
require("detailProgress.phase == 5 && detailProgress.percent == 100" not in app_loop,
        "completion progress must not insert an extra DETAIL status")
require("BirdNET" in body(source, "void startAttempt"),
        "a new recognition attempt must identify the BirdNET stage")
require("detailColor" in (ROOT / "include/radar_ui.h").read_text(encoding="utf-8"),
        "RadarState must carry an explicit status color")
require("DETAIL_PLAYER_ERROR" in body(source, "void appBirdnetLoop") and
        "fallback.detailStatus = 3" in body(source, "void appBirdnetLoop"),
        "runtime detail audio failures must fall back to the V1.1 result path")
for signature in ("void startAttempt", "void exitDetail", "void acceptResult"):
    section = body(source, signature)
    require("transitionAudioStop();" in section and "s_transitionStarted = false;" in section,
            f"{signature} must stop and reset the generic transition")
require("detailPlayerPlayNarration" in button and "detailPlayerNextView" not in button,
        "short GPIO18 press must replay narration without changing the map page")
require("1000" in body(source, "void appBirdnetLoop") and "detailPlayerStop" in source,
        "GPIO18 long press >=1000 ms must stop detail playback")
require("s_detailButtonStarted" in body(source, "void appBirdnetLoop") and "s_detailButtonStarted" in source,
        "long press must be measured from the falling edge instead of toggling immediately")
require("setState(RADAR_IDLE)" in source and "radarUiReset" in source,
        "detail exit must return to a clean radar")
exit_detail = body(source, "void exitDetail")
require("s_state == DETAIL_PREPARING" in exit_detail and "linkAbort()" in exit_detail,
        "leaving detail preparation must abort the host transaction")
attempt = body(source, "void startAttempt")
require("s_state == DETAIL_PREPARING" in attempt and "linkAbort()" in attempt,
        "a fresh attempt must also invalidate any previous preparation")

feedback = body(source, "void showTransientStatus")
require("s_errorDetail = status" in feedback and "setState(SAFE_SILENCE)" in feedback,
        "transient feedback must use the readable ASCII status and safe radar state")
require("s_feedbackUntil = millis() + 3000" in feedback,
        "transient feedback must remain visible for three seconds")
require("delay(3000)" not in source, "three-second feedback must not block radar or buttons")
finish_recording = body(source, "void finishManualRecording")
require('showTransientStatus("SHORT REC");' in finish_recording and "录音至少3秒" not in finish_recording,
        "a sub-three-second recording must show SHORT REC")
require('showTransientStatus("LOW CONF");' in result,
        "low-confidence BirdNET output must show LOW CONF")
require(result.find("result.confidence < 0.60f") < result.find("result.detailStatus == 0"),
        "low confidence must return before detail generation or legacy result selection")
require("s_feedbackUntil = 0" in attempt and "s_feedbackUntil = 0" in exit_detail,
        "a fresh attempt or exit must clear the previous feedback deadline")
require("s_feedbackUntil && millis() >= s_feedbackUntil" in app_loop,
        "the main loop must detect feedback expiry without sleeping")
require("s_feedbackUntil && millis() >= s_feedbackUntil) exitDetail();" in app_loop,
        "expired SHORT REC or LOW CONF must automatically return to STBY")
require('showTransientStatus("UPLINK ERROR")' not in source,
        "unrelated uplink failures must keep their existing error behavior")

main = read("src/main.cpp")
require("appBirdnetSetup" in main and "appBirdnetLoop" in main,
        "main must delegate to the BirdNET state machine")
loop = body(main, "void loop()")
require("appBirdnetLoop" in loop, "main loop must poll BirdNET")
app_loop = body(source, "void appBirdnetLoop")
require("chorusTick" in app_loop, "result mode must keep scheduling Lyrebird notes")
require("new " not in app_loop, "main loop must not allocate memory per frame")
require("s_state == RESULT && s_resultHasSynthesis" in app_loop,
        "no-synthesis results must not flush the stale full-size galaxy over text and panels")
for legacy in ("btnPressedFor", "PAUSE_OFF_MS", "VOL_HOLD_MS", "sleepNow", "chorusSetSlot(chorusSlot()"):
    require(legacy not in loop, f"legacy gesture/timeout remains active: {legacy}")

result_ui = read("src/result_ui.cpp")
require("confidence >= 0.60f" not in result_ui and "entry.speciesIndex >= 0" in result_ui,
        "result UI must show synthesis whenever the displayed species has it, without a confidence gate")
galaxy_h = read("include/galaxy.h")
galaxy = read("src/galaxy.cpp")
require("galaxySetSpecies" in galaxy_h and "galaxySetSpecies" in galaxy,
        "galaxy needs single-species selection")
require("s_onlySpecies" in galaxy, "galaxy must filter other species in result mode")

host = read("tools/birdnet_bridge.py")
require("--listen" in host, "host bridge needs serial listen mode")
require("FrameReader" in host and "pack_frame" in host, "host must use PBRD codec")
require("CACHE_QUERY" in host, "host must query TF before file transfer")
require("FILE_META" in host and "FILE_STICKER" in host, "host must commit sticker before meta")
require("send_file" in host and "wait_ack" in host, "host file transfer must be stop-wait")
require("WifiSerial" in host and "PERCH_TRANSPORT" in host,
        "host must support WiFi transport in addition to the serial port")
require("PERCH_WIFI_HOST\", \"perch.local\"" in host,
        "host must discover the ESP32 on the existing LAN via mDNS")
require("recognize_long_pcm" in host and "handle_device_log" in host,
        "host must support manual continuous recording and best-window recognition")
require("manual record begin" in host and "manual record end" in host,
        "host must react to the GPIO18 manual capture commands")
require("recognize_pcm" in host, "host must run offline BirdNET, not an online API")
require("PERCH_AUDIO_INPUT" in host and "avfoundation" in host,
        "host must support optional DJI avfoundation input")
require("capture_external_pcm() or pcm" in host,
        "DJI mode must replace inference PCM without changing the serial protocol")
require("if recognition.confidence >= 0.60:" in host,
        "host must prepare resources at the unified 60 percent threshold")
require("save_recording_diagnostics(pcm, recognition)" in host,
        "host must save every real recording and its candidates")
require("save_recording_diagnostics(pcm, None)" in host,
        "host must retain the original WAV when recognition fails")
require("cache_status = 4" in host, "host must distinguish TF error=4 from resource download failures")
require("DeviceAborted" in host and "except DeviceAborted" in host,
        "host must recover from a device abort instead of exiting")
require("waiting for device" in host, "idle serial listening must not exit after 30 seconds")

require('#include "click_sound.h"' in source, "app must retain the aviation click")
require('#include "radar_video.h"' not in source and "radarVideo" not in source,
        "MP4/PVB playback must be removed from the app state machine")
require("radarUiDraw(state);" in body(source, "void drawRadar"),
        "the radar must use the original programmatic renderer")
attempt = body(source, "void startAttempt")
finish = body(source, "void finishManualRecording")
require('if (linkHostExternalAudio()) {\n        setState(INFERRING);\n        return;\n    }' in finish,
        "Mac/DJI host audio must skip board recording and PCM upload, then wait in INFERRING")
require(finish.find("linkHostExternalAudio") < finish.find("micRecordWindow"),
        "external-audio bypass must precede the default board microphone path")
require("clickSoundPlay()" in attempt, "first GPIO18 press must play the aviation click")
require("clickSoundPlay()" in finish, "second GPIO18 press must play the aviation click")
require("while (clickSoundBusy())" in finish and
        finish.find("while (clickSoundBusy())") < finish.find("micRecordWindow"),
        "the second click must finish before microphone capture mutes the output")
set_state = body(source, "void setState")
require("radarVideo" not in set_state and "drawRadar();" in set_state,
        "state transitions must redraw the programmatic radar without video")
app_loop = body(source, "void appBirdnetLoop")
require("if (s_state == RADAR_IDLE) chineseTextWarmupStep();" in app_loop,
        "idle radar must prewarm common glyphs before the first detail render")
require("if (s_state == RADAR_IDLE) birdDetailWarmupStep();" in app_loop,
        "idle radar must prepare the fixed detail footer before live rendering")
preparing = body(app_loop, "if (s_state == DETAIL_PREPARING)")
require("detailPlayerTick();" in preparing and "DETAIL_PLAYER_RENDERING" in source,
        "radar preparing state must advance detail slices while continuing normal loop service")
require("DETAIL_PLAYER_WAITING" in preparing and "setState(DETAIL_PLAYING)" in preparing,
        "completed detail slices must hand off to the existing playback state")
require("clickSoundTick()" in app_loop, "main interaction loop must service the aviation click")
require("radarVideoTick" not in app_loop, "video decoding must not remain in the main loop")
require("buttonsTakeTap" not in app_loop,
        "touch narration actions must be disabled along with the touch controller")
require("delay(1);" in app_loop and "delay(0);" not in app_loop,
        "main loop must yield to the watchdog instead of busy-spinning")
require(app_loop.find("const bool down = digitalRead(18)") < app_loop.find("linkPoll(serviceRadar);"),
        "GPIO18 must be serviced before network polling can delay the next press")
require("s_bestConfidence = 0.75f" in finish and "chooseRadarLockPoint();" in finish,
        "AI entry must set the simulated 75 percent signal and choose one lock coordinate")
require("lockPoints" not in finish, "AI lock must not choose from hard-coded screen coordinates")
require("chooseRadarLockPoint" in finish, "each AI entry must select a fresh random lock coordinate")
lock_choice = body(source, "void chooseRadarLockPoint")
for token in ("esp_random", "180", "140 * 140", "40 +", "% 281", "attempt < 16"):
    require(token in lock_choice, f"random lock sampling lacks {token}")
require("s_lockX = x" in lock_choice and "s_lockY = y" in lock_choice,
        "random lock sampling must update the app coordinates")
require("s_lockX = -1" in attempt and "s_lockY = -1" in attempt,
        "a new recording must clear the previous AI lock")
require("lockX" in body(source, "void drawRadar") and "lockY" in body(source, "void drawRadar"),
        "the app must pass the fixed AI lock coordinates to the radar renderer")
require("s_lockVisibleAt = millis() + 100" in finish,
        "AI lock must become visible 100 ms after a valid recording stops")
require(finish.find("s_lockVisibleAt = millis() + 100") > finish.find("millis() - s_recordStarted < 3000"),
        "short recording cancellation must not schedule an AI lock")
radar_draw = body(source, "void drawRadar")
require("const bool lockVisible = s_lockVisibleAt && millis() >= s_lockVisibleAt;" in radar_draw,
        "radar drawing must gate lock visibility on the 100 ms timestamp")
require("lockVisible ? s_lockX : (int16_t)-1" in radar_draw and
        "lockVisible ? s_lockY : (int16_t)-1" in radar_draw,
        "radar must hide the selected coordinate until the delay expires without narrowing warnings")
require("chooseRadarLockPoint();" in finish,
        "lock coordinates must be selected immediately rather than redrawn after 100 ms")
require("s_lockVisibleAt = 0" in attempt,
        "a new recording must clear the previous lock timestamp")
exit_detail = body(source, "void exitDetail")
require("s_lockVisibleAt = 0" in exit_detail,
        "detail exit must clear the lock timestamp")
require("s_lockX = -1" not in body(source, "void acceptResult"),
        "detail transition must not clear the AI coordinate state before the detail page replaces the radar")
require("prepare_live(recognition)" in host, "host must generate a new live session for every recognition")

platform = read("platformio.ini")
partitions = read("partitions.csv")
media = read("src/radar_media.S")
require("esp_new_jpeg" not in platform, "JPEG decoder linkage must be removed")
require("0x300000" in partitions, "factory partition must return to 3 MB")
require("radar.pvb" not in media and "click.pcm" in media,
        "embedded media must retain only the click PCM")
for removed in ("src/radar_video.cpp", "include/radar_video.h", "assets/media/radar.pvb",
                "tools/pvb_media.py", "tools/verify_pvb_media.py", "tools/verify_radar_video.py",
                "lib/esp_new_jpeg"):
    require(not (ROOT / removed).exists(), f"video implementation remains: {removed}")

buttons = read("src/buttons.cpp")
buttons_h = read("include/buttons.h")
require("buttonsTakeTap" in buttons and "buttonsTakeTap" in buttons_h,
        "touch driver must expose one-shot coordinate taps")
require("s_tapReleased" in buttons and "s_tapX" in buttons and "s_tapY" in buttons,
        "touch tap must be cached with release coordinates")
require("s_zone" in buttons, "legacy three-button zones must remain intact")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("BirdNET app checks passed: bounded state flow, silent recording, validated solo and host serial bridge")
