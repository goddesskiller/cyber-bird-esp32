#include "chinese_text.h"

#include <Arduino.h>
#include <esp_heap_caps.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include FT_MULTIPLE_MASTERS_H
#include <freetype/ftsynth.h>
#include <SdFat.h>
#include <SPI.h>

#include "bird_cache.h"
#include "board_config.h"
#include "display.h"

extern SdFs s_sdfat;

namespace {
FT_Library s_library = nullptr;
FT_Face s_face = nullptr;
FT_StreamRec s_stream = {};
bool s_ready = false;
uint32_t s_fontWeight = 400;
uint16_t* s_pixels = nullptr;

const char* const FONT_PATHS[] = {
    "/NotoSansSC.ttf",
    "/NotoSansSC[wght].ttf",
    "/NotoSansCJKsc-Regular.ttf",
    "/font.ttf",
};

unsigned long fontStreamRead(FT_Stream stream, unsigned long offset,
                             unsigned char* buffer, unsigned long count) {
    FsFile* file = static_cast<FsFile*>(stream->descriptor.pointer);
    if (!file) return count == 0 ? 1UL : 0UL;
    sdLock();
    if (!file->seek(offset)) {
        sdUnlock();
        return count == 0 ? 1UL : 0UL;
    }
    const unsigned long result = count == 0 ? 0UL : file->read(buffer, count);
    sdUnlock();
    return result;
}

void fontStreamClose(FT_Stream stream) {
    FsFile* file = static_cast<FsFile*>(stream->descriptor.pointer);
    if (file) {
        file->close();
        delete file;
        stream->descriptor.pointer = nullptr;
    }
}

FT_Error openFont(const char* path) {
    sdLock();
    FsFile* file = new FsFile(s_sdfat.open(path, O_READ));
    sdUnlock();
    if (!file || !*file) {
        delete file;
        return FT_Err_Cannot_Open_Resource;
    }
    memset(&s_stream, 0, sizeof(s_stream));
    s_stream.size = file->fileSize();
    s_stream.descriptor.pointer = file;
    s_stream.read = fontStreamRead;
    s_stream.close = fontStreamClose;
    FT_Open_Args args = {};
    args.flags = FT_OPEN_STREAM;
    args.stream = &s_stream;
    FT_Error error = FT_Open_Face(s_library, &args, 0, &s_face);
    if (error == FT_Err_Ok) s_fontWeight = 400;
    return error;
}

uint32_t nextCodepoint(const char*& text) {
    const uint8_t* bytes = reinterpret_cast<const uint8_t*>(text);
    const uint8_t first = *bytes++;
    if (first < 0x80) {
        text = reinterpret_cast<const char*>(bytes);
        return first;
    }
    uint32_t codepoint;
    int continuation;
    if ((first & 0xE0) == 0xC0) {
        codepoint = first & 0x1F;
        continuation = 1;
    } else if ((first & 0xF0) == 0xE0) {
        codepoint = first & 0x0F;
        continuation = 2;
    } else if ((first & 0xF8) == 0xF0) {
        codepoint = first & 0x07;
        continuation = 3;
    } else {
        text = reinterpret_cast<const char*>(bytes);
        return 0xFFFD;
    }
    for (int i = 0; i < continuation; i++) {
        if ((*bytes & 0xC0) != 0x80) {
            text = reinterpret_cast<const char*>(bytes);
            return 0xFFFD;
        }
        codepoint = (codepoint << 6) | (*bytes++ & 0x3F);
    }
    text = reinterpret_cast<const char*>(bytes);
    return codepoint;
}

unsigned int fontPixels(uint8_t size) { return 12U * size; }

uint16_t blendColor(uint16_t fg, uint16_t bg, uint8_t alpha) {
    if (alpha == 0xFF) return fg;
    const uint16_t a = alpha + 1;
    const uint16_t inv = 256 - a;
    const uint8_t r = ((fg >> 11) * a + (bg >> 11) * inv) >> 8;
    const uint8_t g = (((fg >> 5) & 0x3F) * a + ((bg >> 5) & 0x3F) * inv) >> 8;
    const uint8_t b = ((fg & 0x1F) * a + (bg & 0x1F) * inv) >> 8;
    return (r << 11) | (g << 5) | b;
}

struct CachedGlyph {
    uint32_t codepoint = 0;
    int16_t left = 0;
    int16_t top = 0;
    int16_t advance = 0;
    uint16_t width = 0;
    uint16_t rows = 0;
    uint8_t* pixels = nullptr;
};

CachedGlyph s_glyphCache[128];
CachedGlyph s_boldGlyphCache[96];
uint16_t s_glyphCacheCount = 0;
uint16_t s_boldGlyphCacheCount = 0;
int s_cacheHeight = 0;
int s_cacheBaseline = 0;
bool s_cacheBuilt = false;
bool s_cacheWarming = false;
uint16_t s_cachePreviousWeight = 400;
const char* s_warmupText = nullptr;
const char CACHE_CHARACTERS[] =
    "群鸟合唱音量声上一只模式下长按减暂停恢复增已正在关机独标题"
    "0123456789/%DSPv .<>-"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    ".,'()&";
char s_widthCacheText[192] = {0};
uint8_t s_widthCacheSize = 0;
uint16_t s_widthCacheWeight = 0;
int s_widthCacheWidth = 0;

CachedGlyph* findCachedGlyph(uint32_t codepoint) {
    for (uint16_t i = 0; i < s_glyphCacheCount; i++) {
        if (s_glyphCache[i].codepoint == codepoint) return &s_glyphCache[i];
    }
    return nullptr;
}

CachedGlyph* cachedGlyph(uint32_t codepoint, uint8_t size) {
    return size == 2 && s_cacheBuilt && s_fontWeight == 400 ? findCachedGlyph(codepoint) : nullptr;
}

CachedGlyph* loadBoldGlyph(uint32_t codepoint) {
    for (uint16_t index = 0; index < s_boldGlyphCacheCount; index++) {
        if (s_boldGlyphCache[index].codepoint == codepoint) return &s_boldGlyphCache[index];
    }
    if (s_boldGlyphCacheCount >= 96 ||
        FT_Load_Char(s_face, codepoint, FT_LOAD_RENDER) != FT_Err_Ok) return nullptr;
    FT_GlyphSlot_Embolden(s_face->glyph);
    const FT_GlyphSlot glyph = s_face->glyph;
    const size_t bytes = (size_t)glyph->bitmap.width * glyph->bitmap.rows;
    uint8_t* pixels = nullptr;
    if (bytes) {
        pixels = (uint8_t*)heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!pixels) return nullptr;
        for (unsigned int row = 0; row < glyph->bitmap.rows; row++) {
            memcpy(pixels + row * glyph->bitmap.width,
                   glyph->bitmap.buffer + row * glyph->bitmap.pitch,
                   glyph->bitmap.width);
        }
    }
    CachedGlyph& entry = s_boldGlyphCache[s_boldGlyphCacheCount++];
    entry.codepoint = codepoint;
    entry.left = glyph->bitmap_left;
    entry.top = glyph->bitmap_top;
    entry.advance = glyph->advance.x >> 6;
    entry.width = glyph->bitmap.width;
    entry.rows = glyph->bitmap.rows;
    entry.pixels = pixels;
    return &entry;
}

bool setFontWeight(uint16_t weight) {
    if (!s_face || weight < 100 || weight > 900) return false;
    s_fontWeight = weight;
    return true;
}

void ensureGlyphCache() {
    while (!chineseTextWarmupStep()) {}
}
}

void chineseTextWarmupAbort() {
    if (!s_cacheWarming) return;
    s_cacheWarming = false;
    s_warmupText = nullptr;
    setFontWeight(s_cachePreviousWeight);
}

bool chineseTextWarmupStep() {
    if (s_cacheBuilt || !s_face) return true;
    if (!s_cacheWarming) {
        s_cacheWarming = true;
        s_cachePreviousWeight = s_fontWeight;
        setFontWeight(400);
        FT_Set_Pixel_Sizes(s_face, 0, fontPixels(2));
        s_cacheHeight = s_face->size->metrics.height >> 6;
        s_cacheBaseline = s_face->size->metrics.ascender >> 6;
        s_warmupText = CACHE_CHARACTERS;
    }
    while (*s_warmupText && s_glyphCacheCount < 128) {
        const uint32_t codepoint = nextCodepoint(s_warmupText);
        if (findCachedGlyph(codepoint)) continue;
        if (FT_Load_Char(s_face, codepoint, FT_LOAD_RENDER) == FT_Err_Ok) {
            const FT_GlyphSlot glyph = s_face->glyph;
            const size_t bytes = (size_t)glyph->bitmap.width * glyph->bitmap.rows;
            uint8_t* pixels = nullptr;
            if (bytes) {
                pixels = (uint8_t*)heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
                if (pixels) {
                    for (unsigned int row = 0; row < glyph->bitmap.rows; row++) {
                        memcpy(pixels + row * glyph->bitmap.width,
                               glyph->bitmap.buffer + row * glyph->bitmap.pitch,
                               glyph->bitmap.width);
                    }
                }
            }
            if (!bytes || pixels) {
                CachedGlyph& entry = s_glyphCache[s_glyphCacheCount++];
                entry.codepoint = codepoint;
                entry.left = glyph->bitmap_left;
                entry.top = glyph->bitmap_top;
                entry.advance = glyph->advance.x >> 6;
                entry.width = glyph->bitmap.width;
                entry.rows = glyph->bitmap.rows;
                entry.pixels = pixels;
            }
        }
        break;
    }
    if (*s_warmupText && s_glyphCacheCount < 128) return false;
    s_cacheBuilt = true;
    s_cacheWarming = false;
    Serial.printf("font: cached %u glyphs\n", (unsigned)s_glyphCacheCount);
    setFontWeight(s_cachePreviousWeight);
    return true;
}

bool chineseTextSetWeight(uint16_t weight) {
    return setFontWeight(weight);
}

void chineseTextBegin() {
    if (!s_pixels) {
        s_pixels = (uint16_t*)heap_caps_malloc(480 * 96 * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    if (!s_pixels) {
        Serial.println("font: PSRAM bitmap allocation failed");
        return;
    }
    SPI.begin(board::SD_SCK, board::SD_MISO, board::SD_MOSI, board::SD_CS);
    delay(1000);
    sdLock();
    const bool mounted = s_sdfat.begin(board::SD_CS, SD_SCK_MHZ(40));
    sdUnlock();
    if (!mounted) {
        Serial.printf("font: SdFat mount failed code=%02X data=%02X\n",
                      s_sdfat.card()->errorCode(), s_sdfat.card()->errorData());
        return;
    }
    FT_Error error = FT_Init_FreeType(&s_library);
    if (error != FT_Err_Ok) {
        Serial.printf("font: FreeType init error %d\n", error);
        return;
    }
    for (const char* path : FONT_PATHS) {
        if (!s_sdfat.exists(path)) continue;
        error = openFont(path);
        if (error == FT_Err_Ok) {
            s_ready = true;
            Serial.printf("font: loaded %s\n", path);
            return;
        }
        Serial.printf("font: cannot load %s (error %d)\n", path, error);
    }
    Serial.println("font: no usable Chinese font on SD card");
}

bool chineseTextReady() { return s_ready; }

int chineseTextWidth(const char* text, uint8_t size) {
    if (!s_ready || !text) return 0;
    const bool cacheable = strlen(text) < sizeof(s_widthCacheText);
    if (cacheable && s_widthCacheSize == size && s_widthCacheWeight == s_fontWeight &&
        !strcmp(s_widthCacheText, text)) {
        return s_widthCacheWidth;
    }
    ensureGlyphCache();
    if (FT_Set_Pixel_Sizes(s_face, 0, fontPixels(size)) != FT_Err_Ok) return 0;
    int width = 0;
    while (*text) {
        const uint32_t codepoint = nextCodepoint(text);
        const CachedGlyph* cached = cachedGlyph(codepoint, size);
        if (!cached && size == 2 && s_fontWeight == 700) cached = loadBoldGlyph(codepoint);
        if (cached) {
            width += cached->advance;
            continue;
        }
        const FT_Int32 loadFlags = s_fontWeight > 400 ? FT_LOAD_RENDER : FT_LOAD_DEFAULT;
        if (FT_Load_Char(s_face, codepoint, loadFlags) != FT_Err_Ok) break;
        if (s_fontWeight > 400) FT_GlyphSlot_Embolden(s_face->glyph);
        width += s_face->glyph->advance.x >> 6;
    }
    if (cacheable) {
        snprintf(s_widthCacheText, sizeof(s_widthCacheText), "%s", text);
        s_widthCacheSize = size;
        s_widthCacheWeight = s_fontWeight;
        s_widthCacheWidth = width;
    }
    return width;
}

namespace {
int renderText(uint16_t* pixels, int bufferWidth, int bufferHeight,
               int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
               const char* text, int* outputHeight) {
    if (!s_ready || !pixels) return 0;
    const int width = chineseTextWidth(text, size);
    if (width <= 0 || x < 0 || y < 0 || x + width > bufferWidth) return 0;
    if (FT_Set_Pixel_Sizes(s_face, 0, fontPixels(size)) != FT_Err_Ok) return 0;
    const int height = size == 2 && s_fontWeight == 400
                           ? s_cacheHeight
                           : (s_face->size->metrics.height >> 6);
    if (height <= 0 || y + height > bufferHeight) return 0;
    for (int row = 0; row < height; row++) {
        for (int col = 0; col < width; col++) {
            pixels[(y + row) * bufferWidth + x + col] = bg;
        }
    }

    const int baseline = size == 2 && s_fontWeight == 400
                             ? s_cacheBaseline
                             : (s_face->size->metrics.ascender >> 6);
    int penX = 0;
    uint16_t written = 0;
    FT_Error error = FT_Err_Ok;
    while (*text) {
        const uint32_t codepoint = nextCodepoint(text);
        const CachedGlyph* cached = cachedGlyph(codepoint, size);
        if (!cached && size == 2 && s_fontWeight == 700) cached = loadBoldGlyph(codepoint);
        int bitmapLeft;
        int bitmapTop;
        int advance;
        unsigned int bitmapWidth;
        unsigned int bitmapRows;
        int bitmapPitch;
        const uint8_t* bitmap;
        if (cached) {
            bitmapLeft = cached->left;
            bitmapTop = cached->top;
            advance = cached->advance;
            bitmapWidth = cached->width;
            bitmapRows = cached->rows;
            bitmapPitch = cached->width;
            bitmap = cached->pixels;
        } else {
            error = FT_Load_Char(s_face, codepoint, FT_LOAD_RENDER);
            if (error != FT_Err_Ok) break;
            if (s_fontWeight > 400) FT_GlyphSlot_Embolden(s_face->glyph);
            const FT_GlyphSlot glyph = s_face->glyph;
            bitmapLeft = glyph->bitmap_left;
            bitmapTop = glyph->bitmap_top;
            advance = glyph->advance.x >> 6;
            bitmapWidth = glyph->bitmap.width;
            bitmapRows = glyph->bitmap.rows;
            bitmapPitch = glyph->bitmap.pitch;
            bitmap = glyph->bitmap.buffer;
        }
        for (unsigned int row = 0; row < bitmapRows; row++) {
            const int py = baseline - bitmapTop + row;
            if (py < 0 || py >= height) continue;
            for (unsigned int col = 0; col < bitmapWidth; col++) {
                const uint8_t alpha = bitmap[row * bitmapPitch + col];
                if (alpha == 0) continue;
                const int px = penX + bitmapLeft + col;
                if (px >= 0 && px < width) {
                    pixels[(y + py) * bufferWidth + x + px] = blendColor(fg, bg, alpha);
                }
            }
        }
        penX += advance;
        written++;
    }
    if (error != FT_Err_Ok) {
        Serial.printf("font: glyph render error %d after %u characters\n",
                      error, (unsigned)written);
    }
    if (outputHeight) *outputHeight = height;
    return width;
}
}

void chineseTextDrawBuffer(uint16_t* pixels, int bufferWidth, int bufferHeight,
                           int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
                           const char* text) {
    renderText(pixels, bufferWidth, bufferHeight, x, y, size, fg, bg, text, nullptr);
}

void chineseTextDraw(int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
                     const char* text) {
    int height = 0;
    const int width = renderText(s_pixels, 480, 96, 0, 0, size, fg, bg, text, &height);
#if LYREBIRD_DEBUG_TOUCH
    if (y >= 384) Serial.printf("font direct: x=%d y=%d w=%d h=%d\n", x, y, width, height);
#endif
    if (width <= 0 || height <= 0) return;

    // CO5300 AMOLED requires even x, y, width, height and <= 8192 pixels per QSPI burst.
    const int16_t dstX = x & ~1;
    const int16_t dstY = y & ~1;
    int drawW = (width + 1) & ~1;
    if (dstX + drawW > 480) drawW = (480 - dstX) & ~1;
    int drawH = (height + 1) & ~1;
    if (drawH > 96) drawH = 96;
    if (drawW <= 0 || drawH <= 0) return;

    // Pad extra 1px right/bottom border with bg if width or height was odd.
    if (drawW > width) {
        for (int row = 0; row < height; row++) {
            s_pixels[row * 480 + width] = bg;
        }
    }
    if (drawH > height) {
        for (int col = 0; col < drawW; col++) {
            s_pixels[height * 480 + col] = bg;
        }
    }

    // Compact rows to drawW stride and flush in even 16-row strips (<= 7680 px/burst).
    for (int row = 1; row < drawH; row++) {
        memmove(s_pixels + row * drawW, s_pixels + row * 480,
                (size_t)drawW * sizeof(uint16_t));
    }
    constexpr int STRIP_H = 16;
    for (int sy = 0; sy < drawH; sy += STRIP_H) {
        const int h = (sy + STRIP_H <= drawH) ? STRIP_H : (drawH - sy);
        displayGfx().draw16bitRGBBitmap(dstX, dstY + sy, s_pixels + sy * drawW, drawW, h);
    }
}
