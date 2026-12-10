#include "detail_player.h"

#include <Arduino.h>
#include <SdFat.h>
#include <esp_heap_caps.h>
#include <stdio.h>
#include <string.h>

#include "audio.h"
#include "birdnet_link.h"
#include "bird_detail_ui.h"
#include "bird_cache.h"
#include "chinese_text.h"
#include "chorus.h"
#include "display.h"
#include "live_audio_buffer.h"
#include "live_session.h"
#include "result_ui.h"
#include "transition_audio.h"
#include "ui.h"
#include "wav_pcm.h"

extern SdFs s_sdfat;
extern const uint16_t world_rgb565_start[];
extern const uint16_t world_rgb565_end[];

namespace {
struct SdGuard {
    SdGuard() { sdLock(); }
    ~SdGuard() { sdUnlock(); }
};

DetailPlayerState s_state = DETAIL_PLAYER_IDLE;
DetailPlayerView s_view = DETAIL_VIEW_MAP;
const char* s_error = nullptr;
DetailCacheEntry s_entry;
CacheEntry s_info;
DetailProfile s_profile;
uint16_t* s_sticker = nullptr;
const uint16_t* s_world = nullptr;
uint8_t* s_mapData = nullptr;
size_t s_mapSize = 0;
char s_profileText[CACHE_DETAIL_PROFILE_MAX];
FsFile s_audioFile;
size_t s_audioRemaining = 0;
uint16_t s_audioChannels = 2;
uint32_t s_positionMs = 0;
bool s_narrationActive = false;
bool s_stopFault = false;
bool s_liveDetail = false;
uint8_t s_renderStage = 0;
uint8_t s_renderStep = 0;
uint32_t s_renderStarted = 0;
uint32_t s_renderMaxSlice = 0;

bool makePath(char* output, size_t capacity, const char* directory, const char* filename) {
    const int written = snprintf(output, capacity, "%s/%s", directory, filename);
    return written > 0 && (size_t)written < capacity;
}

bool readWholeFile(const char* path, void* output, size_t expected) {
    SdGuard guard;
    FsFile file = s_sdfat.open(path, O_READ);
    if (!file || file.fileSize() != expected) {
        file.close();
        return false;
    }
    uint8_t* destination = (uint8_t*)output;
    size_t remaining = expected;
    while (remaining) {
        const size_t wanted = remaining > 1024 ? 1024 : remaining;
        const int actual = file.read(destination, wanted);
        if (actual <= 0 || (size_t)actual != wanted) {
            file.close();
            return false;
        }
        destination += actual;
        remaining -= actual;
    }
    file.close();
    return true;
}

uint8_t* readMapFile(const char* path, size_t& size) {
    {
        SdGuard guard;
        FsFile file = s_sdfat.open(path, O_READ);
        if (!file || file.fileSize() < 12 || file.fileSize() > CACHE_DETAIL_MAP_MAX) {
            file.close();
            return nullptr;
        }
        size = file.fileSize();
        file.close();
    }
    uint8_t* data = (uint8_t*)heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!data) return nullptr;
    if (!readWholeFile(path, data, size)) {
        free(data);
        return nullptr;
    }
    return data;
}

void copyProfileValue(char* destination, size_t capacity, const char* value) {
    snprintf(destination, capacity, "%s", value);
}

bool validStatus(const char* status) {
    for (const char* allowed : {"CR", "EN", "VU", "NT", "LC", "DD", "NE"}) {
        if (!strcmp(status, allowed)) return true;
    }
    return false;
}

bool parseProfile() {
    memset(&s_profile, 0, sizeof(s_profile));
    copyProfileValue(s_profile.threats, sizeof(s_profile.threats), "暂无可靠资料");
    uint32_t seen = 0;
    char* save = nullptr;
    for (char* line = strtok_r(s_profileText, "\n", &save); line; line = strtok_r(nullptr, "\n", &save)) {
        const size_t length = strlen(line);
        if (length && line[length - 1] == '\r') line[length - 1] = 0;
        char* separator = strchr(line, '=');
        if (!separator) continue;
        *separator = 0;
        const char* key = line;
        const char* value = separator + 1;
        if (!strcmp(key, "slogan")) {
            copyProfileValue(s_profile.slogan, sizeof(s_profile.slogan), value);
            seen |= 1u << 0;
        } else if (!strcmp(key, "bodyText")) {
            copyProfileValue(s_profile.bodyText, sizeof(s_profile.bodyText), value);
            seen |= 1u << 1;
        } else if (!strcmp(key, "status")) {
            copyProfileValue(s_profile.status, sizeof(s_profile.status), value);
            seen |= 1u << 2;
        } else if (!strcmp(key, "diet")) {
            copyProfileValue(s_profile.diet, sizeof(s_profile.diet), value);
            seen |= 1u << 3;
        } else if (!strcmp(key, "habitat")) {
            copyProfileValue(s_profile.habitat, sizeof(s_profile.habitat), value);
            seen |= 1u << 4;
        } else if (!strcmp(key, "identification")) {
            copyProfileValue(s_profile.identification, sizeof(s_profile.identification), value);
            seen |= 1u << 5;
        } else if (!strcmp(key, "months")) {
            copyProfileValue(s_profile.months, sizeof(s_profile.months), value);
            seen |= 1u << 6;
        } else if (!strcmp(key, "places")) {
            copyProfileValue(s_profile.places, sizeof(s_profile.places), value);
            seen |= 1u << 7;
        } else if (!strcmp(key, "recordBasis")) {
            copyProfileValue(s_profile.recordBasis, sizeof(s_profile.recordBasis), value);
            seen |= 1u << 9;
        } else if (!strcmp(key, "origin")) {
            copyProfileValue(s_profile.origin, sizeof(s_profile.origin), value);
            seen |= 1u << 10;
        } else if (!strcmp(key, "destination")) {
            copyProfileValue(s_profile.destination, sizeof(s_profile.destination), value);
            seen |= 1u << 11;
        } else if (!strcmp(key, "tower")) {
            copyProfileValue(s_profile.tower, sizeof(s_profile.tower), value);
            seen |= 1u << 12;
        } else if (!strcmp(key, "migrationWindow")) {
            copyProfileValue(s_profile.migrationWindow, sizeof(s_profile.migrationWindow), value);
            seen |= 1u << 13;
        } else if (!strcmp(key, "departureDate")) {
            copyProfileValue(s_profile.departureDate, sizeof(s_profile.departureDate), value);
        } else if (!strcmp(key, "distanceText")) {
            copyProfileValue(s_profile.distanceText, sizeof(s_profile.distanceText), value);
            seen |= 1u << 14;
        } else if (!strcmp(key, "seasonalStatus")) {
            copyProfileValue(s_profile.seasonalStatus, sizeof(s_profile.seasonalStatus), value);
            seen |= 1u << 15;
        } else if (!strcmp(key, "movement")) {
            copyProfileValue(s_profile.movement, sizeof(s_profile.movement), value);
            seen |= 1u << 16;
        } else if (!strcmp(key, "threats")) {
            copyProfileValue(s_profile.threats, sizeof(s_profile.threats), value);
        } else if (!strcmp(key, "narration") && *value) {
            seen |= 1u << 8;
        }
    }
    return seen == 0x1ffff && s_profile.slogan[0] && s_profile.bodyText[0] &&
           s_profile.diet[0] && s_profile.habitat[0] && s_profile.identification[0] &&
           s_profile.months[0] && s_profile.places[0] && validStatus(s_profile.status) &&
           (!strcmp(s_profile.movement, "migrant") || !strcmp(s_profile.movement, "resident"));
}

bool readProfile() {
    char path[192];
    if (!makePath(path, sizeof(path), s_entry.directory, "profile.txt")) return false;
    size_t size = 0;
    {
        SdGuard guard;
        FsFile file = s_sdfat.open(path, O_READ);
        if (!file || !file.fileSize() || file.fileSize() >= sizeof(s_profileText)) {
            file.close();
            return false;
        }
        size = file.fileSize();
        size_t offset = 0;
        while (offset < size) {
            const int actual = file.read(s_profileText + offset, size - offset);
            if (actual <= 0) {
                file.close();
                return false;
            }
            offset += actual;
        }
        file.close();
    }
    s_profileText[size] = 0;
    return parseProfile();
}

size_t liveAudioStreamRead(void*, uint8_t* destination, size_t bytes) {
    return liveAudioRead(destination, bytes);
}

size_t detailAudioRead(void*, uint8_t* destination, size_t bytes) {
    if (!s_audioFile || !bytes) return 0;
    const size_t wanted = bytes < s_audioRemaining ? bytes : s_audioRemaining;
    if (!wanted) return 0;
    if (s_audioChannels == 1) {
        if (wanted % 2) return (size_t)-1;
        int16_t input[512];
        const size_t samples = wanted / 2;
        if (samples > 512) return (size_t)-1;
        sdLock();
        const int actual = s_audioFile.read(input, samples * 2);
        if (actual > 0) s_audioRemaining -= actual;
        sdUnlock();
        if (actual <= 0 || (size_t)actual != samples * 2) return (size_t)-1;
        int16_t* output = (int16_t*)destination;
        for (size_t sample = 0; sample < samples; sample++) {
            output[sample * 2] = input[sample];
            output[sample * 2 + 1] = input[sample];
        }
        return wanted;
    }
    sdLock();
    const int actual = s_audioFile.read(destination, wanted);
    if (actual > 0) s_audioRemaining -= actual;
    sdUnlock();
    if (actual <= 0 || (size_t)actual != wanted) return (size_t)-1;
    return (size_t)actual;
}

void closeAudio() {
    if (s_audioFile) s_audioFile.close();
    s_audioRemaining = 0;
    s_narrationActive = false;
}

void freeBuffers() {
    if (s_sticker) free(s_sticker);
    if (!s_liveDetail && s_mapData) free(s_mapData);
    s_sticker = nullptr;
    s_world = nullptr;
    s_mapData = nullptr;
    s_mapSize = 0;
}

bool stopAudioFile() {
    chorusSetEnabled(false);
    if (!audioStreamStop()) {
        s_stopFault = true;
        s_error = "音频停止失败";
        s_state = DETAIL_PLAYER_ERROR;
        return false;
    }
    closeAudio();
    return true;
}

bool cleanup() {
    if (!stopAudioFile()) return false;
    freeBuffers();
    s_stopFault = false;
    return true;
}

void fail(const char* message) {
    transitionAudioStop();
    if (!cleanup()) return;
    audioEnterSafeSilence();
    displayGfx().fillScreen(RGB565_BLACK);
    s_error = message;
    s_state = DETAIL_PLAYER_ERROR;
}

bool startNarration() {
    transitionAudioStop();
    closeAudio();
    if (s_liveDetail) {
        if (!liveAudioReady()) return false;
        audioSetVolume(0.85f);
        if (!audioStreamStart(liveAudioStreamRead, nullptr, AudioStreamEffect::RADIO)) {
            linkLog("detail: live narration stream start failed");
            return false;
        }
        s_narrationActive = true;
        s_state = DETAIL_PLAYER_PLAYING;
        Serial.println("detail: live playback start");
        linkLog("detail: live playback start");
        return true;
    }
    char path[192];
    if (!makePath(path, sizeof(path), s_entry.directory, "narration.wav")) return false;
    WavDataInfo info;
    {
        SdGuard guard;
        s_audioFile = s_sdfat.open(path, O_READ);
        if (!s_audioFile) {
            linkLog("detail: narration open failed");
            return false;
        }
        if (!wavPcmReadInfo(s_audioFile, s_entry.narrationFrames, info)) {
            s_audioFile.close();
            linkLog("detail: narration WAV validation failed");
            return false;
        }
        s_audioRemaining = info.dataBytes;
        s_audioChannels = info.channels;
    }
    audioSetVolume(0.85f);
    if (!audioStreamStart(detailAudioRead, nullptr, AudioStreamEffect::RADIO)) {
        closeAudio();
        linkLog("detail: narration audio stream start failed");
        return false;
    }
    s_narrationActive = true;
    s_state = DETAIL_PLAYER_PLAYING;
    return true;
}

void render() {
    birdDetailDrawInfo(s_info, s_profile, s_sticker);
    birdDetailDrawMap(s_world, s_mapData, s_mapSize, s_profile);
}

void advanceLiveRender() {
    const uint32_t sliceStarted = millis();
    const uint8_t sliceStage = s_renderStage;
    const uint8_t sliceStep = s_renderStep;
    bool completed = false;
    if (s_renderStage == 0) {
        if (chineseTextWarmupStep()) {
            s_renderStage = 1;
            s_renderStep = 0;
        }
    } else if (s_renderStage == 1) {
        birdDetailDrawInfoStep(s_renderStep, s_info, s_profile, s_sticker);
        s_renderStep++;
        if (s_renderStep >= DETAIL_INFO_STEPS) {
            s_renderStage = 2;
            s_renderStep = 0;
        }
    } else {
        if (!birdDetailDrawMapStep(s_renderStep, s_world, s_mapData, s_mapSize, s_profile)) {
            fail("实时航线绘制失败");
            return;
        }
        s_renderStep++;
        if (s_renderStep >= DETAIL_MAP_STEPS) {
            s_state = DETAIL_PLAYER_WAITING;
            completed = true;
        }
    }
    const uint32_t sliceDuration = millis() - sliceStarted;
    if (sliceDuration >= 50) {
        Serial.printf("detail: slice stage=%u step=%u %lu ms\n",
                      (unsigned)sliceStage, (unsigned)sliceStep, (unsigned long)sliceDuration);
    }
    if (sliceDuration > s_renderMaxSlice) s_renderMaxSlice = sliceDuration;
    if (completed) {
        char message[96];
        snprintf(message, sizeof(message), "detail: sliced render %lu ms maxSlice=%lu ms",
                 (unsigned long)(millis() - s_renderStarted), (unsigned long)s_renderMaxSlice);
        Serial.println(message);
        linkLog(message);
    }
}
}

bool startDetail(const char* scientificName, const char* mapVersion, const char* recipeVersion,
                 bool live) {
    const uint32_t started = millis();
    auto logStage = [started](const char* stage) {
        char message[80];
        const int written = snprintf(message, sizeof(message), "detail: %s %lu ms", stage,
                                     (unsigned long)(millis() - started));
        if (written > 0) {
            Serial.println(message);
            linkLog(message);
        }
    };
    logStage("enter");
    if (transitionAudioActive()) {
        freeBuffers();
        s_state = DETAIL_PLAYER_IDLE;
    } else {
        detailPlayerStop();
    }
    logStage("previous stopped");
    logStage("transition started");
    if (s_stopFault) return false;
    s_liveDetail = live;
    if (cacheLookup(scientificName, mapVersion, s_info) != CACHE_HIT) {
        fail("鸟类资料不可用");
        return false;
    }
    if (live) {
        if (!liveSessionReady() || !liveSessionMatches(recipeVersion)) {
            fail("实时详情不可用");
            return false;
        }
        memset(&s_entry, 0, sizeof(s_entry));
        snprintf(s_entry.recipeVersion, sizeof(s_entry.recipeVersion), "%s", recipeVersion);
    } else if (cacheLookupDetail(scientificName, mapVersion, recipeVersion, s_entry) != CACHE_HIT) {
        fail("详情内容包不可用");
        return false;
    }
    logStage("cache queries");
    s_sticker = (uint16_t*)heap_caps_malloc(CACHE_STICKER_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_world = world_rgb565_start;
    char path[192];
    if (!s_sticker || world_rgb565_end - world_rgb565_start != CACHE_WORLD_BYTES / sizeof(uint16_t)) {
        fail("贴纸或地图读取失败");
        return false;
    }
    const bool stickerReady = live
        ? cacheReadSticker(scientificName, s_sticker, CACHE_STICKER_BYTES / sizeof(uint16_t))
        : makePath(path, sizeof(path), s_entry.directory, "sticker.rgb565") &&
          readWholeFile(path, s_sticker, CACHE_STICKER_BYTES);
    if (!stickerReady) {
        fail("贴纸或地图读取失败");
        return false;
    }
    logStage("sticker+world");
    if (live) {
        s_mapData = (uint8_t*)liveSessionMap(s_mapSize);
        if (!s_mapData || !birdDetailValidateMap(s_mapData, s_mapSize)) {
            fail("实时航线校验失败");
            return false;
        }
        snprintf(s_profileText, sizeof(s_profileText), "%s", liveSessionProfile());
        if (!parseProfile()) {
            fail("实时资料校验失败");
            return false;
        }
    } else {
        if (!makePath(path, sizeof(path), s_entry.directory, "map.bin")) {
            fail("地图路径失败");
            return false;
        }
        s_mapData = readMapFile(path, s_mapSize);
        if (!s_mapData || !birdDetailValidateMap(s_mapData, s_mapSize)) {
            fail("地图校验失败");
            return false;
        }
        if (!readProfile()) {
            fail("鸟类简介读取失败");
            return false;
        }
    }
    logStage("map+profile");
    chineseTextSetWeight(700);
    s_view = DETAIL_VIEW_MAP;
    s_error = nullptr;
    s_positionMs = 0;
    if (live) {
        s_renderStage = 0;
        s_renderStep = 0;
        s_renderStarted = millis();
        s_renderMaxSlice = 0;
        s_state = DETAIL_PLAYER_RENDERING;
        return true;
    }
    s_state = DETAIL_PLAYER_PLAYING;
    render();
    logStage("render");
    if (transitionAudioActive()) {
        s_state = DETAIL_PLAYER_WAITING;
        return true;
    }
    if (!startNarration()) {
        fail("口播启动失败");
        return false;
    }
    logStage("narration");
    return true;
}

bool detailPlayerStart(const char* scientificName, const char* mapVersion, const char* recipeVersion) {
    return startDetail(scientificName, mapVersion, recipeVersion, false);
}

bool detailPlayerStartLive(const char* scientificName, const char* mapVersion, const char* session) {
    return startDetail(scientificName, mapVersion, session, true);
}

bool detailPlayerPlayNarration() {
    if (s_state == DETAIL_PLAYER_WAITING) return true;
    if (s_state == DETAIL_PLAYER_IDLE || s_state == DETAIL_PLAYER_ERROR) return false;
    if (s_narrationActive && s_state == DETAIL_PLAYER_PLAYING) return true;
    if (s_narrationActive && s_state == DETAIL_PLAYER_PAUSED) {
        audioStreamPause(false);
        s_state = DETAIL_PLAYER_PLAYING;
        render();
        return true;
    }
    if (!stopAudioFile()) return false;
    if (s_liveDetail && !liveAudioRewind()) {
        fail("实时语音尚未接收完整");
        return false;
    }
    if (s_liveDetail) {
        Serial.println("detail: live replay start");
        linkLog("detail: live replay start");
    }
    if (!startNarration()) {
        fail("口播启动失败");
        return false;
    }
    render();
    return true;
}

void detailPlayerTogglePause() {
    if (!s_narrationActive) return;
    if (s_state == DETAIL_PLAYER_PLAYING) {
        audioStreamPause(true);
        s_state = DETAIL_PLAYER_PAUSED;
    } else if (s_state == DETAIL_PLAYER_PAUSED) {
        audioStreamPause(false);
        s_state = DETAIL_PLAYER_PLAYING;
    }
    render();
}

void detailPlayerTick() {
    if (s_state == DETAIL_PLAYER_RENDERING) {
        advanceLiveRender();
        return;
    }
    if (s_state == DETAIL_PLAYER_WAITING) {
        if (transitionAudioActive()) return;
        if (s_liveDetail) {
            if (liveAudioFailed()) {
                fail("语音流接收失败");
                return;
            }
            if (!liveAudioReady()) return;
        }
        if (!startNarration()) {
            fail("口播启动失败");
        }
        return;
    }
    if (s_state != DETAIL_PLAYER_PLAYING && s_state != DETAIL_PLAYER_PAUSED) return;
    if (s_liveDetail) {
        if (liveAudioFailed()) {
            fail("语音流接收失败");
            return;
        }
        s_entry.narrationFrames = liveAudioFrames();
        s_entry.durationMs = s_entry.narrationFrames * 1000 / 22050;
    }
    if (s_narrationActive && audioStreamError()) {
        fail("音频读取失败");
        return;
    }
    if (!s_narrationActive) return;
    s_positionMs = (uint32_t)((uint64_t)audioStreamPositionFrames() * 1000 / 22050);
    if (!audioStreamBusy() && (!s_liveDetail || liveAudioComplete())) {
        s_positionMs = s_entry.narrationFrames * 1000 / 22050;
        closeAudio();
        s_state = DETAIL_PLAYER_FINISHED;
        render();
    }
}

void detailPlayerStop() {
    chineseTextWarmupAbort();
    transitionAudioStop();
    if (!cleanup()) return;
    audioEnterSafeSilence();
    s_state = DETAIL_PLAYER_IDLE;
    s_view = DETAIL_VIEW_MAP;
    s_error = nullptr;
    s_positionMs = 0;
    chineseTextSetWeight(400);
}

DetailPlayerState detailPlayerState() {
    return s_state;
}

DetailPlayerView detailPlayerView() {
    return s_view;
}

uint32_t detailPlayerPositionMs() {
    return s_positionMs;
}

const char* detailPlayerError() {
    return s_error;
}
