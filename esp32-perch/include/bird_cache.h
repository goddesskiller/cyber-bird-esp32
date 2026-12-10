#pragma once

#include <stddef.h>
#include <stdint.h>

constexpr size_t CACHE_STICKER_BYTES = 224 * 224 * 2;
static_assert(CACHE_STICKER_BYTES == 100352, "RGB565 sticker size mismatch");
constexpr size_t CACHE_META_MAX = 2048;
constexpr uint8_t CACHE_FILE_STICKER = 1;
constexpr uint8_t CACHE_FILE_META = 2;
constexpr uint8_t CACHE_FILE_MAP = 3;
constexpr uint8_t CACHE_FILE_NARRATION = 4;
constexpr uint8_t CACHE_FILE_CALL = 5;
constexpr uint8_t CACHE_FILE_PACKAGE = 6;
constexpr uint8_t CACHE_FILE_DETAIL = 7;
constexpr uint8_t CACHE_FILE_DETAIL_STICKER = 8;
constexpr uint8_t CACHE_FILE_VISUAL = 9;
constexpr uint8_t CACHE_FILE_WORLD = 10;
constexpr uint8_t CACHE_FILE_CALL_PACKAGE = 11;
constexpr uint8_t CACHE_FILE_MONTHLY = 12;
constexpr uint8_t CACHE_FILE_PROFILE = 13;
constexpr uint8_t CACHE_FILE_SCAN_VIDEO = 14;
constexpr uint8_t CACHE_FILE_INFER_VIDEO = 15;
constexpr uint8_t CACHE_FILE_CLICK_SOUND = 16;
constexpr uint8_t CACHE_FILE_TOWER_TRANSITION = 17;
constexpr size_t CACHE_WORLD_BYTES = 480 * 192 * 2;
constexpr size_t CACHE_DETAIL_MONTHLY_BYTES = 56;
constexpr size_t CACHE_DETAIL_PROFILE_MAX = 8192;
constexpr size_t CACHE_MEDIA_MAX = 64 * 1024 * 1024;
constexpr size_t CACHE_DETAIL_MANIFEST_MAX = 8192;
constexpr size_t CACHE_DETAIL_MAP_MAX = 65536;
constexpr size_t CACHE_DETAIL_AUDIO_MAX = 45 * 22050 * 2 * 2 + 44;
constexpr size_t CACHE_DETAIL_VISUAL_BYTES = 96 * 2;

enum CacheStatus : uint8_t {
    CACHE_HIT = 0,
    CACHE_MISS = 1,
    CACHE_STALE = 2,
    CACHE_CORRUPT = 3,
    CACHE_SD_ERROR = 4,
};

struct CacheEntry {
    char zh[64];
    char en[64];
    char scientific[48];
    char matchScientific[48];
    char authority[64];
    char authorityYear[8];
    char length[24];
    char mass[24];
    char months[96];
    char places[96];
    char recordCutoff[16];
    char recordBasis[96];
    char stickerCredit[128];
    char dataCredit[128];
    char sourceCredit[128];
    char mapVersion[65];
    char stickerCrc[9];
    int32_t speciesIndex = -1;
    bool hasSticker = false;
};

struct DetailCacheEntry {
    char directory[112];
    char recipeVersion[17];
    char recordingVersion[17];
    uint32_t durationMs = 0;
    uint32_t audioFrames = 0;
    uint32_t narrationFrames = 0;
    uint32_t callFrames = 0;
    uint32_t worldCrc = 0;
};

static_assert(CACHE_WORLD_BYTES == 184320, "shared world size mismatch");
static_assert(CACHE_DETAIL_VISUAL_BYTES == 192, "visual bucket size mismatch");

using CacheProgressCallback = void (*)();
void cacheSetProgressCallback(CacheProgressCallback callback);
void cacheInit();
CacheStatus cacheLookup(const char* scientificName, const char* mapVersion, CacheEntry& entry);
CacheStatus cacheLookupDetail(const char* scientificName, const char* mapVersion,
                              const char* recipeVersion, DetailCacheEntry& entry);
CacheStatus cacheLookupCall(const char* scientificName, const char* mapVersion,
                            const char* recordingVersion, DetailCacheEntry& entry);
CacheStatus cacheLookupWorld(uint32_t expectedCrc);
CacheStatus cacheLookupMedia(uint8_t kind, uint32_t expectedCrc);
bool cacheReadSticker(const char* scientificName, uint16_t* output, size_t pixels);
bool cacheWriterBegin(uint8_t kind, const char* scientificName, const char* recipeVersion,
                      uint32_t size, uint32_t crc);
bool cacheWriterWrite(const uint8_t* data, size_t length);
bool cacheWriterFinish();
void cacheWriterAbort();
bool cacheWriterActive();

void sdLock();
void sdUnlock();
