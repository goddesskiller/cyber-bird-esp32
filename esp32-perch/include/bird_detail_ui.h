#pragma once

#include <stddef.h>
#include <stdint.h>

#include "bird_cache.h"

constexpr int16_t MAP_Y = 270;
constexpr int16_t MAP_WIDTH = 480;
constexpr int16_t MAP_HEIGHT = 192;
extern const char* WORLD_FILE;
constexpr uint8_t DETAIL_INFO_STEPS = 7;
constexpr uint8_t DETAIL_MAP_STEPS = 4;

struct DetailProfile {
    char slogan[64];
    char bodyText[192];
    char status[4];
    char diet[256];
    char habitat[256];
    char identification[256];
    char threats[256];
    char months[128];
    char places[160];
    char recordBasis[384];
    char origin[64];
    char destination[64];
    char tower[64];
    char migrationWindow[64];
    char departureDate[64];
    char distanceText[64];
    char seasonalStatus[64];
    char movement[12];
};

void birdDetailDrawInfo(const CacheEntry& entry, const DetailProfile& profile, const uint16_t* sticker);
bool birdDetailWarmupStep();
void birdDetailDrawInfoStep(uint8_t step, const CacheEntry& entry, const DetailProfile& profile,
                            const uint16_t* sticker);
bool birdDetailValidateMap(const uint8_t* data, size_t size);
bool birdDetailDrawMap(const uint16_t* world, const uint8_t* mapData, size_t size,
                       const DetailProfile& profile);
bool birdDetailDrawMapStep(uint8_t step, const uint16_t* world, const uint8_t* mapData, size_t size,
                           const DetailProfile& profile);
