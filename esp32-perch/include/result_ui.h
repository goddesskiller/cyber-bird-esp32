#pragma once

#include <stdint.h>

#include "bird_cache.h"

constexpr int16_t RESULT_HEADER_H = 184;
constexpr int16_t RESULT_LEFT_WIDTH = 264;
constexpr int16_t RESULT_STICKER_SIZE = 160;
constexpr int16_t RESULT_STICKER_SOURCE_SIZE = 224;
constexpr int16_t RESULT_STICKER_X = 298;
constexpr int16_t RESULT_STICKER_Y = 12;
constexpr int16_t RESULT_ANIMATION_X = 1;
constexpr int16_t RESULT_ANIMATION_Y = 200;
constexpr int16_t RESULT_ANIMATION_W = 478;
constexpr int16_t RESULT_ANIMATION_H = 232;
constexpr int16_t RESULT_FOOTER_Y = 440;
constexpr int16_t RESULT_FOOTER_H = 40;
static_assert(RESULT_ANIMATION_Y - RESULT_HEADER_H >= 16,
              "animation needs a generous gap below the header");
static_assert(RESULT_FOOTER_Y - (RESULT_ANIMATION_Y + RESULT_ANIMATION_H) >= 8,
              "animation needs a clear gap above the footer");

enum class TextFitResult : uint8_t {
    OK,
    SHRUNK,
    ELLIPSIZED,
    MISSING,
    FAILED,
};

TextFitResult resultUiText(int16_t x, int16_t y, int16_t width, int16_t height,
                           const char* text, uint8_t maxSize, uint8_t minSize,
                           uint16_t color, uint16_t background = 0x0000);
TextFitResult resultUiTextBuffer(uint16_t* pixels, int bufferWidth, int bufferHeight,
                                 int16_t x, int16_t y, int16_t width, int16_t height,
                                 const char* text, uint8_t maxSize, uint8_t minSize,
                                 uint16_t color, uint16_t background = 0x0000);
void resultUiDraw(const CacheEntry& entry, float confidence, const char* status = nullptr);
