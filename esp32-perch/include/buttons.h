#pragma once

#include <stdint.h>

enum : uint8_t { BTN_A = 0, BTN_B = 1, BTN_C = 2 };

enum SwipeDir : uint8_t {
    SWIPE_NONE = 0,
    SWIPE_LEFT = 1,
    SWIPE_RIGHT = 2,
    SWIPE_UP = 3,
    SWIPE_DOWN = 4,
};

void buttonsBegin();
void buttonsUpdate();
bool btnPressedFor(uint8_t index, uint32_t ms);
bool btnWasReleased(uint8_t index);
bool buttonsTakeTap(int16_t x0, int16_t y0, int16_t x1, int16_t y1);
void buttonsClearTap();
SwipeDir buttonsTakeSwipe();
bool buttonsAreTouch();

#define TOUCH_HIT_Y 398
