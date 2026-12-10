#pragma once

#include <stdint.h>

enum AppBirdnetState : uint8_t {
    RADAR_IDLE,
    RECORDING,
    UPLOADING,
    INFERRING,
    RESULT,
    SAFE_SILENCE,
    DETAIL_PREPARING,
    DETAIL_PLAYING,
    DETAIL_PAUSED,
};

void appBirdnetSetup();
void appBirdnetLoop();
void appBirdnetButton();
