#include "display.h"

#include <Arduino.h>
#include <Wire.h>
#include <esp_heap_caps.h>
#include <math.h>
#include <stdlib.h>

#include "board_config.h"

static Arduino_ESP32QSPI s_bus(
    board::LCD_CS, board::LCD_SCLK,
    board::LCD_SDIO0, board::LCD_SDIO1, board::LCD_SDIO2, board::LCD_SDIO3);
static Arduino_CO5300 s_gfx(
    &s_bus, board::LCD_RESET, 0, board::LCD_WIDTH, board::LCD_HEIGHT, 0, 0, 0, 0);

PsramCanvas::PsramCanvas(int16_t w, int16_t h, int16_t x, int16_t y)
    : Arduino_Canvas(w, h, &s_gfx, x, y) {}

bool PsramCanvas::begin(int32_t) {
    if (_framebuffer) return true;
    const size_t bytes = (size_t)width() * (size_t)height() * sizeof(uint16_t);
    _framebuffer = (uint16_t*)heap_caps_aligned_alloc(
        16, bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return _framebuffer != nullptr;
}

static bool clipSegment(float& x0, float& y0, float& x1, float& y1,
                        int16_t w, int16_t h, float margin) {
    const float dx = x1 - x0;
    const float dy = y1 - y0;
    float t0 = 0.0f;
    float t1 = 1.0f;

    const auto test = [&](float p, float q) {
        if (p == 0.0f) return q >= 0.0f;
        const float r = q / p;
        if (p < 0.0f) {
            if (r > t1) return false;
            if (r > t0) t0 = r;
        } else {
            if (r < t0) return false;
            if (r < t1) t1 = r;
        }
        return true;
    };

    if (!test(-dx, x0 + margin) || !test(dx, (float)w - 1.0f + margin - x0)
        || !test(-dy, y0 + margin) || !test(dy, (float)h - 1.0f + margin - y0)) {
        return false;
    }

    const float nx0 = x0 + t0 * dx;
    const float ny0 = y0 + t0 * dy;
    const float nx1 = x0 + t1 * dx;
    const float ny1 = y0 + t1 * dy;
    x0 = nx0;
    y0 = ny0;
    x1 = nx1;
    y1 = ny1;
    return true;
}

void PsramCanvas::drawSpot(int32_t x, int32_t y, float r, uint16_t color) {
    if (!_framebuffer || !isfinite(r) || r <= 0.0f) return;
    const float maxDimension = (float)(width() > height() ? width() : height());
    if (r > maxDimension * 2.0f) return;
    const float fx = (float)x;
    const float fy = (float)y;
    if (fx + r < 0.0f || fy + r < 0.0f
        || fx - r > (float)(width() - 1) || fy - r > (float)(height() - 1)) {
        return;
    }

    int16_t radius = (int16_t)(r + 0.5f);
    if (radius < 1) radius = 1;
    fillCircle(x, y, radius, color);
}

void PsramCanvas::drawWedgeLine(int32_t x0, int32_t y0, int32_t x1, int32_t y1,
                                float r0, float r1, uint16_t color) {
    if (!_framebuffer || !isfinite(r0) || !isfinite(r1)) return;
    if (r0 < 0.0f) r0 = 0.0f;
    if (r1 < 0.0f) r1 = 0.0f;

    const float maxR = r0 > r1 ? r0 : r1;
    const float maxDimension = (float)(width() > height() ? width() : height());
    if (maxR > maxDimension * 2.0f) return;

    float fx0 = (float)x0;
    float fy0 = (float)y0;
    float fx1 = (float)x1;
    float fy1 = (float)y1;
    if (fmaxf(fx0, fx1) + maxR < 0.0f || fmaxf(fy0, fy1) + maxR < 0.0f
        || fminf(fx0, fx1) - maxR > (float)(width() - 1)
        || fminf(fy0, fy1) - maxR > (float)(height() - 1)) {
        return;
    }
    if (!clipSegment(fx0, fy0, fx1, fy1, width(), height(), maxR)) return;

    const float dx = fx1 - fx0;
    const float dy = fy1 - fy0;
    const float len = sqrtf(dx * dx + dy * dy);
    if (len < 1.0f) {
        drawSpot((int32_t)lroundf(fx1), (int32_t)lroundf(fy1), maxR, color);
        return;
    }

    const float px = -dy / len;
    const float py = dx / len;
    const int16_t ax0 = (int16_t)lroundf(fx0 + px * r0);
    const int16_t ay0 = (int16_t)lroundf(fy0 + py * r0);
    const int16_t bx0 = (int16_t)lroundf(fx0 - px * r0);
    const int16_t by0 = (int16_t)lroundf(fy0 - py * r0);
    const int16_t ax1 = (int16_t)lroundf(fx1 + px * r1);
    const int16_t ay1 = (int16_t)lroundf(fy1 + py * r1);
    const int16_t bx1 = (int16_t)lroundf(fx1 - px * r1);
    const int16_t by1 = (int16_t)lroundf(fy1 - py * r1);

    fillTriangle(ax0, ay0, ax1, ay1, bx1, by1, color);
    fillTriangle(ax0, ay0, bx1, by1, bx0, by0, color);
    drawSpot((int32_t)lroundf(fx0), (int32_t)lroundf(fy0), r0, color);
    drawSpot((int32_t)lroundf(fx1), (int32_t)lroundf(fy1), r1, color);
}

bool boardDisplayBegin() {
    Wire.begin(board::IIC_SDA, board::IIC_SCL);
    if (!s_gfx.begin(80000000)) return false;
    s_bus.writeC8D8(0x36, 0xA0);
    s_gfx.fillScreen(RGB565_BLACK);
    s_gfx.setBrightness(200);
    return true;
}

Arduino_CO5300& displayGfx() { return s_gfx; }
Arduino_ESP32QSPI& displayBus() { return s_bus; }

void displaySetBrightness(uint8_t value) { s_gfx.setBrightness(value); }

void displaySetSleep(bool sleep) {
    if (sleep) s_gfx.displayOff();
    else s_gfx.displayOn();
}
