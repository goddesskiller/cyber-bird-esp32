#pragma once

#include <stddef.h>
#include <stdint.h>

constexpr size_t LINK_MAX_PAYLOAD = 8192;
constexpr size_t LINK_MAX_PATH = 128;
constexpr size_t LINK_MAX_TEXT = 2048;
constexpr uint8_t DETAIL_QUERY = 13;
constexpr uint8_t DETAIL_PROGRESS = 14;
constexpr uint8_t CALL_QUERY = 15;
constexpr uint8_t WORLD_QUERY = 16;
constexpr uint8_t MEDIA_QUERY = 17;
constexpr uint8_t LIVE_DETAIL = 18;
constexpr uint8_t LIVE_AUDIO_BEGIN = 19;
constexpr uint8_t LIVE_AUDIO_DATA = 20;
constexpr uint8_t LIVE_AUDIO_END = 21;

struct LinkResult {
    int32_t speciesIndex = -1;
    float confidence = 0.0f;
    char scientificName[48] = {0};
    char englishName[64] = {0};
    char mapVersion[65] = {0};
    uint8_t cacheStatus = 1;
    uint8_t detailStatus = 1;
    char recipeVersion[17] = {0};
    char recordingVersion[17] = {0};
};

struct LinkDetailProgress {
    uint8_t phase = 0;
    uint8_t percent = 0;
    char recipeVersion[17] = {0};
};

void linkInit();
void linkService();
bool linkHostExternalAudio();
bool linkSendPcm(const uint8_t* data, size_t length, void (*onProgress)() = nullptr);
void linkPoll(void (*onProgress)() = nullptr);
void linkAbort();
void linkLog(const char* message);
bool linkManualCapture(const char* message, void (*onProgress)() = nullptr);
bool linkTakeResult(LinkResult& result);
bool linkTakeDetailProgress(LinkDetailProgress& progress);
