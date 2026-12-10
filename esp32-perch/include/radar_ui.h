#pragma once

#include <stdint.h>

enum class RadarPhase : uint8_t {
    STBY,
    REC,
    AI,
};

struct RadarState {
    RadarPhase phase = RadarPhase::STBY;
    uint8_t window = 0;
    uint8_t maxWindows = 5;
    float bestConfidence = 0.0f;
    uint32_t frame = 0;
    const char* detail = nullptr;
    uint16_t detailColor = 0xFFFF;
    int16_t lockX = -1;
    int16_t lockY = -1;
};

void radarUiReset();
void radarUiDraw(const RadarState& state);
