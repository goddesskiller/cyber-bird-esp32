#!/usr/bin/env python3
from pathlib import Path
import hashlib
import sys
import zlib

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


header = read("include/detail_player.h")
player = read("src/detail_player.cpp")
ui_h = read("include/bird_detail_ui.h")
ui = read("src/bird_detail_ui.cpp")
app = read("src/app_birdnet.cpp")

require("DETAIL_VIEW_MAP" in header, "map view is missing")
for removed in ("DETAIL_VIEW_STATS", "DETAIL_VIEW_CALL", "DETAIL_VIEW_INTRO",
                "detailPlayerNextView", "detailPlayerToggleView"):
    require(removed not in header and removed not in player,
            f"multi-page interface remains: {removed}")
for state in ("DETAIL_PLAYER_WAITING", "DETAIL_PLAYER_PLAYING", "DETAIL_PLAYER_PAUSED",
              "DETAIL_PLAYER_FINISHED", "DETAIL_PLAYER_ERROR"):
    require(state in header, f"missing player state {state}")
for declaration in ("detailPlayerStart", "detailPlayerPlayNarration", "detailPlayerView",
                    "detailPlayerTick", "detailPlayerStop", "detailPlayerPositionMs"):
    require(declaration in header and declaration in player, f"player lacks {declaration}")

for removed in ("readMonthly", "s_monthly", "startSynthesis", "synthesisAvailable",
                "DETAIL_VIEW_STATS", "DETAIL_VIEW_CALL", "DETAIL_VIEW_INTRO"):
    require(removed not in player, f"obsolete detail implementation remains: {removed}")
for declaration in ("DetailProfile", "birdDetailDrawInfo", "birdDetailDrawMap"):
    require(declaration in ui_h and declaration in ui, f"detail UI lacks {declaration}")
for removed in ("birdDetailValidateMonthly", "birdDetailDrawMonthly",
                "birdDetailDrawCall", "birdDetailDrawIntro"):
    require(removed not in ui_h and removed not in ui, f"obsolete detail UI remains: {removed}")
for token in ("MAP_Y = 270", "MAP_WIDTH = 480", "MAP_HEIGHT = 192"):
    require(token in ui_h, f"detail UI geometry lacks {token}")
for field in ("origin", "destination", "tower", "migrationWindow", "distanceText", "seasonalStatus", "movement", "departureDate"):
    require(field in ui_h, f"DetailProfile lacks {field}")
for token in ("profile.origin", "profile.destination", "profile.migrationWindow",
              "profile.distanceText", "profile.movement",
              "典型迁飞路线 · AI 参考，非观测轨迹", "PRTE",
              "formatMigrationWindow", "entry.zh"):
    require(token in ui, f"detail UI lacks {token}")
require("if (profile.departureDate[0])" not in ui,
        "the 起飞 row must never replace the seasonal month range with a simulated calendar year")
require('snprintf(timeLabel, sizeof(timeLabel), "起飞：%s", migration);' in ui,
        "the 起飞 row must always use migrationWindow")
require("profile.slogan" not in ui and "bodyLine" not in ui,
        "detail header must contain only the Chinese name and three flight-information rows")
for token in ("176, 176", "DETAIL_TEXT_SIZE = 2", "profile.origin", "profile.destination",
              "profile.distanceText", "flightPlaceLabel", "routeSize", "routeX",
              "经停：杭州塔台", "frameDrawBoldLine", "separatorBytes = 3",
              "arrowY = 80", "routeArrowY = 241", "rgb565(210, 226, 230)"):
    require(token in ui, f"ticket-style detail layout lacks {token}")
require("conservationColor" not in ui and "profile.status" not in ui,
        "conservation status must be removed from the detail header")
require("月 →" not in ui and "月到" not in ui,
        "migration months must use a drawn arrow rather than font glyphs")
require(ui.count("AI 参考") == 1,
        "only the bottom migration disclaimer may retain AI reference text")
for token in ("rightX = 236", "rightWidth = 228", "rightRowY[] = {16, 61, 106, 151}",
              "arrowY = 80", "routeArrowY = 241", "C_ROUTE_BG", "C_ROUTE_TEXT",
              "frameFillRect(0, 204", "繁殖地", "越冬地", "起飞：", "航程：", "经停：",
              "routeWidth = originWidth + destinationWidth + 44"):
    require(token in ui, f"detail spacing/alignment lacks {token}")
for token in ("compactPlaceLabel", "西伯利亚针叶林", "印度半岛与东南亚", "印度及东南亚"):
    require(token in ui, f"concise route labels lack {token}")
require("compactPlaceLabel(output, capacity);" in body(ui, "void flightPlaceLabel"),
        "both origin and destination must use concise labels before measuring route width")
compact = body(ui[ui.rfind("void compactPlaceLabel"):], "void compactPlaceLabel")
require("placeCodepoints(output) <= 6" in compact,
        "six-character destinations must remain complete instead of being truncated")
require("output[offset] = 0" not in compact and "(char)0x" not in compact,
        "long place names must be summarized semantically, never truncated")
for token in ("removePlaceText", "针叶林", "半岛", "盆地", "共和国", "联合王国"):
    require(token in compact, f"meaningful place abbreviation lacks {token}")
require("routeSize = 1" not in ui and "constexpr int routeSize = DETAIL_TEXT_SIZE" in ui,
        "route labels must be shortened without shrinking the established font size")
for token in ("frameFillRect(0, MAP_Y + MAP_HEIGHT", "frameFillRect(0, FOOTER_Y", "footerX, 442"):
    require(token in ui, f"map/footer vertical spacing lacks {token}")
require(ui.count("frameDrawBitmap(32, 14,") == 2 and "frameDrawBitmap(32, 21," not in ui,
        "sticker and its fallback must track the four-line block center")
rows = [int(value.strip()) for value in
        ui.split("rightRowY[] = {", 1)[1].split("}", 1)[0].split(",")]
require(len(rows) == 4 and all(rows[index + 1] - rows[index] == 45 for index in range(3)),
        "all four title rows must have the same 45 px spacing")
require(rows[0] + 6 == 22 and 204 - (rows[-1] + 30) - 1 == 22,
        "first-line top margin and last-line yellow-rule margin must both be 22 px")
require("chineseTextSetWeight(700)" in player,
        "all detail text must use a consistent bold font weight")
require("draw16bitRGBBitmap" in ui, "map/sticker must use RGB565 bitmaps")
require("resultUiText" in ui, "information rows must reuse Chinese text layout")
for declaration in ("birdDetailDrawInfoStep", "birdDetailDrawMapStep", "birdDetailWarmupStep",
                    "DETAIL_INFO_STEPS", "DETAIL_MAP_STEPS"):
    require(declaration in ui_h and declaration in ui, f"sliced detail UI lacks {declaration}")
map_validation = body(ui, "bool birdDetailValidateMap")
for token in ("PRTE", "ROUTE_ORIGIN", "ROUTE_STOPOVER", "ROUTE_TOWER", "ROUTE_DESTINATION", "towers"):
    require(token in map_validation, f"route validation lacks {token}")
map_render = body(ui, "bool birdDetailDrawMapStep(")
for token in ("frameDrawLine", "drawRouteArrow", "routeColor(role)", "profile.movement", "resident"):
    require(token in map_render, f"route render lacks {token}")
require("drawNodeLabel" not in ui, "route nodes must use symbols and lines only, without text labels")
require("heap_caps_malloc(480 * 480 * sizeof(uint16_t)" in ui,
        "detail must allocate one full-screen PSRAM frame buffer")
require(map_render.count("displayGfx().draw16bitRGBBitmap(0, 0, s_framePixels") == 1,
        "detail map must blit the completed frame exactly once")
require(map_render.rfind("displayGfx().draw16bitRGBBitmap(0, 0, s_framePixels") >
        map_render.find("resultUiTextBuffer"),
        "the single full-screen blit must happen after buffered text and route drawing")
require("resultUiTextBuffer" in read("include/result_ui.h") and
        "resultUiTextBuffer" in read("src/result_ui.cpp"),
        "buffered detail text interface is missing")
require("uiTextWidth" in map_render and "(MAP_WIDTH -" in map_render,
        "bottom migration disclaimer must be centered away from the rounded corner")
profile_reader = body(player, "bool parseProfile")
for token in ('"origin"', '"destination"', '"tower"', '"migrationWindow"',
              '"distanceText"', '"seasonalStatus"', '"movement"'):
    require(token in profile_reader, f"profile reader lacks {token}")
require("birdDetailDrawMap(s_world, s_mapData, s_mapSize, s_profile)" in body(player, "void render"),
        "map render must receive route labels and resident/migrant status")

start = body(player, "bool startDetail")
require("DETAIL_PLAYER_RENDERING" in read("include/detail_player.h") and
        "DETAIL_PLAYER_RENDERING" in start and "s_renderStage = 0" in start,
        "live detail start must schedule sliced rendering instead of drawing the whole first frame")
advance = body(player, "void advanceLiveRender")
for token in ("chineseTextWarmupStep", "birdDetailDrawInfoStep", "birdDetailDrawMapStep",
              "s_renderMaxSlice", "detail: sliced render", "detail: slice stage="):
    require(token in advance, f"live render scheduler lacks {token}")
require("detailPlayerTick" in body(player, "void detailPlayerTick") or
        "advanceLiveRender" in body(player, "void detailPlayerTick"),
        "player tick must advance live rendering")
require("transitionAudioActive" in start and "DETAIL_PLAYER_WAITING" in start,
        "detail start must wait for an active generic transition instead of cutting it off")
require("transitionAudioPlay" not in start,
        "detail start must not replay the generic transition after progress already started it")
require("detailPlayerShowLinking" not in start and "detailPlayerPrepareLinking" not in player,
        "the obsolete black linking page and bitmap must stay removed")
require("detailPlayerPrepareLinking();" not in body(app, "void appBirdnetSetup") and
        "transitionAudioPrepare();" in body(app, "void appBirdnetSetup"),
        "setup must prepare local transition PCM without a black linking bitmap")
require("transitionAudioStop" in body(player, "bool startNarration"),
        "formal narration must stop the transition stream before opening the bird narration")
for token in ("cacheLookupDetail", "readProfile"):
    require(token in start, f"detail start lacks {token}")
require("cacheLookupWorld" not in start and '"/birds/world.rgb565"' not in start,
        "detail must not query or read the shared world from TF")
require("world_rgb565_start" in start and "world_rgb565_end" in start,
        "detail must use the embedded world bitmap")
require("heap_caps_malloc(CACHE_WORLD_BYTES" not in player and "free(s_world)" not in player,
        "embedded world must not allocate or free a second PSRAM copy")
media = read("src/radar_media.S")
require('.incbin "assets/bird-maps/world.rgb565"' in media and
        "world_rgb565_start" in media and "world_rgb565_end" in media,
        "assembly must export the embedded world bitmap")
world_path = ROOT / "assets/bird-maps/world.rgb565"
require(world_path.is_file(), "embedded world asset is missing")
if world_path.is_file():
    world = world_path.read_bytes()
    require(len(world) == 184320, f"embedded world has wrong size {len(world)}")
    require(hashlib.sha256(world).hexdigest() ==
            "3e6220113df23219e26f94def17a0d5393558c52fbd985faf0135acf2a9861bd",
            "embedded world SHA256 differs from the validated Natural Earth asset")
    require(f"{zlib.crc32(world) & 0xFFFFFFFF:08x}" == "f300e9b3",
            "embedded world CRC differs from the validated Natural Earth asset")
build_script = read("scripts/build-firmware.sh")
for token in ("natural_earth_world.py", "world.rgb565", "3e6220113df23219e26f94def17a0d5393558c52fbd985faf0135acf2a9861bd"):
    require(token in build_script, f"firmware build must generate/verify the embedded world: {token}")
require("DETAIL_VIEW_MAP" in start, "default view must be map")
require("render();" in start and "startNarration()" in start,
        "detail start must render then autoplay narration once")
require(start.find("render();") < start.find("startNarration()"),
        "map must render successfully before narration starts")
require("chorusSetEnabled(true)" not in start, "detail start must not autoplay synthesis")
require("call-visual" not in player and "call.wav" not in player and "makeCallPath" not in player,
        "detail must not load recorded call audio or visuals")
require("audioStreamStart" in body(player, "bool startNarration"),
        "narration starter must use the shared PCM stream")
require("s_audioChannels = info.channels" in body(player, "bool startNarration"),
        "narration starter must preserve mono/stereo channel metadata")
audio_read = body(player, "size_t detailAudioRead")
require("s_audioChannels == 1" in audio_read and "output[sample * 2]" in audio_read
        and "output[sample * 2 + 1]" in audio_read,
        "mono narration must duplicate each sample into left and right channels")
require("uint16_t channels" in (ROOT / "include/wav_pcm.h").read_text(encoding="utf-8"),
        "WAV metadata must expose the source channel count")

render = body(player, "void render")
require("birdDetailDrawInfo" in render and "birdDetailDrawMap" in render,
        "render must draw info and map")
for removed in ("birdDetailDrawMonthly", "birdDetailDrawCall", "birdDetailDrawIntro"):
    require(removed not in render, f"render still switches to another page: {removed}")

narration = body(player, "bool detailPlayerPlayNarration")
require("s_state == DETAIL_PLAYER_WAITING" in narration,
        "button presses must not start narration while the generic transition is active")
require("DETAIL_VIEW_INTRO" not in narration and "startNarration" in narration,
        "replay must work on the map page")
require("stopAudioFile" in narration, "narration replay must stop the old stream first")
require("s_narrationActive && s_state == DETAIL_PLAYER_PLAYING" in narration,
        "an active narration must not be started twice")
require("audioStreamPositionFrames" in body(player, "void detailPlayerTick"),
        "narration position must use audio frames")
tick = body(player, "void detailPlayerTick")
require("DETAIL_PLAYER_WAITING" in tick and "transitionAudioActive()" in tick
        and "startNarration()" in tick,
        "a completed generic transition must be the trigger that starts narration")
require("DETAIL_PLAYER_FINISHED" in tick and "render();" in tick,
        "narration EOF must enter FINISHED and remain on the map")
live_narration = body(player, "bool startNarration")
for token in ("liveAudioReady", "liveAudioRead", "AudioStreamEffect::RADIO"):
    require(token in live_narration, f"live narration lacks {token}")
require("liveAudioComplete" in tick and "liveAudioFrames" in tick,
        "live END must update duration before allowing natural EOF")
require("liveAudioRewind" in narration,
        "completed live audio must replay the same PSRAM buffer without a model call")
require("liveAudioFailed" in tick, "live ABORT/CRC failure must reach the player error path")

button = body(app, "void appBirdnetButton")
require("detailPlayerPlayNarration();" in button,
        "short GPIO18 press must replay the current tower narration")
require("detailPlayerNextView" not in button, "short GPIO18 press must not change detail pages")
loop = body(app, "void appBirdnetLoop")
require("1000" in loop and "exitDetail();" in loop,
        "GPIO18 long press >=1000 ms must leave detail")
require("s_detailButtonStarted" in loop,
        "long press must be measured from the falling edge")
require("clickSoundPlay();" in loop and "s_detailReplayPending" in loop,
        "every detail press needs immediate button feedback and a queued replay")
require("s_detailReplayPending && !clickSoundBusy()" in loop,
        "narration replay must wait until the click PCM has finished")
require("clickSoundBusy()" in button and "s_detailReplayPending = true" in button,
        "short detail press must queue narration instead of truncating the click")

stop = body(player, "void detailPlayerStop")
require("chineseTextWarmupAbort" in stop,
        "stopping a partial render must restore font weight and warmup ownership")
require("audioEnterSafeSilence" in stop or "audioEnterSafeSilence" in body(player, "bool cleanup"),
        "stop/cleanup must enter safe silence")
require("fillScreen" not in stop,
        "normal stop/navigation must preserve the previous frame until the next page is rendered")
require("fillScreen" in body(player, "void fail"),
        "the actual detail error page must retain its explicit clear")
require("stopAudioFile" in body(player, "bool cleanup"),
        "cleanup must delegate to the checked audio stop helper")
require("s_audioFile.close" in body(player, "void closeAudio"),
        "audio close helper must close the active WAV file")
stop_helper = body(player, "bool stopAudioFile")
require("if (!audioStreamStop())" in stop_helper and "s_stopFault = true" in stop_helper,
        "player must latch stop faults before closing the active WAV")
require("closeAudio();" in stop_helper and "return true;" in stop_helper,
        "only a confirmed idle stop may close the WAV")
require("chorusSetEnabled(false)" in stop_helper, "stop must disable synthesis")
require("s_stopFault" in start, "a stop fault must block a fresh detail stream")
require("heap_caps_malloc" not in render, "render must not allocate per frame")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("detail player checks passed: single AI map, autoplay once, replay, long-press exit and safe stop")
