#include "app_dual_mode.h"

#include <Arduino.h>
#include <esp_heap_caps.h>
#include <esp_ota_ops.h>
#include <stdio.h>
#include <string.h>

#include "audio.h"
#include "bird_cache.h"
#include "bird_data.h"
#include "bird_gallery.h"
#include "board_power.h"
#include "buttons.h"
#include "chinese_text.h"
#include "chorus.h"
#include "display.h"
#include "galaxy.h"
#include "http_birdnet.h"
#include "mic_input.h"
#include "perch_user_config.h"
#include "radar_ui.h"
#include "result_ui.h"
#include "ui.h"

namespace {
enum DualScreen : uint8_t {
    SCREEN_GALLERY = 0,   // 开机默认：浙江 666 种沉浸极限大图图鉴
    SCREEN_SYNTH = 1,     // 全屏沉浸「森林晨鸣 / 群鸟合唱」
    SCREEN_QUIZ = 2,      // 杭州 510 种鸟专属「猜猜我是谁」听声猜鸟小游戏
    SCREEN_RADAR = 3,     // 在线识鸟（按实体键 GPIO18 触发，连上 iPhone 热点后可用）
    SCREEN_RESULT = 4,    // 在线识鸟结果页
};

constexpr int PIN_BTN = 18;
constexpr uint32_t FRAME_INTERVAL_MS = 40;  // 25 Hz

// 沉浸极限大图布局常量（顶部 88px 居中标题+星星，避开圆角；下方 388x388 满屏居中巨图，100% 零重叠）
constexpr int16_t GAL_TITLE_H = 88;
constexpr int16_t GAL_STICKER_X = 46;
constexpr int16_t GAL_STICKER_Y = 88;
constexpr int16_t GAL_STICKER_SIZE = 388;  // 388x388 满屏居中鸟贴纸（避开顶部标题与圆角）
constexpr int16_t GAL_OVL_Y = 250;         // 呼出操作栏起始 Y（总高 230px，顶部含音量条+电量行）
constexpr int16_t GAL_VOL_Y = 250;
constexpr int16_t GAL_VOL_H = 6;
constexpr int16_t GAL_TOP_ROW_Y = 282;
constexpr int16_t GAL_TOP_ROW_H = 84;
constexpr int16_t GAL_BAR_Y = 374;
constexpr int16_t GAL_BAR_H = 98;
constexpr uint32_t GAL_OVERLAY_TIMEOUT_MS = 4000;

// 图鉴页轮播模式（按真实鸟鸣完整句数触发切换，绝不半截掐断鸟叫）
enum GalleryPlayMode : uint8_t {
    PLAY_1_SONG = 0,      // 叫1声
    PLAY_2_SONGS = 1,     // 叫2声（开机默认）
    PLAY_3_SONGS = 2,     // 叫3声
    PLAY_CONTINUOUS = 3,  // 连续叫
    PLAY_OFF = 4,         // 已静音
    PLAY_MODE_COUNT = 5,
};

DualScreen s_screen = SCREEN_GALLERY;
uint32_t s_lastFrameMs = 0;
uint32_t s_radarFrame = 0;

// 实体按键状态（带 60ms 释放防抖 + 长按防连发锁）
bool s_hwDown = false;
bool s_hwLongHandled = false;
uint32_t s_hwDownMs = 0;
uint32_t s_hwUpSinceMs = 0;

// 图鉴状态
int s_galleryIdx = 0;
bool s_galleryHasSynth = false;
bool s_playing = false;   // 开机/切换后默认静音，等用户点击「▶ 开始」或短按 KEY 再发声
bool s_favOnly = false;   // 收藏夹筛选模式（仅浏览已收藏鸟种）
GalleryPlayMode s_playMode = PLAY_3_SONGS;  // 默认叫3声后自动切下一只（够听清又不腻）
CacheEntry s_curGalleryEntry;               // 缓存当前鸟信息，开关抽屉/点收藏/播停无需重读 TF 卡
uint32_t s_songDoneAtMs = 0;
bool s_songDoneWaiting = false;
bool s_overlayVisible = false;
uint32_t s_overlayUntil = 0;
bool s_headerVisible = true;          // 顶部文字自动隐藏：4 秒后消失进入纯净全屏，切鸟或轻点屏幕再出现
uint32_t s_headerUntil = 0;
uint32_t s_volToastUntil = 0;
uint32_t s_hintUntil = 0;  // 首次开机 2.5 秒手势轻引导
PsramCanvas s_screenCanvas(480, 480, 0, 0);  // 全屏 480x480 PSRAM 离屏缓冲：零竖线、零横纹、零重读卡
PsramCanvas s_ovlCanvas(480, 480 - GAL_OVL_Y, 0, GAL_OVL_Y);
uint16_t* s_stickerTmp = nullptr;            // 复用 224x224 贴纸读卡缓冲，避免反复 malloc/free
bool s_galleryCanvasValid = false;

// 无操作自动息屏省电状态（静音无操作 2 分钟调暗，3 分钟息屏，轻点或按 KEY 唤醒）
constexpr uint32_t IDLE_DIM_MS = 120000;
constexpr uint32_t IDLE_SLEEP_MS = 180000;
uint32_t s_lastActivityMs = 0;
bool s_screenDimmed = false;
bool s_screenAsleep = false;

void wakeAndTouchActivity() {
    s_lastActivityMs = millis();
    if (s_screenAsleep) {
        s_screenAsleep = false;
        s_screenDimmed = false;
        displaySetSleep(false);
        displaySetBrightness(200);
    } else if (s_screenDimmed) {
        s_screenDimmed = false;
        displaySetBrightness(200);
    }
}

// 杭州专属「猜猜我是谁」游戏状态（支持一键切换「杭州全库」↔「♥我的收藏」）
int s_quizIdx = -1;
bool s_quizRevealed = false;
bool s_quizFavOnly = false;
int s_quizSolvedCount = 0;
CacheEntry s_quizEntry;

// 森林晨鸣合唱状态（支持切换「随机森林」↔「♥我的收藏合唱团」）
bool s_forestFavOnly = false;

// 在线识鸟状态
bool s_resultHasSynth = false;
uint32_t s_toastUntil = 0;

// 儿童护耳音量调节（软上限 USER_MAX_VOLUME = 75%）
void adjustKidSafeVolume(float delta) {
    float v = audioGetVolume() + delta;
    if (v < 0.08f) v = 0.08f;
    if (v > USER_MAX_VOLUME) v = USER_MAX_VOLUME;
    audioSetVolume(v);
}

const char* playModeLabel(GalleryPlayMode mode) {
    switch (mode) {
        case PLAY_1_SONG: return "叫1声";
        case PLAY_2_SONGS: return "叫2声";
        case PLAY_3_SONGS: return "叫3声";
        case PLAY_CONTINUOUS: return "连续叫";
        case PLAY_OFF: return "已静音";
        default: return "叫2声";
    }
}

uint32_t playModeTargetSongs(GalleryPlayMode mode) {
    switch (mode) {
        case PLAY_1_SONG: return 1;
        case PLAY_2_SONGS: return 2;
        case PLAY_3_SONGS: return 3;
        default: return 0;
    }
}

const char* rarityStarsText(uint8_t rarity) {
    if (rarity >= 3) return "★★★";
    if (rarity == 2) return "★★";
    return "★";
}

const char* rarityLabelText(uint8_t rarity) {
    if (rarity >= 3) return "公园常见";
    if (rarity == 2) return "郊野可见";
    return "稀有偶见";
}

// 仅在真正连上 iPhone 热点时在右上角提示绿色“识鸟”入口（离线完全隐藏）
void drawOnlineBadgeIfConnected() {
    if (!httpBirdnetWifiConnected()) return;
    const int16_t bx = 388;
    const int16_t by = 8;
    const int16_t bw = 84;
    const int16_t bh = 30;
    const uint16_t bg = rgb565(20, 148, 84);
    displayGfx().fillRoundRect(bx, by, bw, bh, 8, bg);
    const char* label = "识鸟";
    const int tw = uiTextWidth(label, 2);
    const int tx = bx + (bw - (tw > 0 ? tw : 40)) / 2;
    uiDrawText(tx, by + 5, 2, RGB565_WHITE, bg, label);
}

void showToast(const char* msg, uint32_t durationMs = 2000) {
    constexpr int16_t Y = 208;
    constexpr int16_t H = 64;
    const uint16_t bg = rgb565(24, 36, 56);
    const uint16_t border = rgb565(255, 204, 68);
    PsramCanvas tc(480, H, 0, Y);
    if (tc.begin()) {
        tc.fillScreen(rgb565(16, 62, 82));
        tc.fillRoundRect(24, 2, 432, H - 4, 16, bg);
        tc.drawRoundRect(24, 2, 432, H - 4, 16, border);
        tc.drawRoundRect(25, 3, 430, H - 6, 15, border);
        chineseTextSetWeight(600);
        const int tw = uiTextWidth(msg, 2);
        const int16_t tx = (tw > 0 && tw < 416) ? (int16_t)((480 - tw) / 2) : 36;
        chineseTextDrawBuffer(tc.getFramebuffer(), 480, H, tx, 16, 2, RGB565_WHITE, bg, msg);
        chineseTextSetWeight(400);
        constexpr int16_t STRIP_H = 32;
        for (int16_t sy = 0; sy < H; sy += STRIP_H) {
            const int16_t sh = (sy + STRIP_H <= H) ? STRIP_H : (H - sy);
            displayGfx().draw16bitRGBBitmap(0, Y + sy, tc.getFramebuffer() + (size_t)sy * 480, 480, sh);
        }
    }
    s_toastUntil = millis() + durationMs;
}

// 全宽 480x32 偶对齐大块条带刷屏（480*32 = 15360 <= 16384 px，握手减半，零竖纹、零横纹！）
void flushScreenStrips(int16_t yStart = 0, int16_t yEnd = 480) {
    uint16_t* fb = s_screenCanvas.getFramebuffer();
    if (!fb) return;
    int16_t y0 = yStart & ~1;
    if (y0 < 0) y0 = 0;
    int16_t y1 = (yEnd + 1) & ~1;
    if (y1 > 480) y1 = 480;
    constexpr int16_t STRIP_H = 32;
    for (int16_t sy = y0; sy < y1; sy += STRIP_H) {
        const int16_t sh = (sy + STRIP_H <= y1) ? STRIP_H : (y1 - sy);
        displayGfx().draw16bitRGBBitmap(0, sy, fb + (size_t)sy * 480, 480, sh);
    }
}

// 预计算横坐标查找表（查表替代 15 万次整数除法），高速绘制缩放贴纸到全屏 PSRAM 缓冲
void blitScaledStickerToScreen(const uint16_t* src224, int16_t dstX, int16_t dstY,
                               int16_t dstSize, uint16_t bg) {
    uint16_t* fb = s_screenCanvas.getFramebuffer();
    if (!fb || !src224 || dstSize <= 0 || dstSize > 480) return;
    static int16_t s_cachedSize = 0;
    static int16_t s_sxMap[480];
    if (s_cachedSize != dstSize) {
        for (int16_t x = 0; x < dstSize; x++) {
            s_sxMap[x] = (int16_t)((int32_t)x * RESULT_STICKER_SOURCE_SIZE / dstSize);
        }
        s_cachedSize = dstSize;
    }
    for (int16_t y = 0; y < dstSize; y++) {
        const int16_t py = dstY + y;
        if (py < 0 || py >= 480) continue;
        const int16_t sy = s_sxMap[y];
        const uint16_t* srcRow = src224 + sy * RESULT_STICKER_SOURCE_SIZE;
        uint16_t* dstRow = fb + (size_t)py * 480 + dstX;
        for (int16_t x = 0; x < dstSize; x++) {
            const uint16_t px = srcRow[s_sxMap[x]];
            dstRow[x] = (px == RGB565_BLACK) ? bg : px;
        }
    }
}

// 在全屏 PSRAM 缓冲上绘制居中大字鸟名（白）+ 生僻字拼音（淡黄），避开 2.16" 四角圆角
void drawTitleToScreenCanvas(const char* text, int16_t centerX, int16_t maxW,
                             int16_t topY, uint16_t bg) {
    uint16_t* fb = s_screenCanvas.getFramebuffer();
    if (!fb || !text || !*text) return;
    const uint16_t cPinyin = rgb565(255, 232, 110);  // 柔和淡黄色

    uint8_t titleSize = 2;
    int totalW = 0;
    for (int sz = 3; sz >= 2; sz--) {
        const int w = uiTextWidth(text, (uint8_t)sz);
        if (w > 0 && w <= maxW) {
            titleSize = (uint8_t)sz;
            totalW = w;
            break;
        }
    }
    if (totalW <= 0) {
        totalW = uiTextWidth(text, 2);
        titleSize = 2;
    }

    int16_t curX = (int16_t)(centerX - totalW / 2);
    if (curX < 44) curX = 44;
    const int16_t drawY = (int16_t)(topY + ((titleSize >= 3) ? 4 : 14));

    const char* p = text;
    while (*p) {
        char seg[64];
        bool isPinyin = false;
        size_t len = 0;
        if (*p == '(') {
            isPinyin = true;
            while (*p && len + 1 < sizeof(seg)) {
                seg[len++] = *p;
                if (*p++ == ')') break;
            }
        } else {
            while (*p && *p != '(' && len + 1 < sizeof(seg)) {
                seg[len++] = *p++;
            }
        }
        seg[len] = 0;
        if (len > 0) {
            chineseTextDrawBuffer(fb, 480, 480, curX, drawY, titleSize,
                                  isPinyin ? cPinyin : RGB565_WHITE, bg, seg);
            const int sw = uiTextWidth(seg, titleSize);
            curX += (sw > 0 ? sw : 0);
        }
    }
}

void drawCenteredTextToScreen(int16_t y, uint8_t size, uint16_t fg, uint16_t bg, const char* text) {
    uint16_t* fb = s_screenCanvas.getFramebuffer();
    if (!fb || !text || !*text) return;
    const int tw = uiTextWidth(text, size);
    int16_t x = (tw > 0 && tw < 440) ? (int16_t)((480 - tw) / 2) : 20;
    if (x < 20) x = 20;
    chineseTextDrawBuffer(fb, 480, 480, x, y, size, fg, bg, text);
}

void drawGalleryVolumeBar() {
    const float ratio = audioGetVolume() / USER_MAX_VOLUME;
    const int fill = (int)((ratio > 1.0f ? 1.0f : ratio) * 480.0f + 0.5f);
    const uint16_t cAccent = rgb565(255, 196, 54);  // 暖阳黄橙
    const uint16_t cTrack = rgb565(22, 64, 92);
    displayGfx().fillRect(0, GAL_VOL_Y, fill, GAL_VOL_H, cAccent);
    if (fill < 480) {
        displayGfx().fillRect(fill, GAL_VOL_Y, 480 - fill, GAL_VOL_H, cTrack);
    }
}

void drawMiniVolumeBar() {
    const float ratio = audioGetVolume() / USER_MAX_VOLUME;
    const int fill = (int)((ratio > 1.0f ? 1.0f : ratio) * 480.0f + 0.5f);
    const uint16_t cAccent = rgb565(255, 196, 54);
    const uint16_t cTrack = rgb565(12, 46, 62);
    displayGfx().fillRect(0, 474, fill, 6, cAccent);
    if (fill < 480) {
        displayGfx().fillRect(fill, 474, 480 - fill, 6, cTrack);
    }
    s_volToastUntil = millis() + 1500;
}

void clearMiniVolumeBar(uint16_t bg) {
    displayGfx().fillRect(0, 474, 480, 6, bg);
    s_volToastUntil = 0;
}

void drawFirstBootGestureHint() {
    const uint16_t bg = rgb565(24, 94, 122);
    const uint16_t border = rgb565(255, 232, 110);
    // 用偶对齐离屏缓冲绘制提示条，彻底消除 CO5300 细黑线
    constexpr int16_t W = 392;
    constexpr int16_t H = 44;
    PsramCanvas hint(W, H, 44, 424);
    if (!hint.begin()) return;
    hint.fillScreen(rgb565(16, 62, 82));
    hint.fillRoundRect(0, 0, W, H, 22, bg);
    hint.drawRoundRect(0, 0, W, H, 22, border);
    const char* msg = "轻点屏幕 点「▶ 开始」听鸟叫";
    const int tw = uiTextWidth(msg, 2);
    const int tx = (tw > 0 && tw < W) ? (W - tw) / 2 : 16;
    chineseTextDrawBuffer(hint.getFramebuffer(), W, H, tx, 8, 2, RGB565_WHITE, bg, msg);
    constexpr int16_t STRIP_H = 16;
    for (int16_t sy = 0; sy < H; sy += STRIP_H) {
        const int16_t sh = (sy + STRIP_H <= H) ? STRIP_H : (H - sy);
        displayGfx().draw16bitRGBBitmap(44, 424 + sy, hint.getFramebuffer() + (size_t)sy * W, W, sh);
    }
}

void drawOvlButtonFrame(PsramCanvas& cv, int16_t x, int16_t y, int16_t w, int16_t h,
                        uint16_t fill, uint16_t border) {
    cv.fillRoundRect(x, y, w, h, 16, fill);
    cv.drawRoundRect(x, y, w, h, 16, border);
    cv.drawRoundRect(x + 1, y + 1, w - 2, h - 2, 15, border);
}

void drawOvlButton(PsramCanvas& cv, int16_t x, int16_t y, int16_t w, int16_t h,
                   uint16_t fill, uint16_t border, const char* label) {
    drawOvlButtonFrame(cv, x, y, w, h, fill, border);
    uint8_t sz = 2;
    int tw = uiTextWidth(label, 2);
    if (tw > 0 && tw + 12 <= w) {
        int tw3 = uiTextWidth(label, 3);
        if (tw3 > 0 && tw3 + 12 <= w && h >= 76) {
            sz = 3;
            tw = tw3;
        }
    }
    const int16_t tx = (tw > 0 && tw < w) ? (int16_t)(x + (w - tw) / 2) : (int16_t)(x + 8);
    const int16_t ty = (sz >= 3) ? (int16_t)(y + (h - 46) / 2) : (int16_t)(y + (h - 30) / 2);
    chineseTextDrawBuffer(cv.getFramebuffer(), 480, 480 - GAL_OVL_Y, tx, ty, sz, RGB565_WHITE, fill, label);
}

// 矢量几何图标绘制（不依赖字体字形，在 2.16" AMOLED 上锐利无锯齿）
// 空心爱心 = 外层白色实心爱心 − 内层按钮底色实心爱心镂空，与实心爱心轮廓 100% 一致！
void drawIconHeart(PsramCanvas& cv, int16_t cx, int16_t cy, uint16_t col, uint16_t bg, bool filled) {
    cv.fillCircle(cx - 9, cy - 5, 10, col);
    cv.fillCircle(cx + 9, cy - 5, 10, col);
    cv.fillTriangle(cx - 19, cy - 2, cx + 19, cy - 2, cx, cy + 17, col);
    if (!filled) {
        cv.fillCircle(cx - 8, cy - 4, 7, bg);
        cv.fillCircle(cx + 8, cy - 4, 7, bg);
        cv.fillTriangle(cx - 15, cy - 2, cx + 15, cy - 2, cx, cy + 13, bg);
    }
}

void drawIconPlayPause(PsramCanvas& cv, int16_t cx, int16_t cy, uint16_t col, bool playing) {
    if (playing) {
        cv.fillRoundRect(cx - 13, cy - 16, 9, 32, 3, col);
        cv.fillRoundRect(cx + 4, cy - 16, 9, 32, 3, col);
    } else {
        cv.fillTriangle(cx - 11, cy - 17, cx - 11, cy + 17, cx + 16, cy, col);
    }
}

void drawIconPrevNext(PsramCanvas& cv, int16_t cx, int16_t cy, uint16_t col, bool isNext) {
    if (isNext) {
        cv.fillTriangle(cx - 13, cy - 15, cx - 13, cy + 15, cx + 8, cy, col);
        cv.fillRoundRect(cx + 9, cy - 15, 5, 30, 2, col);
    } else {
        cv.fillRoundRect(cx - 14, cy - 15, 5, 30, 2, col);
        cv.fillTriangle(cx + 13, cy - 15, cx + 13, cy + 15, cx - 8, cy, col);
    }
}

void drawIconPlusMinus(PsramCanvas& cv, int16_t cx, int16_t cy, uint16_t col, bool isPlus) {
    cv.fillRoundRect(cx - 14, cy - 3, 28, 6, 3, col);
    if (isPlus) {
        cv.fillRoundRect(cx - 3, cy - 14, 6, 28, 3, col);
    }
}

const char* playModeIconLabel(GalleryPlayMode mode) {
    switch (mode) {
        case PLAY_1_SONG: return "1x";
        case PLAY_2_SONGS: return "2x";
        case PLAY_3_SONGS: return "3x";
        case PLAY_CONTINUOUS: return "∞";
        default: return "3x";
    }
}

void flushOverlayCanvas() {
    constexpr int16_t H = 480 - GAL_OVL_Y;
    constexpr int16_t STRIP_H = 32;
    uint16_t* fb = s_ovlCanvas.getFramebuffer();
    if (!fb) return;
    for (int16_t sy = 0; sy < H; sy += STRIP_H) {
        const int16_t sh = (sy + STRIP_H <= H) ? STRIP_H : (H - sy);
        displayGfx().draw16bitRGBBitmap(0, GAL_OVL_Y + sy, fb + (size_t)sy * 480, 480, sh);
    }
}

// 童趣明亮糖果胶囊操作栏（离屏 PSRAM 合成 + 16 行偶对齐刷屏，彻底消除按钮上下黑色细线！）
// 上排 4 彩色大胶囊：猜鸟 | 合唱 | ♥收藏/♥已藏 | ▶开始/⏸暂停
// 下排 4 直观大按钮：◀ | 音- | 音+ | ▶
// 2 行极简图标抽屉（除「猜鸟」「合唱」外全图标化，离屏 PSRAM 合成零细线！）
// 顶部 6px：暖阳音量进度条
// 上排（4 格 112x86）：[ 猜鸟 ] | [ 合唱 ] | [ ♥ 图标 ] | [ ▶ / ⏸ 图标 ]
// 下排（5 格 88x100）：[ ⏮ ] | [ − ] | [ 3x / ∞ ] | [ + ] | [ ⏭ ]
void drawGalleryOverlay() {
    if (!s_ovlCanvas.begin()) return;
    const uint16_t cBg = rgb565(18, 56, 82);
    const uint16_t cQuiz = rgb565(236, 126, 36);
    const uint16_t cForest = rgb565(34, 158, 108);
    const bool isFav = galleryIsFavorite(s_galleryIdx);
    const uint16_t cFav = isFav ? rgb565(216, 62, 114) : rgb565(82, 74, 118);
    const uint16_t cPlay = s_playing ? rgb565(26, 146, 178) : rgb565(42, 178, 96);
    const uint16_t cNav = rgb565(34, 108, 152);
    const uint16_t cMode = rgb565(28, 128, 148);
    const uint16_t cBorder = rgb565(180, 236, 248);

    s_ovlCanvas.fillScreen(cBg);

    // 顶部 6px 音量条 + 居中电池电量状态行（平时纯净隐藏，呼出抽屉清晰可见！）
    const float ratio = audioGetVolume() / USER_MAX_VOLUME;
    const int fill = (int)((ratio > 1.0f ? 1.0f : ratio) * 480.0f + 0.5f);
    s_ovlCanvas.fillRect(0, 0, fill, GAL_VOL_H, rgb565(255, 196, 54));
    if (fill < 480) s_ovlCanvas.fillRect(fill, 0, 480 - fill, GAL_VOL_H, rgb565(22, 64, 92));
    drawBatteryBadgeToCanvas(s_ovlCanvas, 480 - GAL_OVL_Y, 240, 10, cBg);

    const int16_t topY = GAL_TOP_ROW_Y - GAL_OVL_Y;
    const int16_t botY = GAL_BAR_Y - GAL_OVL_Y;

    chineseTextSetWeight(600);
    // 上排 4 格：猜鸟 | 合唱 | ♥ | ▶/⏸
    drawOvlButton(s_ovlCanvas, 6, topY, 112, GAL_TOP_ROW_H, cQuiz, cBorder, "猜鸟");
    drawOvlButton(s_ovlCanvas, 124, topY, 112, GAL_TOP_ROW_H, cForest, cBorder, "合唱");

    drawOvlButtonFrame(s_ovlCanvas, 242, topY, 112, GAL_TOP_ROW_H, cFav, cBorder);
    drawIconHeart(s_ovlCanvas, 242 + 56, topY + GAL_TOP_ROW_H / 2, RGB565_WHITE, cFav, isFav);

    drawOvlButtonFrame(s_ovlCanvas, 360, topY, 112, GAL_TOP_ROW_H, cPlay, cBorder);
    drawIconPlayPause(s_ovlCanvas, 360 + 56, topY + GAL_TOP_ROW_H / 2, RGB565_WHITE, s_playing);

    // 下排 5 格（每格 88x100，间距 6px）：⏮ | − | 1x/2x/3x/∞ | + | ⏭
    const int16_t bx[5] = {8, 102, 196, 290, 384};
    constexpr int16_t bw = 88;
    const int16_t cy = botY + GAL_BAR_H / 2;

    drawOvlButtonFrame(s_ovlCanvas, bx[0], botY, bw, GAL_BAR_H, cNav, cBorder);
    drawIconPrevNext(s_ovlCanvas, bx[0] + bw / 2, cy, RGB565_WHITE, false);

    drawOvlButtonFrame(s_ovlCanvas, bx[1], botY, bw, GAL_BAR_H, cNav, cBorder);
    drawIconPlusMinus(s_ovlCanvas, bx[1] + bw / 2, cy, RGB565_WHITE, false);

    drawOvlButton(s_ovlCanvas, bx[2], botY, bw, GAL_BAR_H, cMode, cBorder, playModeIconLabel(s_playMode));

    drawOvlButtonFrame(s_ovlCanvas, bx[3], botY, bw, GAL_BAR_H, cNav, cBorder);
    drawIconPlusMinus(s_ovlCanvas, bx[3] + bw / 2, cy, RGB565_WHITE, true);

    drawOvlButtonFrame(s_ovlCanvas, bx[4], botY, bw, GAL_BAR_H, cNav, cBorder);
    drawIconPrevNext(s_ovlCanvas, bx[4] + bw / 2, cy, RGB565_WHITE, true);

    chineseTextSetWeight(400);
    flushOverlayCanvas();
}

// 通用离屏画布电池徽章绘制（电池图标 + 充电闪电 + 百分比）
void drawBatteryBadgeToCanvas(PsramCanvas& cv, int16_t canvasH, int16_t centerX, int16_t y, uint16_t bg) {
    const int pct = boardPowerBatteryPercent();
    if (pct < 0) return;
    const bool chg = boardPowerIsCharging();
    uint16_t* fb = cv.getFramebuffer();
    if (!fb) return;

    const uint16_t cFrame = rgb565(220, 245, 255);
    uint16_t cFill = rgb565(78, 232, 132);
    if (chg) cFill = rgb565(96, 238, 160);
    else if (pct <= 20) cFill = rgb565(255, 86, 86);
    else if (pct <= 35) cFill = rgb565(255, 206, 64);

    char txt[16];
    snprintf(txt, sizeof(txt), "%d%%", pct);
    const int tw = uiTextWidth(txt, 1);
    const int16_t txtW = (tw > 0) ? (int16_t)tw : 28;
    const int16_t boltW = chg ? 11 : 0;
    const int16_t totalW = (int16_t)(boltW + 29 + 6 + txtW);
    int16_t curX = (int16_t)(centerX - totalW / 2);
    const int16_t batY = (int16_t)(y + 3);

    if (chg) {
        const uint16_t cBolt = rgb565(255, 232, 84);
        cv.fillTriangle(curX + 4, batY, curX, batY + 7, curX + 4, batY + 7, cBolt);
        cv.fillTriangle(curX + 3, batY + 6, curX + 7, batY + 6, curX + 3, batY + 13, cBolt);
        curX += boltW;
    }

    cv.drawRoundRect(curX, batY, 26, 13, 3, cFrame);
    cv.fillRect(curX + 26, batY + 4, 3, 5, cFrame);
    const int fillW = (pct * 22 + 50) / 100;
    if (fillW > 0) {
        cv.fillRoundRect(curX + 2, batY + 2, fillW, 9, 1, cFill);
    }

    chineseTextDrawBuffer(fb, 480, canvasH, (int16_t)(curX + 35), y, 1, cFrame, bg, txt);
}

bool shouldShowBatteryAlert() {
    const int pct = boardPowerBatteryPercent();
    if (pct < 0) return false;
    return boardPowerIsCharging() || pct <= 20;
}

void drawGalleryHeaderToCanvas(const CacheEntry& entry, int index) {
    const uint16_t cTop = rgb565(24, 114, 144);
    s_screenCanvas.fillRect(0, 0, 480, GAL_TITLE_H, cTop);

    // 第一行：居中大字鸟名+拼音；第二行：仅居中星星（画面 100% 对称纯净）
    chineseTextSetWeight(600);
    drawTitleToScreenCanvas(entry.zh, 240, 392, 4, cTop);
    const uint8_t rarity = galleryRarity(index);
    const bool isFav = galleryIsFavorite(index);
    char sub[48];
    if (s_favOnly) {
        snprintf(sub, sizeof(sub), "♥收藏夹(%d) %s", galleryFavoriteCount(), rarityStarsText(rarity));
    } else if (isFav) {
        snprintf(sub, sizeof(sub), "♥ %s", rarityStarsText(rarity));
    } else {
        snprintf(sub, sizeof(sub), "%s", rarityStarsText(rarity));
    }
    drawCenteredTextToScreen(60, 1, rgb565(255, 228, 96), cTop, sub);
    chineseTextSetWeight(400);
}

void drawGalleryScreen(const CacheEntry& entry, int index, int total) {
    if (!s_screenCanvas.begin()) return;
    const uint16_t cStage = rgb565(16, 62, 82);   // 与花叔贴纸底色无缝融合
    s_screenCanvas.fillScreen(cStage);

    // 图鉴页顶部鸟名+拼音+星级始终常驻显示（仅森林晨鸣页 4 秒后自动隐藏顶部文字进入全屏）
    drawGalleryHeaderToCanvas(entry, index);

    if (entry.hasSticker) {
        const uint16_t* sticker = galleryGetStickerFast(index);
        if (sticker) {
            blitScaledStickerToScreen(sticker, GAL_STICKER_X, GAL_STICKER_Y, GAL_STICKER_SIZE, cStage);
        }
    }
    // 方案 3：平时极简隐藏；仅在充电中或低电量(<=20%)时，在底部正中自动提醒
    if (shouldShowBatteryAlert()) {
        drawBatteryBadgeToCanvas(s_screenCanvas, 480, 240, 452, cStage);
    }
    s_galleryCanvasValid = true;

    if (s_overlayVisible) {
        flushScreenStrips(0, GAL_OVL_Y);
        drawGalleryOverlay();
    } else {
        flushScreenStrips(0, 480);
        if (s_hintUntil && millis() < s_hintUntil) {
            drawFirstBootGestureHint();
        }
    }
    drawOnlineBadgeIfConnected();
}

// ---- 杭州专属 510 种鸟「猜猜我是谁」听声猜鸟小游戏 ----

void drawQuizScreen() {
    if (!s_screenCanvas.begin()) return;
    s_galleryCanvasValid = false;
    if (!s_quizRevealed) {
        // 听声猜鸟态：全屏离屏渲染，支持点顶栏一键切换「杭州全库 ↔ ♥我的收藏」！
        const uint16_t cSky = rgb565(20, 96, 134);
        const uint16_t cTop = s_quizFavOnly ? rgb565(186, 52, 98) : rgb565(16, 76, 110);
        const uint16_t cOrange = rgb565(242, 138, 42);
        const uint16_t cRing = rgb565(255, 232, 110);
        const uint16_t cCard = rgb565(34, 158, 108);
        const uint16_t cBorder = rgb565(200, 248, 230);

        s_screenCanvas.fillScreen(cSky);
        s_screenCanvas.fillRect(0, 0, 480, 74, cTop);

        chineseTextSetWeight(600);
        char topLine[56];
        if (s_quizFavOnly) {
            snprintf(topLine, sizeof(topLine), "♥收藏猜鸟(%d) · 已猜%d只",
                     galleryFavoriteCount(), s_quizSolvedCount);
        } else {
            snprintf(topLine, sizeof(topLine), "杭州猜鸟 · 已猜%d只", s_quizSolvedCount);
        }
        drawCenteredTextToScreen(12, 2, RGB565_WHITE, cTop, topLine);
        drawCenteredTextToScreen(48, 1, cRing, cTop,
                                 s_quizFavOnly ? "点顶栏切回杭州全库" : "点顶栏切 ♥ 只猜收藏");
        if (shouldShowBatteryAlert()) {
            drawBatteryBadgeToCanvas(s_screenCanvas, 480, 240, 456, cSky);
        }

        // 中央饱满平滑橙色问号圆牌（点此可重听 3 遍鸟叫）
        s_screenCanvas.fillCircle(240, 188, 82, cRing);
        s_screenCanvas.fillCircle(240, 188, 76, cOrange);
        drawCenteredTextToScreen(150, 5, RGB565_WHITE, cOrange, "?");

        // 圆牌下方居中星星线索
        const uint8_t rarity = galleryRarity(s_quizIdx);
        drawCenteredTextToScreen(284, 2, cRing, cSky, rarityStarsText(rarity));

        // 清晰居中提示语
        drawCenteredTextToScreen(324, 2, RGB565_WHITE, cSky, "点问号重听，猜猜是谁？");

        // 底部平滑居中揭晓按钮
        s_screenCanvas.fillRoundRect(76, 384, 328, 64, 32, cCard);
        s_screenCanvas.drawRoundRect(76, 384, 328, 64, 32, cBorder);
        s_screenCanvas.drawRoundRect(77, 385, 326, 62, 31, cBorder);
        drawCenteredTextToScreen(400, 2, RGB565_WHITE, cCard, "轻点这里  揭晓答案");
        chineseTextSetWeight(400);

        flushScreenStrips(0, 480);
    } else {
        // 揭晓答案态：全屏离屏合成 388x388 贴纸 + 居中鸟名拼音 + 底部双按钮（零竖纹、零横纹！）
        const uint16_t cStage = rgb565(16, 62, 82);
        const uint16_t cTop = rgb565(34, 158, 108);  // 揭晓庆祝薄荷绿顶栏
        s_screenCanvas.fillScreen(cStage);
        s_screenCanvas.fillRect(0, 0, 480, GAL_TITLE_H, cTop);

        chineseTextSetWeight(600);
        drawTitleToScreenCanvas(s_quizEntry.zh, 240, 392, 4, cTop);
        drawCenteredTextToScreen(60, 1, rgb565(255, 232, 110), cTop, rarityStarsText(galleryRarity(s_quizIdx)));
        chineseTextSetWeight(400);

        if (s_quizEntry.hasSticker) {
            const uint16_t* sticker = galleryGetStickerFast(s_quizIdx);
            if (sticker) {
                blitScaledStickerToScreen(sticker, GAL_STICKER_X, GAL_STICKER_Y, GAL_STICKER_SIZE, cStage);
            }
        }

        // 底部两个超大平滑糖果按钮：左 回图鉴 | 右 下一只 →
        const uint16_t cBack = rgb565(34, 108, 152);
        const uint16_t cNext = rgb565(236, 126, 36);
        const uint16_t cBorder = rgb565(210, 244, 252);
        s_screenCanvas.fillRoundRect(16, 384, 214, 80, 18, cBack);
        s_screenCanvas.drawRoundRect(16, 384, 214, 80, 18, cBorder);
        s_screenCanvas.drawRoundRect(17, 385, 212, 78, 17, cBorder);

        s_screenCanvas.fillRoundRect(250, 384, 214, 80, 18, cNext);
        s_screenCanvas.drawRoundRect(250, 384, 214, 80, 18, cBorder);
        s_screenCanvas.drawRoundRect(251, 385, 212, 78, 17, cBorder);

        chineseTextSetWeight(600);
        const int w1 = uiTextWidth("回图鉴", 3);
        chineseTextDrawBuffer(s_screenCanvas.getFramebuffer(), 480, 480,
                              16 + (214 - (w1 > 0 ? w1 : 96)) / 2, 402, 3, RGB565_WHITE, cBack, "回图鉴");
        const int w2 = uiTextWidth("下一只", 3);
        chineseTextDrawBuffer(s_screenCanvas.getFramebuffer(), 480, 480,
                              250 + (214 - (w2 > 0 ? w2 : 96)) / 2, 402, 3, RGB565_WHITE, cNext, "下一只");
        chineseTextSetWeight(400);

        flushScreenStrips(0, 480);
    }
}

void startNextHangzhouQuiz() {
    if (s_quizFavOnly && galleryFavoriteCount() <= 0) {
        s_quizFavOnly = false;
    }
    const int nextIdx = s_quizFavOnly
                            ? galleryRandomFavoriteIndex(s_quizIdx)
                            : galleryRandomHangzhouIndex(s_quizIdx);
    if (nextIdx < 0 || !galleryFastLoad(nextIdx, s_quizEntry)) {
        showToast("未找到可用题库");
        return;
    }
    s_screen = SCREEN_QUIZ;
    s_quizIdx = nextIdx;
    s_quizRevealed = false;
    s_overlayVisible = false;
    s_volToastUntil = 0;

    // 先立刻启动音频并触发 chorusTick()，保证问号界面刚出现就开始唱歌，让用户先听声再猜！
    if (s_quizEntry.speciesIndex >= 0 && s_quizEntry.speciesIndex < SPECIES_COUNT) {
        audioRestorePlayback();
        audioSetRunning(true);
        chorusSetSlot(s_quizEntry.speciesIndex + 1);
        chorusSetMode(MODE_SOLO);
        chorusSetEnabled(true);
        chorusTick();
    }

    drawQuizScreen();
}

// ---- 全屏沉浸「森林晨鸣 / 群鸟合唱」 ----

void drawForestHeader() {
    displayGfx().fillRect(0, 0, 480, GAL_TITLE_H, RGB565_BLACK);
    chineseTextSetWeight(600);
    resultUiText(14, 22, 136, 36, chorusDensityLabel(), 3, 2, RGB565_YELLOW, RGB565_BLACK);
    const char* title = s_forestFavOnly ? "♥收藏合唱" : "森林晨鸣";
    const uint16_t cAccent = s_forestFavOnly ? rgb565(255, 118, 168) : 0xFD20;
    int titleW = 0;
    uint8_t titleSize = 4;
    for (int sz = 5; sz >= 3; sz--) {
        const int w = uiTextWidth(title, (uint8_t)sz);
        if (w > 0 && w <= 310 && sz * 14 <= 68) {
            titleSize = (uint8_t)sz;
            titleW = w;
            break;
        }
    }
    if (titleW > 0) {
        const int16_t tx = (int16_t)(468 - titleW);
        const int16_t ty = (int16_t)((GAL_TITLE_H - titleSize * 14) / 2);
        uiDrawText(tx, ty > 4 ? ty : 4, titleSize, cAccent, RGB565_BLACK, title);
    } else {
        resultUiText(156, 12, 312, 52, title, 4, 2, cAccent, RGB565_BLACK);
    }
    chineseTextSetWeight(400);
    drawOnlineBadgeIfConnected();
}

void drawForestOverlay() {
    if (!s_ovlCanvas.begin()) return;
    const uint16_t cBg = rgb565(14, 22, 30);
    const uint16_t cBtnBg = rgb565(28, 42, 56);
    const uint16_t cPillBg = rgb565(34, 128, 92);
    const uint16_t cFavBg = s_forestFavOnly ? rgb565(216, 62, 114) : rgb565(82, 74, 118);
    const uint16_t cPlayBg = chorusEnabled() ? rgb565(26, 146, 178) : rgb565(42, 178, 96);
    const uint16_t cRule = rgb565(255, 200, 72);

    s_ovlCanvas.fillScreen(cBg);
    const float ratio = audioGetVolume() / USER_MAX_VOLUME;
    const int fill = (int)((ratio > 1.0f ? 1.0f : ratio) * 480.0f + 0.5f);
    s_ovlCanvas.fillRect(0, 0, fill, GAL_VOL_H, rgb565(255, 196, 54));
    if (fill < 480) s_ovlCanvas.fillRect(fill, 0, 480 - fill, GAL_VOL_H, rgb565(22, 64, 92));
    drawBatteryBadgeToCanvas(s_ovlCanvas, 480 - GAL_OVL_Y, 240, 10, cBg);

    const int16_t topY = GAL_TOP_ROW_Y - GAL_OVL_Y;
    const int16_t botY = GAL_BAR_Y - GAL_OVL_Y;

    chineseTextSetWeight(600);
    char denLabel[40];
    snprintf(denLabel, sizeof(denLabel), "氛围:%s", chorusDensityLabel());
    drawOvlButton(s_ovlCanvas, 8, topY, 224, GAL_TOP_ROW_H, cPillBg, cRule, denLabel);

    drawOvlButtonFrame(s_ovlCanvas, 240, topY, 112, GAL_TOP_ROW_H, cBtnBg, cRule);
    drawIconPlusMinus(s_ovlCanvas, 240 + 56, topY + GAL_TOP_ROW_H / 2, RGB565_WHITE, false);

    drawOvlButtonFrame(s_ovlCanvas, 360, topY, 112, GAL_TOP_ROW_H, cBtnBg, cRule);
    drawIconPlusMinus(s_ovlCanvas, 360 + 56, topY + GAL_TOP_ROW_H / 2, RGB565_WHITE, true);

    // 下排 4 格（112x100）：[ ♥收藏团/随机林 ] | [ 换一批 ] | [ 图鉴 ] | [ ▶ / ⏸ ]
    drawOvlButtonFrame(s_ovlCanvas, 6, botY, 112, GAL_BAR_H, cFavBg, cRule);
    drawIconHeart(s_ovlCanvas, 6 + 56, botY + GAL_BAR_H / 2, RGB565_WHITE, cFavBg, s_forestFavOnly);

    drawOvlButton(s_ovlCanvas, 124, botY, 112, GAL_BAR_H, cBtnBg, cRule, "换一批");
    drawOvlButton(s_ovlCanvas, 242, botY, 112, GAL_BAR_H, cBtnBg, cRule, "图鉴");

    drawOvlButtonFrame(s_ovlCanvas, 360, botY, 112, GAL_BAR_H, cPlayBg, cRule);
    drawIconPlayPause(s_ovlCanvas, 360 + 56, botY + GAL_BAR_H / 2, RGB565_WHITE, chorusEnabled());

    chineseTextSetWeight(400);
    flushOverlayCanvas();
}

bool applyForestFavoriteRoster() {
    int spList[12];
    const int n = galleryCollectFavoriteSpecies(spList, 12);
    if (n <= 0) return false;
    return chorusSetCustomRoster(spList, n);
}

void drawForestScreen() {
    displayGfx().fillScreen(RGB565_BLACK);
    const bool showHeader = s_headerVisible || s_overlayVisible;
    if (showHeader) {
        drawForestHeader();
        galaxyInit(0, GAL_TITLE_H, 480, 480 - GAL_TITLE_H);
    } else {
        // 顶部文字消失后，整个 480x480 满屏纯黑星空全屏播放！
        galaxyInit(0, 0, 480, 480);
    }
    galaxyReset();
    if (s_overlayVisible) {
        drawForestOverlay();
    }
}

void enterSynth() {
    s_screen = SCREEN_SYNTH;
    s_toastUntil = 0;
    s_overlayVisible = false;
    s_headerVisible = true;
    s_headerUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
    s_volToastUntil = 0;
    galaxySetSpecies(-1);
    audioRestorePlayback();
    audioSetRunning(true);
    if (s_forestFavOnly && !applyForestFavoriteRoster()) {
        s_forestFavOnly = false;
        chorusReshuffle();
    } else if (!s_forestFavOnly) {
        chorusReshuffle();
    }
    chorusSetEnabled(true);
    drawForestScreen();
    Serial.println("dual: entered FULLSCREEN FOREST CHORUS mode");
}

void drawGalleryCurrent() {
    const int total = galleryCount();
    if (total <= 0) {
        enterSynth();
        showToast("TF 卡暂无贴纸，已进入森林晨鸣");
        return;
    }
    if (s_galleryIdx < 0) s_galleryIdx = total - 1;
    if (s_galleryIdx >= total) s_galleryIdx = 0;

    CacheEntry entry;
    if (!galleryFastLoad(s_galleryIdx, entry)) {
        enterSynth();
        showToast("贴纸读取失败");
        return;
    }
    s_curGalleryEntry = entry;

    s_galleryHasSynth = (entry.speciesIndex >= 0 && entry.speciesIndex < SPECIES_COUNT);
    s_songDoneWaiting = false;
    s_songDoneAtMs = 0;
    s_headerVisible = true;
    s_headerUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
    drawGalleryScreen(entry, s_galleryIdx, total);

    if (s_playing && s_galleryHasSynth && s_playMode != PLAY_OFF) {
        audioRestorePlayback();
        audioSetRunning(true);
        chorusSetSlot(entry.speciesIndex + 1);
        chorusSetMode(MODE_SOLO);
        chorusSetEnabled(true);
        chorusTick();
    } else {
        chorusSetEnabled(false);
    }
}

void enterGallery(int preferredSpeciesIndex = -1) {
    if (galleryCount() <= 0) {
        galleryRefresh();
    }
    if (galleryCount() <= 0) {
        enterSynth();
        showToast("TF 卡未找到 /birds 贴纸");
        return;
    }
    if (preferredSpeciesIndex >= 0) {
        const int found = galleryFindBySpeciesIndex(preferredSpeciesIndex);
        if (found >= 0) s_galleryIdx = found;
    }
    s_screen = SCREEN_GALLERY;
    s_toastUntil = 0;
    drawGalleryCurrent();
}

void serviceRadarDuringIo() {
    if (millis() - s_lastFrameMs < 100) return;
    s_lastFrameMs = millis();
    s_radarFrame++;
    RadarState st;
    st.phase = RadarPhase::REC;
    st.window = 1;
    st.maxWindows = 1;
    st.frame = s_radarFrame;
    st.detail = "正在聆听鸟叫...";
    st.detailColor = rgb565(255, 224, 64);
    radarUiDraw(st);
}

void runOnlineRadarIdentify() {
    if (!httpBirdnetWifiConnected()) {
        showToast("离线模式（连 iPhone 热点可识鸟）");
        return;
    }

    s_screen = SCREEN_RADAR;
    s_toastUntil = 0;
    s_radarFrame = 0;
    s_overlayVisible = false;

    chorusSetEnabled(false);
    audioSetRunning(false);
    audioEnterSafeSilence();

    radarUiReset();
    {
        RadarState st;
        st.phase = RadarPhase::REC;
        st.window = 1;
        st.maxWindows = 1;
        st.frame = 0;
        st.detail = "正在录音 (3秒)...";
        st.detailColor = rgb565(255, 224, 64);
        radarUiDraw(st);
    }

    uint8_t* pcm = micWindowBuffer();
    if (!pcm) {
        audioRestorePlayback();
        enterGallery();
        showToast("PSRAM 录音缓冲不足");
        return;
    }
    const size_t captured = micRecordWindow(MIC_SAMPLE_RATE, USER_RECORD_MS,
                                            pcm, MIC_WINDOW_BYTES, serviceRadarDuringIo);
    if (captured == 0) {
        audioRestorePlayback();
        enterGallery();
        showToast("板载麦克风录音失败");
        return;
    }

    {
        RadarState st;
        st.phase = RadarPhase::AI;
        st.window = 1;
        st.maxWindows = 1;
        st.frame = ++s_radarFrame;
        st.detail = "BirdNET 识别中...";
        st.detailColor = rgb565(64, 224, 255);
        radarUiDraw(st);
    }

    HttpIdentifyResult res;
    const bool ok = httpBirdnetIdentify(pcm, captured, res);
    if (!ok) {
        audioRestorePlayback();
        enterGallery();
        showToast(res.error[0] ? res.error : "连接 BirdNET 后端失败", 2500);
        return;
    }

    if (!res.found) {
        audioRestorePlayback();
        enterGallery();
        showToast("未听清鸟叫，再试一次", 2200);
        return;
    }

    CacheEntry entry;
    httpBirdnetEnsureStickerCached(res, entry);

    s_screen = SCREEN_RESULT;
    resultUiDraw(entry, res.confidence, "点屏重测 / 按键回图鉴");
    drawOnlineBadgeIfConnected();

    s_resultHasSynth = (entry.speciesIndex >= 0 && entry.speciesIndex < SPECIES_COUNT);
    audioRestorePlayback();
    if (s_resultHasSynth) {
        audioSetRunning(true);
        audioSetVolume(USER_DEFAULT_VOLUME);
        chorusSetSlot(entry.speciesIndex + 1);
        chorusSetMode(MODE_SOLO);
        chorusSetEnabled(true);
    } else {
        chorusSetEnabled(false);
    }
}

void handleGalleryTouch() {
    if (httpBirdnetWifiConnected() && buttonsTakeTap(376, 0, 480, 64)) {
        runOnlineRadarIdentify();
        return;
    }

    // 1. 沉浸态：左右滑切鸟、上下滑调音量（不呼出面板）；轻点才呼出糖果操作栏
    if (!s_overlayVisible) {
        for (uint8_t i = 0; i < 3; i++) btnWasReleased(i);
        const SwipeDir sw = buttonsTakeSwipe();
        if (sw == SWIPE_LEFT) {
            wakeAndTouchActivity();
            s_hintUntil = 0;
            s_galleryIdx = galleryStepIndex(s_galleryIdx, 1, s_favOnly);
            drawGalleryCurrent();
            return;
        }
        if (sw == SWIPE_RIGHT) {
            wakeAndTouchActivity();
            s_hintUntil = 0;
            s_galleryIdx = galleryStepIndex(s_galleryIdx, -1, s_favOnly);
            drawGalleryCurrent();
            return;
        }
        if (sw == SWIPE_UP) {
            wakeAndTouchActivity();
            s_hintUntil = 0;
            adjustKidSafeVolume(0.10f);
            drawMiniVolumeBar();
            return;
        }
        if (sw == SWIPE_DOWN) {
            wakeAndTouchActivity();
            s_hintUntil = 0;
            adjustKidSafeVolume(-0.10f);
            drawMiniVolumeBar();
            return;
        }
        if (buttonsTakeTap(0, 0, 480, 480)) {
            wakeAndTouchActivity();
            s_hintUntil = 0;
            s_volToastUntil = 0;
            s_overlayVisible = true;
            s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
            drawGalleryOverlay();
        }
        return;
    }

    buttonsTakeSwipe();
    for (uint8_t i = 0; i < 3; i++) btnWasReleased(i);

    // 2. 操作栏已呼出：
    // 点顶部标题栏（y=0..88）一键切换「全部浙江鸟 / ♥收藏夹」筛选
    if (buttonsTakeTap(0, 0, 480, GAL_TITLE_H)) {
        wakeAndTouchActivity();
        if (!s_favOnly) {
            if (galleryFavoriteCount() > 0) {
                s_favOnly = true;
                if (!galleryIsFavorite(s_galleryIdx)) {
                    s_galleryIdx = galleryStepIndex(s_galleryIdx, 1, true);
                }
                s_overlayVisible = false;
                drawGalleryCurrent();
                char msg[48];
                snprintf(msg, sizeof(msg), "♥ 已切换到收藏夹 (%d只)", galleryFavoriteCount());
                showToast(msg, 1600);
            } else {
                s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
                showToast("还没有收藏哦，点「♥收藏」添加", 1800);
            }
        } else {
            s_favOnly = false;
            s_overlayVisible = false;
            drawGalleryCurrent();
            showToast("已切回全部 666 种浙江鸟", 1500);
        }
        return;
    }

    // 上排 4 格（y=GAL_OVL_Y..GAL_BAR_Y）：猜鸟 | 合唱 | ♥ | ▶/⏸
    if (buttonsTakeTap(0, GAL_OVL_Y, 120, GAL_BAR_Y)) {
        wakeAndTouchActivity();
        startNextHangzhouQuiz();
        return;
    }
    if (buttonsTakeTap(120, GAL_OVL_Y, 240, GAL_BAR_Y)) {
        wakeAndTouchActivity();
        s_overlayVisible = false;
        enterSynth();
        return;
    }
    if (buttonsTakeTap(240, GAL_OVL_Y, 360, GAL_BAR_Y)) {
        wakeAndTouchActivity();
        const bool nowFav = galleryToggleFavorite(s_galleryIdx);
        if (!nowFav && s_favOnly && galleryFavoriteCount() == 0) {
            s_favOnly = false;
        }
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        if (s_galleryCanvasValid) {
            drawGalleryHeaderToCanvas(s_curGalleryEntry, s_galleryIdx);
            flushScreenStrips(0, GAL_TITLE_H);
            drawGalleryOverlay();
        } else {
            drawGalleryCurrent();
        }
        return;
    }
    if (buttonsTakeTap(360, GAL_OVL_Y, 480, GAL_BAR_Y)) {
        wakeAndTouchActivity();
        s_playing = !s_playing;
        s_songDoneWaiting = false;
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        if (s_playing && s_galleryHasSynth) {
            audioRestorePlayback();
            audioSetRunning(true);
            chorusSetSlot(s_curGalleryEntry.speciesIndex + 1);
            chorusSetMode(MODE_SOLO);
            chorusSetEnabled(true);
            chorusTick();
        } else {
            chorusSetEnabled(false);
        }
        drawGalleryOverlay();
        return;
    }

    // 下排 5 格（y=GAL_BAR_Y..480）：⏮ | − | 1x/2x/3x/∞ | + | ⏭
    if (buttonsTakeTap(0, GAL_BAR_Y, 98, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        s_galleryIdx = galleryStepIndex(s_galleryIdx, -1, s_favOnly);
        drawGalleryCurrent();
        return;
    }
    if (buttonsTakeTap(98, GAL_BAR_Y, 192, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        adjustKidSafeVolume(-0.10f);
        drawGalleryOverlay();
        return;
    }
    if (buttonsTakeTap(192, GAL_BAR_Y, 286, 480)) {
        wakeAndTouchActivity();
        s_playMode = (GalleryPlayMode)(((int)s_playMode + 1) % 4);
        s_songDoneWaiting = false;
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        drawGalleryOverlay();
        return;
    }
    if (buttonsTakeTap(286, GAL_BAR_Y, 380, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        adjustKidSafeVolume(0.10f);
        drawGalleryOverlay();
        return;
    }
    if (buttonsTakeTap(380, GAL_BAR_Y, 480, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        s_galleryIdx = galleryStepIndex(s_galleryIdx, 1, s_favOnly);
        drawGalleryCurrent();
        return;
    }

    // 点击上方鸟图区域：零读卡秒收起抽屉，保留顶部鸟名与星级
    if (buttonsTakeTap(0, 0, 480, GAL_OVL_Y)) {
        wakeAndTouchActivity();
        s_overlayVisible = false;
        if (s_galleryCanvasValid) flushScreenStrips(GAL_OVL_Y, 480);
        else drawGalleryCurrent();
        return;
    }
}

void handleQuizTouch() {
    for (uint8_t i = 0; i < 3; i++) btnWasReleased(i);
    const SwipeDir sw = buttonsTakeSwipe();
    if (sw == SWIPE_UP) {
        adjustKidSafeVolume(0.10f);
        drawMiniVolumeBar();
        return;
    }
    if (sw == SWIPE_DOWN) {
        adjustKidSafeVolume(-0.10f);
        drawMiniVolumeBar();
        return;
    }
    if (sw == SWIPE_LEFT) {
        startNextHangzhouQuiz();
        return;
    }
    if (sw == SWIPE_RIGHT) {
        enterGallery();
        return;
    }

    if (!s_quizRevealed) {
        // 点顶栏（y=0..74）：一键切换「杭州全库 ↔ ♥ 只猜我的收藏」
        if (buttonsTakeTap(0, 0, 480, 74)) {
            wakeAndTouchActivity();
            if (!s_quizFavOnly) {
                if (galleryFavoriteCount() <= 0) {
                    showToast("请先在图鉴点 ♥ 收藏小鸟", 1800);
                    return;
                }
                s_quizFavOnly = true;
            } else {
                s_quizFavOnly = false;
            }
            startNextHangzhouQuiz();
            return;
        }
        // 点底部「揭晓答案」按钮揭晓；点上方问号区域则立刻重听 3 遍鸟叫！
        if (buttonsTakeTap(40, 364, 440, 476)) {
            wakeAndTouchActivity();
            s_quizRevealed = true;
            s_quizSolvedCount++;
            drawQuizScreen();
            return;
        }
        if (buttonsTakeTap(0, 74, 480, 364)) {
            wakeAndTouchActivity();
            if (s_quizEntry.speciesIndex >= 0 && s_quizEntry.speciesIndex < SPECIES_COUNT) {
                audioRestorePlayback();
                audioSetRunning(true);
                chorusSetSlot(s_quizEntry.speciesIndex + 1);
                chorusSetMode(MODE_SOLO);
                chorusSetEnabled(true);
                chorusTick();
            }
            return;
        }
    } else {
        if (buttonsTakeTap(0, 380, 240, 480)) {
            enterGallery();
            return;
        }
        if (buttonsTakeTap(240, 380, 480, 480) || buttonsTakeTap(0, 0, 480, 380)) {
            startNextHangzhouQuiz();
            return;
        }
    }
}

void handleSynthTouch() {
    if (httpBirdnetWifiConnected() && buttonsTakeTap(376, 0, 480, 64)) {
        runOnlineRadarIdentify();
        return;
    }

    if (!s_overlayVisible) {
        for (uint8_t i = 0; i < 3; i++) btnWasReleased(i);
        const SwipeDir sw = buttonsTakeSwipe();
        if (sw == SWIPE_LEFT || sw == SWIPE_RIGHT) {
            wakeAndTouchActivity();
            if (s_forestFavOnly) {
                if (!applyForestFavoriteRoster()) {
                    s_forestFavOnly = false;
                    chorusReshuffle();
                }
            } else {
                chorusReshuffle();
            }
            drawForestScreen();
            return;
        }
        if (sw == SWIPE_UP) {
            adjustKidSafeVolume(0.10f);
            drawMiniVolumeBar();
            return;
        }
        if (sw == SWIPE_DOWN) {
            adjustKidSafeVolume(-0.10f);
            drawMiniVolumeBar();
            return;
        }
        if (buttonsTakeTap(0, 0, 480, 480)) {
            wakeAndTouchActivity();
            s_volToastUntil = 0;
            s_headerVisible = true;
            s_headerUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
            s_overlayVisible = true;
            s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
            drawForestHeader();
            drawForestOverlay();
        }
        return;
    }

    buttonsTakeSwipe();
    for (uint8_t i = 0; i < 3; i++) btnWasReleased(i);

    if (buttonsTakeTap(0, GAL_OVL_Y, 236, GAL_BAR_Y)) {
        chorusSetDensity((chorusDensity() + 1) % 3);
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        drawForestHeader();
        drawForestOverlay();
        return;
    }
    if (buttonsTakeTap(236, GAL_OVL_Y, 356, GAL_BAR_Y)) {
        adjustKidSafeVolume(-0.10f);
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        drawGalleryVolumeBar();
        return;
    }
    if (buttonsTakeTap(356, GAL_OVL_Y, 480, GAL_BAR_Y)) {
        adjustKidSafeVolume(0.10f);
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        drawGalleryVolumeBar();
        return;
    }
    if (buttonsTakeTap(0, GAL_BAR_Y, 120, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        if (!s_forestFavOnly) {
            if (!applyForestFavoriteRoster()) {
                showToast("请先在图鉴点 ♥ 收藏小鸟", 1800);
                return;
            }
            s_forestFavOnly = true;
        } else {
            s_forestFavOnly = false;
            chorusReshuffle();
        }
        s_headerVisible = true;
        s_headerUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        drawForestScreen();
        return;
    }
    if (buttonsTakeTap(120, GAL_BAR_Y, 240, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        if (s_forestFavOnly) {
            if (!applyForestFavoriteRoster()) {
                s_forestFavOnly = false;
                chorusReshuffle();
            }
        } else {
            chorusReshuffle();
        }
        drawForestScreen();
        return;
    }
    if (buttonsTakeTap(240, GAL_BAR_Y, 360, 480)) {
        wakeAndTouchActivity();
        s_overlayVisible = false;
        enterGallery();
        return;
    }
    if (buttonsTakeTap(360, GAL_BAR_Y, 480, 480)) {
        wakeAndTouchActivity();
        s_overlayUntil = millis() + GAL_OVERLAY_TIMEOUT_MS;
        chorusSetEnabled(!chorusEnabled());
        drawForestOverlay();
        return;
    }
    if (buttonsTakeTap(0, 0, 480, GAL_OVL_Y)) {
        wakeAndTouchActivity();
        s_overlayVisible = false;
        s_headerVisible = false;
        s_headerUntil = 0;
        drawForestScreen();
        return;
    }
}

void handleResultTouch() {
    if (buttonsTakeTap(376, 0, 480, 64) || buttonsTakeTap(0, 184, 480, 400)) {
        runOnlineRadarIdentify();
        return;
    }
    if (buttonsTakeTap(0, 400, 480, 480)) {
        enterGallery(chorusSpecies());
        return;
    }
}

// A/B 双系统切换：长按实体键 GPIO18 约 1.5 秒，一键切到另一槽位（如赛博鱼缸）并重启
void switchToOtherSystem() {
    const esp_partition_t* running = esp_ota_get_running_partition();
    const esp_partition_t* other = esp_ota_get_next_update_partition(NULL);
    if (!other && running && running->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1) {
        other = esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_0, NULL);
    }
    esp_app_desc_t desc;
    if (!other || esp_ota_get_partition_description(other, &desc) != ESP_OK) {
        showToast("未检测到另一系统（当前为单系统）", 2200);
        return;
    }
    chorusSetEnabled(false);
    audioSetRunning(false);
    showToast("正在切换到另一系统...", 3000);
    esp_err_t err = esp_ota_set_boot_partition(other);
    if (err != ESP_OK && other->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0) {
        // Arduino-ESP32 (IDF 5.5) 的 esp_image_verify 可能对 IDF 5.4.1 鱼缸镜像报 0x1503；
        // 既然已验证 ota_0 存在有效鱼缸固件，直接擦空 otadata（与 ota_data_initial.bin 等价），
        // Bootloader 重启后 100% 引导回 ota_0（赛博鱼缸）！
        const esp_partition_t* otadata = esp_partition_find_first(
            ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_OTA, NULL);
        if (otadata) {
            err = esp_partition_erase_range(otadata, 0, otadata->size);
        }
    }
    if (err == ESP_OK) {
        delay(250);
        esp_restart();
    } else {
        char buf[48];
        snprintf(buf, sizeof(buf), "切换系统失败 (0x%X)", (unsigned)err);
        showToast(buf, 2500);
    }
}

void handlePhysicalButton() {
    const bool down = (digitalRead(PIN_BTN) == LOW);
    const uint32_t now = millis();
    if (down) {
        s_hwUpSinceMs = 0;
        if (!s_hwDown) {
            s_hwDown = true;
            s_hwLongHandled = false;
            s_hwDownMs = now;
        } else if (!s_hwLongHandled && (now - s_hwDownMs >= 1500)) {
            // 长按 GPIO18 满 1.5 秒立刻触发双系统切换（带防抖与防连发锁）
            s_hwLongHandled = true;
            wakeAndTouchActivity();
            switchToOtherSystem();
        }
    } else if (s_hwDown) {
        // 60ms 释放防抖：避免外壳按键长按期间瞬间抖动被误判为松手短按
        if (s_hwUpSinceMs == 0) {
            s_hwUpSinceMs = now;
            return;
        }
        if (now - s_hwUpSinceMs < 60) return;
        const uint32_t held = s_hwUpSinceMs - s_hwDownMs;
        const bool wasLong = s_hwLongHandled;
        s_hwDown = false;
        s_hwLongHandled = false;
        s_hwUpSinceMs = 0;
        if (wasLong || held < 40) return;
        if (s_screenAsleep || s_screenDimmed) {
            wakeAndTouchActivity();
            return;
        }
        wakeAndTouchActivity();
        if (s_screen == SCREEN_GALLERY) {
            // 短按 KEY (GPIO18)：单手盲操一键开始 / 暂停鸟叫（零读卡瞬时切换！）
            s_playing = !s_playing;
            s_songDoneWaiting = false;
            if (s_playing && s_galleryHasSynth) {
                audioRestorePlayback();
                audioSetRunning(true);
                chorusSetSlot(s_curGalleryEntry.speciesIndex + 1);
                chorusSetMode(MODE_SOLO);
                chorusSetEnabled(true);
                chorusTick();
            } else {
                chorusSetEnabled(false);
            }
            if (s_overlayVisible) drawGalleryOverlay();
        } else if (s_screen == SCREEN_SYNTH) {
            chorusSetEnabled(!chorusEnabled());
            if (s_overlayVisible) drawForestOverlay();
        } else if (s_screen == SCREEN_RESULT) {
            if (held >= 700) enterSynth();
            else enterGallery(chorusSpecies());
        } else if (s_screen == SCREEN_QUIZ) {
            if (!s_quizRevealed) {
                s_quizRevealed = true;
                s_quizSolvedCount++;
                drawQuizScreen();
            } else {
                startNextHangzhouQuiz();
            }
        }
    }
}
}  // namespace

void appDualModeSetup() {
    // 若作为双系统从 ota_1 启动，立刻向 bootloader 确认当前固件有效，防止回滚
    esp_ota_mark_app_valid_cancel_rollback();

    pinMode(PIN_BTN, INPUT_PULLUP);
    s_hwDown = (digitalRead(PIN_BTN) == LOW);
    s_lastActivityMs = millis();

    buttonsBegin();
    cacheInit();
    galleryInit();
    httpBirdnetInit();

    audioSetVolume(USER_DEFAULT_VOLUME);
    s_hintUntil = millis() + 2600;  // 首次开机 2.6 秒手势轻引导

    if (galleryCount() > 0) {
        enterGallery();
    } else {
        enterSynth();
    }
}

void enterScreenSleepNow() {
    s_playing = false;
    chorusSetEnabled(false);
    audioSetRunning(false);
    s_overlayVisible = false;
    s_screenAsleep = true;
    s_screenDimmed = false;
    displaySetSleep(true);
}

void appDualModeLoop() {
    static bool s_prevWifi = false;
    httpBirdnetTick();
    buttonsUpdate();
    handlePhysicalButton();

    // 短按 PWR 电源键：立刻静音息屏 / 再按瞬间唤醒！
    if (boardPowerTakeShortPress()) {
        if (s_screenAsleep) {
            wakeAndTouchActivity();
        } else {
            enterScreenSleepNow();
        }
        buttonsClearTap();
        delay(20);
        return;
    }

    // 息屏省电态：任意轻点、滑动或短按 PWR/KEY 立即唤醒屏幕（消费唤醒触摸，不误触按钮）
    if (s_screenAsleep) {
        if (buttonsTakeSwipe() != SWIPE_NONE || buttonsTakeTap(0, 0, 480, 480)) {
            wakeAndTouchActivity();
        }
        buttonsClearTap();
        delay(20);
        return;
    }

    // 静音无操作自动调暗（2 分钟）/ 自动息屏（3 分钟）省电
    const bool audioActive = (s_screen == SCREEN_GALLERY && s_playing && chorusEnabled()) ||
                             (s_screen == SCREEN_SYNTH && chorusEnabled()) ||
                             (s_screen == SCREEN_QUIZ && chorusEnabled());
    if (audioActive) {
        s_lastActivityMs = millis();
    } else {
        const uint32_t idle = millis() - s_lastActivityMs;
        if (!s_screenAsleep && idle >= IDLE_SLEEP_MS) {
            s_screenAsleep = true;
            s_overlayVisible = false;
            displaySetSleep(true);
            buttonsClearTap();
            delay(20);
            return;
        } else if (!s_screenDimmed && idle >= IDLE_DIM_MS) {
            s_screenDimmed = true;
            displaySetBrightness(40);
        }
    }

    const bool wifiNow = httpBirdnetWifiConnected();
    if (wifiNow != s_prevWifi) {
        s_prevWifi = wifiNow;
        if (s_screen == SCREEN_GALLERY) drawGalleryCurrent();
        else if (s_screen == SCREEN_SYNTH) drawForestScreen();
    }

    if (s_toastUntil && millis() >= s_toastUntil) {
        s_toastUntil = 0;
        if (s_screen == SCREEN_SYNTH) drawForestScreen();
        else if (s_screen == SCREEN_QUIZ) drawQuizScreen();
        else if (s_screen == SCREEN_GALLERY) drawGalleryCurrent();
    }

    if (s_screen == SCREEN_GALLERY) {
        if (s_playing && s_galleryHasSynth && s_playMode != PLAY_OFF) chorusTick();
        handleGalleryTouch();
        if (s_hintUntil && millis() >= s_hintUntil) {
            s_hintUntil = 0;
            if (!s_overlayVisible && s_galleryCanvasValid) flushScreenStrips(420, 480);
            else if (!s_overlayVisible) drawGalleryCurrent();
        }
        if (!s_overlayVisible && s_volToastUntil && millis() >= s_volToastUntil) {
            clearMiniVolumeBar(rgb565(16, 62, 82));
        }
        if (s_overlayVisible && millis() >= s_overlayUntil) {
            s_overlayVisible = false;
            // 零读卡秒关抽屉，保留顶部鸟名与星级
            if (s_galleryCanvasValid) flushScreenStrips(GAL_OVL_Y, 480);
            else drawGalleryCurrent();
        }
        // 每 30 秒静默检查充电/低电量提醒状态变化（零读卡、零闪烁）
        static uint32_t s_lastBatCheckMs = 0;
        static int s_lastAlertPct = -2;
        static bool s_lastAlertChg = false;
        if (s_galleryCanvasValid && !s_overlayVisible && millis() - s_lastBatCheckMs >= 30000) {
            s_lastBatCheckMs = millis();
            const bool alertNow = shouldShowBatteryAlert();
            const int pctNow = alertNow ? boardPowerBatteryPercent() : -1;
            const bool chgNow = alertNow ? boardPowerIsCharging() : false;
            if (pctNow != s_lastAlertPct || chgNow != s_lastAlertChg) {
                s_lastAlertPct = pctNow;
                s_lastAlertChg = chgNow;
                drawGalleryScreen(s_curGalleryEntry, s_galleryIdx, galleryCount());
            }
        }
        const int total = galleryCount();
        // 空闲静默预加载：悄悄把「下一只 / 上一只」贴纸提前读入 16 槽 PSRAM 缓存，实现手指左右滑动 0ms 瞬切！
        if (!s_overlayVisible && !s_toastUntil && total > 1 &&
            millis() - s_lastActivityMs >= 120) {
            const int nextPre = galleryStepIndex(s_galleryIdx, 1, s_favOnly);
            if (!galleryPrefetchSticker(nextPre)) {
                const int prevPre = galleryStepIndex(s_galleryIdx, -1, s_favOnly);
                galleryPrefetchSticker(prevPre);
            }
        }
        const uint32_t targetSongs = playModeTargetSongs(s_playMode);
        if (targetSongs > 0 && total > 1 && !s_toastUntil && s_galleryHasSynth && chorusEnabled()) {
            if (!s_songDoneWaiting && chorusSoloCompletedSongs() >= targetSongs) {
                s_songDoneWaiting = true;
                s_songDoneAtMs = millis();
            } else if (s_songDoneWaiting && millis() - s_songDoneAtMs >= 650) {
                if (s_favOnly && galleryFavoriteCount() > 0) {
                    s_galleryIdx = galleryStepIndex(s_galleryIdx, 1, true);
                } else {
                    int nextIdx = (int)(esp_random() % (uint32_t)total);
                    if (nextIdx == s_galleryIdx) nextIdx = (s_galleryIdx + 1) % total;
                    s_galleryIdx = nextIdx;
                }
                drawGalleryCurrent();
            }
        }
    } else if (s_screen == SCREEN_QUIZ) {
        chorusTick();
        // 猜鸟模式：自动播放 3 声后停止，手动点击问号可再播放 3 声！
        if (chorusEnabled() && chorusSoloCompletedSongs() >= 3) {
            chorusSetEnabled(false);
        }
        handleQuizTouch();
        if (s_volToastUntil && millis() >= s_volToastUntil) {
            clearMiniVolumeBar(s_quizRevealed ? rgb565(16, 62, 82) : rgb565(22, 108, 146));
        }
    } else if (s_screen == SCREEN_SYNTH) {
        chorusTick();
        handleSynthTouch();
        if (!s_overlayVisible && s_volToastUntil && millis() >= s_volToastUntil) {
            clearMiniVolumeBar(RGB565_BLACK);
        }
        if (s_overlayVisible && millis() >= s_overlayUntil) {
            s_overlayVisible = false;
            s_headerVisible = false;
            s_headerUntil = 0;
            drawForestScreen();
        } else if (!s_overlayVisible && s_headerVisible && s_headerUntil && millis() >= s_headerUntil) {
            s_headerVisible = false;
            s_headerUntil = 0;
            drawForestScreen();
        }
        if (!s_toastUntil && !s_overlayVisible && millis() - s_lastFrameMs >= FRAME_INTERVAL_MS) {
            s_lastFrameMs = millis();
            galaxyFrame();
            if (s_volToastUntil) drawMiniVolumeBar();
        }
    } else if (s_screen == SCREEN_RESULT) {
        if (s_resultHasSynth) chorusTick();
        handleResultTouch();
        if (s_resultHasSynth && millis() - s_lastFrameMs >= FRAME_INTERVAL_MS) {
            s_lastFrameMs = millis();
            galaxyFrame();
        }
    }

    buttonsClearTap();
    delay(1);
}
