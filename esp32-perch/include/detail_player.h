#pragma once

#include <stdint.h>

enum DetailPlayerState : uint8_t {
    DETAIL_PLAYER_IDLE,
    DETAIL_PLAYER_RENDERING,
    DETAIL_PLAYER_WAITING,
    DETAIL_PLAYER_PLAYING,
    DETAIL_PLAYER_PAUSED,
    DETAIL_PLAYER_FINISHED,
    DETAIL_PLAYER_ERROR,
};

enum DetailPlayerView : uint8_t {
    DETAIL_VIEW_MAP,
};

bool detailPlayerStart(const char* scientificName, const char* mapVersion, const char* recipeVersion);
bool detailPlayerStartLive(const char* scientificName, const char* mapVersion, const char* session);
bool detailPlayerPlayNarration();
void detailPlayerTogglePause();
void detailPlayerTick();
void detailPlayerStop();
DetailPlayerState detailPlayerState();
DetailPlayerView detailPlayerView();
uint32_t detailPlayerPositionMs();
const char* detailPlayerError();
