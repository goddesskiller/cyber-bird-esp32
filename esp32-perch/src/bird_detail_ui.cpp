#include "bird_detail_ui.h"

#include <Arduino.h>
#include <esp_heap_caps.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "chinese_text.h"
#include "display.h"
#include "result_ui.h"
#include "ui.h"

namespace {
const uint16_t C_BG = rgb565(8, 22, 36);
const uint16_t C_HEAD = rgb565(16, 62, 82);
const uint16_t C_TEXT = RGB565_WHITE;
const uint16_t C_MUTED = rgb565(210, 226, 230);
const uint16_t C_ACCENT = RGB565_YELLOW;
const uint16_t C_ORIGIN = rgb565(70, 230, 130);
const uint16_t C_STOPOVER = rgb565(70, 200, 230);
const uint16_t C_TOWER = rgb565(255, 80, 220);
const uint16_t C_DESTINATION = rgb565(255, 160, 60);
const uint16_t C_ROUTE_BG = rgb565(6, 24, 44);
const uint16_t C_ROUTE_TEXT = rgb565(255, 208, 72);
const char DISCLAIMER[] = "典型迁飞路线 · AI 参考，非观测轨迹";
constexpr int16_t FOOTER_Y = 440;
constexpr int16_t FOOTER_HEIGHT = 40;

constexpr uint8_t DETAIL_TEXT_SIZE = 2;
constexpr uint8_t ROUTE_ORIGIN = 1;
constexpr uint8_t ROUTE_STOPOVER = 2;
constexpr uint8_t ROUTE_TOWER = 3;
constexpr uint8_t ROUTE_DESTINATION = 4;

uint16_t* s_framePixels = nullptr;
uint16_t* s_footerPixels = nullptr;

uint16_t little16(const uint8_t* data) {
    return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

uint32_t little32(const uint8_t* data) {
    return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
           ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

void ensureFrameBuffer() {
    if (!s_framePixels) {
        s_framePixels = (uint16_t*)heap_caps_malloc(480 * 480 * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
}

void framePixel(int x, int y, uint16_t color) {
    if (x >= 0 && x < MAP_WIDTH && y >= 0 && y < MAP_Y + MAP_HEIGHT) {
        s_framePixels[y * MAP_WIDTH + x] = color;
    }
}

void frameFillRect(int x, int y, int width, int height, uint16_t color) {
    if (!s_framePixels) {
        displayGfx().fillRect(x, y, width, height, color);
        return;
    }
    for (int py = y; py < y + height; py++) {
        for (int px = x; px < x + width; px++) framePixel(px, py, color);
    }
}

void frameDrawBitmap(int x, int y, const uint16_t* pixels, int width, int height) {
    if (!s_framePixels) {
        displayGfx().draw16bitRGBBitmap(x, y, (uint16_t*)pixels, width, height);
        return;
    }
    for (int py = 0; py < height; py++) {
        for (int px = 0; px < width; px++) {
            framePixel(x + px, y + py, pixels[py * width + px]);
        }
    }
}

uint16_t* s_scaledSticker = nullptr;

void frameDrawScaledSticker(const uint16_t* sticker) {
    if (!s_scaledSticker) {
        s_scaledSticker = (uint16_t*)heap_caps_malloc(176 * 176 * sizeof(uint16_t),
                                                      MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    if (!s_scaledSticker) {
        frameDrawBitmap(32, 14, sticker, 224, 224);
        return;
    }
    for (int y = 0; y < 176; y++) {
        for (int x = 0; x < 176; x++) {
            s_scaledSticker[y * 176 + x] = sticker[(y * 224 / 176) * 224 + (x * 224 / 176)];
        }
    }
    frameDrawBitmap(32, 14, s_scaledSticker, 176, 176);
}

void frameFillCircle(int x, int y, int radius, uint16_t color) {
    if (!s_framePixels) {
        displayGfx().fillCircle(x, y, radius, color);
        return;
    }
    for (int py = -radius; py <= radius; py++) {
        for (int px = -radius; px <= radius; px++) {
            if (px * px + py * py <= radius * radius) {
                framePixel(x + px, y + py, color);
            }
        }
    }
}

void frameDrawLine(int x0, int y0, int x1, int y1, uint16_t color) {
    if (!s_framePixels) {
        displayGfx().drawLine(x0, y0, x1, y1, color);
        return;
    }
    const int dx = abs(x1 - x0);
    const int sx = x0 < x1 ? 1 : -1;
    const int dy = -abs(y1 - y0);
    const int sy = y0 < y1 ? 1 : -1;
    int error = dx + dy;
    while (true) {
        framePixel(x0, y0, color);
        if (x0 == x1 && y0 == y1) break;
        const int twice = error * 2;
        if (twice >= dy) {
            error += dy;
            x0 += sx;
        }
        if (twice <= dx) {
            error += dx;
            y0 += sy;
        }
    }
}

void frameDrawBoldLine(int x0, int y0, int x1, int y1, uint16_t color) {
    frameDrawLine(x0, y0, x1, y1, color);
    frameDrawLine(x0 + 1, y0, x1 + 1, y1, color);
    frameDrawLine(x0, y0 + 1, x1, y1 + 1, color);
}

void frameText(int16_t x, int16_t y, int16_t width, int16_t height,
               const char* text, uint8_t maxSize, uint8_t minSize,
               uint16_t color, uint16_t background) {
    if (s_framePixels && chineseTextReady()) {
        resultUiTextBuffer(s_framePixels, MAP_WIDTH, MAP_Y + MAP_HEIGHT,
                           x, y, width, height, text, maxSize, minSize, color, background);
    } else {
        resultUiText(x, y, width, height, text, maxSize, minSize, color, background);
    }
}

void formatMigrationWindow(const char* value, char* output, size_t capacity) {
    const char* separator = strstr(value, "–");
    size_t separatorBytes = 3;
    if (!separator) {
        separator = strchr(value, '-');
        separatorBytes = 1;
    }
    if (!separator) {
        snprintf(output, capacity, "%s", value);
        return;
    }
    char start[32];
    const size_t startLength = (size_t)(separator - value);
    snprintf(start, sizeof(start), "%.*s", (int)startLength, value);
    const char* end = separator + separatorBytes;
    if (strstr(start, "月")) {
        snprintf(output, capacity, "%s|%s", start, end);
    } else {
        snprintf(output, capacity, "%s月|%s", start, end);
    }
}

void compactPlaceLabel(char* output, size_t capacity);

void flightPlaceLabel(const char* value, char* output, size_t capacity) {
    snprintf(output, capacity, "%s", value);
    for (const char* suffix : {"繁殖地", "越冬地", "繁殖区", "越冬区"}) {
        const size_t length = strlen(suffix);
        char* found = nullptr;
        while ((found = strstr(output, suffix))) {
            memmove(found, found + length, strlen(found + length) + 1);
        }
    }
    if (!strcmp(output, "西伯利亚南部")) snprintf(output, capacity, "西伯利亚");
    compactPlaceLabel(output, capacity);
}

uint8_t placeCodepoints(const char* text) {
    uint8_t count = 0;
    for (const uint8_t* p = (const uint8_t*)text; *p; count++) {
        p += *p < 0x80 ? 1 : *p < 0xE0 ? 2 : *p < 0xF0 ? 3 : 4;
    }
    return count;
}

void removePlaceText(char* output, const char* part) {
    const size_t length = strlen(part);
    char* found = nullptr;
    while ((found = strstr(output, part))) {
        memmove(found, found + length, strlen(found + length) + 1);
    }
}

void compactPlaceLabel(char* output, size_t capacity) {
    static const char* aliases[][2] = {
        {"西伯利亚针叶林", "西伯利亚"},
        {"印度半岛与东南亚", "印度及东南亚"},
        {"大不列颠及北爱尔兰联合王国", "英国"},
        {"美利坚合众国", "美国"},
        {"俄罗斯联邦", "俄罗斯"},
        {"澳大利亚联邦", "澳洲"},
        {"印度尼西亚共和国", "印尼"},
        {"阿拉伯联合酋长国", "阿联酋"},
        {"四川盆地边缘", "四川盆地"},
        {"青海湖周边", "青海湖"},
        {"云南高原", "云南"},
        {"蒙古高原", "蒙古"},
    };
    for (const auto& alias : aliases) {
        if (!strcmp(output, alias[0])) {
            snprintf(output, capacity, "%s", alias[1]);
            return;
        }
    }
    for (const char* part : {"联合王国", "合众国", "共和国", "王国", "帝国",
                             "自治区", "特别行政区", "省", "州", "郡",
                             "针叶林", "半岛", "高原", "盆地", "山地", "平原", "丘陵",
                             "森林", "林区", "湿地", "草原", "荒漠", "沙漠", "雨林",
                             "河谷", "沿岸", "沿海", "内陆", "边缘", "周边", "附近",
                             "地区", "区域", "地带"}) {
        if (placeCodepoints(output) <= 6) return;
        removePlaceText(output, part);
    }
    for (const char* part : {"东北部", "东南部", "西北部", "西南部",
                             "北部", "南部", "东部", "西部", "中部"}) {
        if (placeCodepoints(output) <= 6) return;
        removePlaceText(output, part);
    }
}

uint16_t routeColor(uint8_t role) {
    if (role == ROUTE_ORIGIN) return C_ORIGIN;
    if (role == ROUTE_TOWER) return C_TOWER;
    if (role == ROUTE_DESTINATION) return C_DESTINATION;
    return C_STOPOVER;
}

void drawRouteArrow(int x0, int y0, int x1, int y1, uint16_t color) {
    const float dx = (float)(x1 - x0);
    const float dy = (float)(y1 - y0);
    const float length = sqrtf(dx * dx + dy * dy);
    if (length < 12.0f) return;
    const float ux = dx / length;
    const float uy = dy / length;
    const int mx = (x0 + x1) / 2;
    const int my = (y0 + y1) / 2;
    const int leftX = lroundf(mx - ux * 5.0f + uy * 3.0f);
    const int leftY = lroundf(my - uy * 5.0f - ux * 3.0f);
    const int rightX = lroundf(mx - ux * 5.0f - uy * 3.0f);
    const int rightY = lroundf(my - uy * 5.0f + ux * 3.0f);
    frameDrawBoldLine(mx, my, leftX, leftY, color);
    frameDrawBoldLine(mx, my, rightX, rightY, color);
}
}

const char* WORLD_FILE = "world.rgb565";

bool birdDetailWarmupStep() {
    if (s_footerPixels) return true;
    if (!chineseTextReady() || !chineseTextWarmupStep()) return false;
    s_footerPixels = (uint16_t*)heap_caps_malloc(MAP_WIDTH * FOOTER_HEIGHT * sizeof(uint16_t),
                                                 MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_footerPixels) return false;
    for (int pixel = 0; pixel < MAP_WIDTH * FOOTER_HEIGHT; pixel++) s_footerPixels[pixel] = C_BG;
    chineseTextSetWeight(700);
    const int footerWidth = uiTextWidth(DISCLAIMER, 1);
    const int footerX = (MAP_WIDTH - footerWidth) / 2;
    resultUiTextBuffer(s_footerPixels, MAP_WIDTH, FOOTER_HEIGHT, footerX,
                       (FOOTER_HEIGHT - 18) / 2, footerWidth, 18,
                       DISCLAIMER, 1, 1, C_MUTED, C_BG);
    chineseTextSetWeight(400);
    Serial.println("detail: fixed footer cached");
    return true;
}

void birdDetailDrawInfoStep(uint8_t step, const CacheEntry& entry, const DetailProfile& profile,
                            const uint16_t* sticker) {
    ensureFrameBuffer();
    constexpr int rightX = 236;
    constexpr int rightWidth = 228;
    const int16_t rightRowY[] = {16, 61, 106, 151};
    if (step == 0) {
        frameFillRect(0, 0, MAP_WIDTH, MAP_Y, C_HEAD);
        frameFillRect(0, 204, MAP_WIDTH, MAP_Y - 204, C_ROUTE_BG);
        frameFillRect(0, 204, MAP_WIDTH, 2, C_ACCENT);
        if (sticker) frameDrawScaledSticker(sticker);
        return;
    }
    if (step == 1) {
        const int nameWidth = uiTextWidth(entry.zh, DETAIL_TEXT_SIZE);
        frameText(rightX, rightRowY[0], nameWidth, 42, entry.zh,
                  DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_TEXT, C_HEAD);
        return;
    }
    if (step == 2) {
        char migration[96];
        formatMigrationWindow(profile.migrationWindow, migration, sizeof(migration));
        char timeLabel[128];
        char* migrationSeparator = strchr(migration, '|');
        if (migrationSeparator) {
            *migrationSeparator = 0;
            const char* endMonth = migrationSeparator + 1;
            snprintf(timeLabel, sizeof(timeLabel), "起飞：%s", migration);
            const int startWidth = uiTextWidth(timeLabel, DETAIL_TEXT_SIZE);
            const int arrowX = rightX + startWidth + 10;
            const int arrowY = 80;
            frameText(rightX, rightRowY[1], startWidth, 42, timeLabel,
                      DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_MUTED, C_HEAD);
            frameDrawBoldLine(arrowX, arrowY, arrowX + 18, arrowY, C_MUTED);
            frameDrawBoldLine(arrowX + 18, arrowY, arrowX + 11, arrowY - 6, C_MUTED);
            frameDrawBoldLine(arrowX + 18, arrowY, arrowX + 11, arrowY + 6, C_MUTED);
            frameText(arrowX + 28, rightRowY[1], rightWidth - startWidth - 38, 42,
                      endMonth, DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_MUTED, C_HEAD);
        } else {
            snprintf(timeLabel, sizeof(timeLabel), "起飞：%s", migration);
            frameText(rightX, rightRowY[1], rightWidth, 42, timeLabel,
                      DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_MUTED, C_HEAD);
        }
        return;
    }
    if (step == 3) {
        char distanceLabel[128];
        snprintf(distanceLabel, sizeof(distanceLabel), "航程：%s", profile.distanceText);
        frameText(rightX, rightRowY[2], rightWidth, 42, distanceLabel,
                  DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_MUTED, C_HEAD);
        return;
    }
    if (step == 4) {
        frameText(rightX, rightRowY[3], rightWidth, 42, "经停：杭州塔台",
                  DETAIL_TEXT_SIZE, DETAIL_TEXT_SIZE, C_MUTED, C_HEAD);
        return;
    }
    if (step != 5 && step != 6) return;
    char originPlace[96];
    char destinationPlace[96];
    flightPlaceLabel(profile.origin, originPlace, sizeof(originPlace));
    flightPlaceLabel(profile.destination, destinationPlace, sizeof(destinationPlace));
    char originLabel[96];
    char destinationLabel[96];
    snprintf(originLabel, sizeof(originLabel), "%s繁殖地", originPlace);
    snprintf(destinationLabel, sizeof(destinationLabel), "%s越冬地", destinationPlace);
    constexpr int routeSize = DETAIL_TEXT_SIZE;
    const int originWidth = uiTextWidth(originLabel, routeSize);
    const int destinationWidth = uiTextWidth(destinationLabel, routeSize);
    const int routeWidth = originWidth + destinationWidth + 44;
    const int routeX = routeWidth < MAP_WIDTH ? (MAP_WIDTH - routeWidth) / 2 : 0;
    const int routeArrowX = routeX + originWidth + 12;
    const int routeArrowY = 241;
    if (step == 5) {
        frameText(routeX, 222, originWidth, 42, originLabel, routeSize, routeSize, C_ROUTE_TEXT, C_ROUTE_BG);
        frameDrawBoldLine(routeArrowX, routeArrowY, routeArrowX + 20, routeArrowY, C_ROUTE_TEXT);
        frameDrawBoldLine(routeArrowX + 20, routeArrowY, routeArrowX + 12, routeArrowY - 7, C_ROUTE_TEXT);
        frameDrawBoldLine(routeArrowX + 20, routeArrowY, routeArrowX + 12, routeArrowY + 7, C_ROUTE_TEXT);
    } else {
        frameText(routeArrowX + 32, 222, destinationWidth, 42,
                  destinationLabel, routeSize, routeSize, C_ROUTE_TEXT, C_ROUTE_BG);
    }
}

void birdDetailDrawInfo(const CacheEntry& entry, const DetailProfile& profile, const uint16_t* sticker) {
    for (uint8_t step = 0; step < DETAIL_INFO_STEPS; step++) {
        birdDetailDrawInfoStep(step, entry, profile, sticker);
    }
}

bool birdDetailValidateMap(const uint8_t* data, size_t size) {
    if (!data || size < 12 || memcmp(data, "PRTE", 4)) return false;
    const uint16_t version = little16(data + 4);
    const uint16_t reserved = little16(data + 6);
    const uint32_t count = little32(data + 8);
    if (version != 1 || reserved != 0 || count < 3 || count > 7 || size != 12 + count * 8) return false;
    uint8_t towers = 0;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t* point = data + 12 + i * 8;
        const uint8_t role = point[5];
        if (little16(point) > 1000 || little16(point + 2) > 400 ||
            point[4] == 0 || role > ROUTE_DESTINATION || little16(point + 6) != 0) return false;
        if (i == 0 && role != ROUTE_ORIGIN) return false;
        if (i + 1 == count && role != ROUTE_DESTINATION) return false;
        if (i > 0 && i + 1 < count && role != ROUTE_STOPOVER && role != ROUTE_TOWER) return false;
        if (role == ROUTE_TOWER) towers++;
    }
    return towers == 1;
}

bool birdDetailDrawMapStep(uint8_t step, const uint16_t* world, const uint8_t* mapData, size_t size,
                           const DetailProfile& profile) {
    if (!world || !birdDetailValidateMap(mapData, size)) return false;
    if (step == 0) {
        frameDrawBitmap(0, MAP_Y, world, MAP_WIDTH, MAP_HEIGHT);
        return true;
    }
    const uint32_t count = little32(mapData + 8);
    if (step == 1) {
        if (strcmp(profile.movement, "resident")) {
            for (uint32_t i = 0; i + 1 < count; i++) {
                const uint8_t* a = mapData + 12 + i * 8;
                const uint8_t* b = a + 8;
                const int x0 = (int)(little16(a) * (MAP_WIDTH - 1) / 1000);
                const int y0 = MAP_Y + (int)(little16(a + 2) * (MAP_HEIGHT - 1) / 400);
                const int x1 = (int)(little16(b) * (MAP_WIDTH - 1) / 1000);
                const int y1 = MAP_Y + (int)(little16(b + 2) * (MAP_HEIGHT - 1) / 400);
                frameDrawLine(x0, y0, x1, y1, C_STOPOVER);
                drawRouteArrow(x0, y0, x1, y1, C_ACCENT);
            }
        }
        for (uint32_t i = 0; i < count; i++) {
            const uint8_t* point = mapData + 12 + i * 8;
            const uint8_t role = point[5];
            const int x = (int)(little16(point) * (MAP_WIDTH - 1) / 1000);
            const int y = MAP_Y + (int)(little16(point + 2) * (MAP_HEIGHT - 1) / 400);
            int radius = point[4] * MAP_WIDTH / 1000 / 10;
            if (role == ROUTE_TOWER) radius += 2;
            frameFillCircle(x, y, radius > 1 ? radius : 1, routeColor(role));
        }
        return true;
    }
    if (step == 2) {
        frameFillRect(0, MAP_Y + MAP_HEIGHT, MAP_WIDTH, 480 - MAP_Y - MAP_HEIGHT, C_BG);
        frameFillRect(0, FOOTER_Y, MAP_WIDTH, FOOTER_HEIGHT, C_BG);
        if (!s_footerPixels) birdDetailWarmupStep();
        if (s_footerPixels) {
            frameDrawBitmap(0, FOOTER_Y, s_footerPixels, MAP_WIDTH, FOOTER_HEIGHT);
            return true;
        }
        const int footerWidth = uiTextWidth(DISCLAIMER, 1);
        const int footerX = (MAP_WIDTH - footerWidth) / 2;
        if (s_framePixels && chineseTextReady()) {
            resultUiTextBuffer(s_framePixels, MAP_WIDTH, MAP_Y + MAP_HEIGHT,
                               footerX, 442, footerWidth, 18, DISCLAIMER,
                               1, 1, C_MUTED, C_BG);
        } else {
            resultUiText(footerX, 442, footerWidth, 18, DISCLAIMER,
                         1, 1, C_MUTED, C_BG);
        }
        return true;
    }
    if (step == 3 && s_framePixels) {
        displayGfx().draw16bitRGBBitmap(0, 0, s_framePixels, MAP_WIDTH, MAP_Y + MAP_HEIGHT);
        if (s_footerPixels) {
            displayGfx().draw16bitRGBBitmap(0, FOOTER_Y, s_footerPixels, MAP_WIDTH, FOOTER_HEIGHT);
        } else {
            displayGfx().fillRect(0, MAP_Y + MAP_HEIGHT, MAP_WIDTH,
                                  480 - MAP_Y - MAP_HEIGHT, C_BG);
        }
    }
    return true;
}

bool birdDetailDrawMap(const uint16_t* world, const uint8_t* mapData, size_t size,
                       const DetailProfile& profile) {
    for (uint8_t step = 0; step < DETAIL_MAP_STEPS; step++) {
        if (!birdDetailDrawMapStep(step, world, mapData, size, profile)) return false;
    }
    return true;
}
