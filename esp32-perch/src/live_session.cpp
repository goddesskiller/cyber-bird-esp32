#include "live_session.h"

#include <esp_heap_caps.h>
#include <initializer_list>
#include <string.h>

#include "bird_detail_ui.h"
#include "live_audio_buffer.h"

namespace {
LiveSessionInfo s_info;
uint8_t* s_map = nullptr;
char* s_profile = nullptr;
size_t s_mapSize = 0;
bool s_ready = false;

uint16_t little16(const uint8_t* data) {
    return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

uint32_t little32(const uint8_t* data) {
    return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
           ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

bool validSession(const char* session) {
    for (size_t index = 0; index < 16; index++) {
        const char value = session[index];
        if (!((value >= '0' && value <= '9') || (value >= 'a' && value <= 'f'))) return false;
    }
    return session[16] == 0;
}

bool profileField(const char* profile, const char* field) {
    return profile && strstr(profile, field) != nullptr;
}
}

bool liveSessionBeginDetail(const uint8_t* payload, size_t length) {
    liveSessionReset();
    if (!payload || length < LIVE_DETAIL_HEADER_BYTES) return false;
    char session[17];
    memcpy(session, payload, 16);
    session[16] = 0;
    if (!validSession(session)) return false;
    const uint32_t recordCount = little32(payload + 16);
    const uint16_t mapSize = little16(payload + 20);
    const uint16_t profileSize = little16(payload + 22);
    if (recordCount < 3 || recordCount > 7 || mapSize > LIVE_SESSION_MAP_MAX ||
        !profileSize || profileSize >= LIVE_SESSION_PROFILE_MAX ||
        length != LIVE_DETAIL_HEADER_BYTES + mapSize + profileSize) return false;
    if (little32(payload + 24) != 22050 || payload[28] != 1 || payload[29] != 16 ||
        little16(payload + 30) != 0) return false;
    const uint8_t* map = payload + LIVE_DETAIL_HEADER_BYTES;
    if (little32(map + 8) != recordCount || !birdDetailValidateMap(map, mapSize)) return false;
    if (!s_map) s_map = (uint8_t*)heap_caps_malloc(LIVE_SESSION_MAP_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_profile) s_profile = (char*)heap_caps_malloc(LIVE_SESSION_PROFILE_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_map || !s_profile) return false;
    memcpy(s_map, map, mapSize);
    memcpy(s_profile, map + mapSize, profileSize);
    s_profile[profileSize] = 0;
    for (const char* field : {
             "slogan=", "bodyText=", "status=", "diet=", "habitat=", "identification=",
             "months=", "places=", "origin=", "destination=", "tower=", "migrationWindow=",
             "departureDate=", "distanceText=", "seasonalStatus=", "movement=", "narration=",
             "recordBasis=AI参考，非观测轨迹",
         }) {
        if (!profileField(s_profile, field)) return false;
    }
    s_mapSize = mapSize;
    snprintf(s_info.session, sizeof(s_info.session), "%s", session);
    s_info.recordCount = recordCount;
    s_info.narrationFrames = 0;
    s_info.durationMs = 0;
    s_ready = true;
    return true;
}

bool liveSessionBeginAudio(const uint8_t* payload, size_t length) {
    if (!s_ready || !payload || length != 24 || little32(payload + 16) != 22050 ||
        payload[20] != 1 || payload[21] != 16 || little16(payload + 22) != 0) return false;
    char session[17];
    memcpy(session, payload, 16);
    session[16] = 0;
    return liveSessionMatches(session) && liveAudioBegin(session);
}

bool liveSessionWriteAudio(uint16_t sequence, const uint8_t* data, size_t length) {
    return s_ready && liveAudioWrite(sequence, data, length);
}

bool liveSessionEndAudio(uint16_t sequence, const uint8_t* payload, size_t length) {
    if (!s_ready || !payload || length != 12) return false;
    const uint32_t size = little32(payload);
    const uint32_t frames = little32(payload + 4);
    const uint32_t crc = little32(payload + 8);
    if (!liveAudioEnd(sequence, size, frames, crc)) return false;
    s_info.narrationFrames = frames;
    s_info.durationMs = (uint32_t)((uint64_t)frames * 1000 / 22050);
    return true;
}

void liveSessionAbortAudio() {
    liveAudioAbort();
}

bool liveSessionReady() {
    return s_ready;
}

bool liveSessionMatches(const char* session) {
    return s_ready && session && !strcmp(s_info.session, session);
}

const LiveSessionInfo& liveSessionInfo() {
    return s_info;
}

const uint8_t* liveSessionMap(size_t& size) {
    size = s_ready ? s_mapSize : 0;
    return s_ready ? s_map : nullptr;
}

const char* liveSessionProfile() {
    return s_ready ? s_profile : nullptr;
}

void liveSessionReset() {
    liveAudioReset();
    s_ready = false;
    memset(&s_info, 0, sizeof(s_info));
    s_mapSize = 0;
    if (s_profile) s_profile[0] = 0;
}
