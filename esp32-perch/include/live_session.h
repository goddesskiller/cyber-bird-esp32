#pragma once

#include <stddef.h>
#include <stdint.h>

constexpr size_t LIVE_DETAIL_HEADER_BYTES = 32;
constexpr size_t LIVE_SESSION_MAP_MAX = 12 + 7 * 8;
constexpr size_t LIVE_SESSION_PROFILE_MAX = 8192;

struct LiveSessionInfo {
    char session[17];
    uint32_t recordCount = 0;
    uint32_t narrationFrames = 0;
    uint32_t durationMs = 0;
};

bool liveSessionBeginDetail(const uint8_t* payload, size_t length);
bool liveSessionBeginAudio(const uint8_t* payload, size_t length);
bool liveSessionWriteAudio(uint16_t sequence, const uint8_t* data, size_t length);
bool liveSessionEndAudio(uint16_t sequence, const uint8_t* payload, size_t length);
void liveSessionAbortAudio();
bool liveSessionReady();
bool liveSessionMatches(const char* session);
const LiveSessionInfo& liveSessionInfo();
const uint8_t* liveSessionMap(size_t& size);
const char* liveSessionProfile();
void liveSessionReset();
