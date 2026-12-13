#include "bird_gallery.h"

#include <Arduino.h>
#include <SdFat.h>
#include <ctype.h>
#include <esp_heap_caps.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "perch_user_config.h"

extern SdFs s_sdfat;

namespace {
constexpr int MAX_GALLERY_ITEMS = 1024;
constexpr uint32_t GALLERY_INDEX_MAGIC = 0x47414C32UL;  // "GAL2"
constexpr const char* GALLERY_INDEX_PATH = "/birds/.gallery_index.bin";
constexpr const char* GALLERY_FAV_PATH = "/birds/.favorites.txt";

struct GalleryIndexHeader {
    uint32_t magic;
    uint32_t count;
    uint32_t hangzhouCount;
    uint32_t itemSize;
};

struct GalleryItem {
    char safeName[48];
    int32_t speciesIndex;
    uint8_t rarity;     // 1=稀有, 2=可见, 3=公园常见
    uint8_t hangzhou;   // 1=杭州有观测记录（用于杭州专属猜鸟游戏）
};

GalleryItem* s_items = nullptr;
uint8_t* s_favFlags = nullptr;  // 1 = 已收藏（持久化到 /birds/.favorites.txt）
int s_count = 0;
int s_hangzhouCount = 0;
int s_favCount = 0;

void loadFavoritesLocked() {
    s_favCount = 0;
    if (!s_items || !s_favFlags || s_count <= 0) return;
    memset(s_favFlags, 0, (size_t)MAX_GALLERY_ITEMS);
    if (!s_sdfat.card() || !s_sdfat.exists(GALLERY_FAV_PATH)) return;
    FsFile f = s_sdfat.open(GALLERY_FAV_PATH, O_READ);
    if (!f) return;
    char line[64];
    while (f.available()) {
        int n = f.fgets(line, sizeof(line));
        if (n <= 0) break;
        while (n > 0 && (line[n - 1] == '\r' || line[n - 1] == '\n' || line[n - 1] == ' ')) {
            line[--n] = 0;
        }
        if (n <= 0) continue;
        for (int i = 0; i < s_count; i++) {
            if (!s_favFlags[i] && strcasecmp(s_items[i].safeName, line) == 0) {
                s_favFlags[i] = 1;
                s_favCount++;
                break;
            }
        }
    }
    f.close();
}

void saveFavoritesLocked() {
    if (!s_items || !s_favFlags || !s_sdfat.card()) return;
    FsFile f = s_sdfat.open(GALLERY_FAV_PATH, O_WRONLY | O_CREAT | O_TRUNC);
    if (!f) return;
    for (int i = 0; i < s_count; i++) {
        if (s_favFlags[i]) {
            f.println(s_items[i].safeName);
        }
    }
    f.sync();
    f.close();
}

void sanitizeName(const char* src, char* dst, size_t cap) {
    if (!src || !dst || cap < 2) return;
    size_t len = 0;
    bool sep = false;
    for (const uint8_t* p = (const uint8_t*)src; *p && len + 1 < cap; p++) {
        const uint8_t c = *p;
        if (isalnum(c) || c == '_' || c == '.' || c == '-') {
            dst[len++] = (char)c;
            sep = false;
        } else if (!sep) {
            dst[len++] = '_';
            sep = true;
        }
    }
    dst[len] = 0;
}

bool quickReadMetaSummary(const char* safeName, int32_t& speciesIndexOut,
                          uint8_t& rarityOut, uint8_t& hangzhouOut) {
    speciesIndexOut = -1;
    rarityOut = 2;
    hangzhouOut = 0;
    char stickerPath[112];
    char metaPath[112];
    snprintf(stickerPath, sizeof(stickerPath), "/birds/%s/sticker.rgb565", safeName);
    snprintf(metaPath, sizeof(metaPath), "/birds/%s/meta.txt", safeName);

    FsFile st = s_sdfat.open(stickerPath, O_READ);
    if (!st || st.fileSize() != CACHE_STICKER_BYTES) {
        if (st) st.close();
        return false;
    }
    st.close();

    FsFile meta = s_sdfat.open(metaPath, O_READ);
    if (!meta || meta.fileSize() == 0 || meta.fileSize() > CACHE_META_MAX) {
        if (meta) meta.close();
        return false;
    }

    char line[160];
    while (meta.available()) {
        const int n = meta.fgets(line, sizeof(line));
        if (n <= 0) break;
        if (strncmp(line, "speciesIndex=", 13) == 0) {
            speciesIndexOut = (int32_t)strtol(line + 13, nullptr, 10);
        } else if (strncmp(line, "rarity=", 7) == 0) {
            const int r = (int)strtol(line + 7, nullptr, 10);
            rarityOut = (uint8_t)(r < 1 ? 1 : (r > 3 ? 3 : r));
        } else if (strncmp(line, "hangzhou=", 9) == 0) {
            hangzhouOut = (strtol(line + 9, nullptr, 10) != 0) ? 1 : 0;
        }
    }
    meta.close();
    return true;
}

bool writeFileAtomic(const char* path, const uint8_t* data, size_t len) {
    if (!path || !data || len == 0) return false;
    char tmpPath[144];
    snprintf(tmpPath, sizeof(tmpPath), "%s.part", path);
    s_sdfat.remove(tmpPath);
    FsFile f = s_sdfat.open(tmpPath, O_WRONLY | O_CREAT | O_TRUNC);
    if (!f) return false;
    size_t written = 0;
    while (written < len) {
        size_t chunk = len - written;
        if (chunk > 4096) chunk = 4096;
        const int n = f.write(data + written, chunk);
        if (n <= 0) {
            f.close();
            s_sdfat.remove(tmpPath);
            return false;
        }
        written += (size_t)n;
    }
    f.sync();
    f.close();
    s_sdfat.remove(path);
    return s_sdfat.rename(tmpPath, path);
}
}  // namespace

void galleryInit() {
    if (!s_items) {
        s_items = (GalleryItem*)heap_caps_calloc(
            MAX_GALLERY_ITEMS, sizeof(GalleryItem), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    if (!s_favFlags) {
        s_favFlags = (uint8_t*)heap_caps_calloc(
            MAX_GALLERY_ITEMS, sizeof(uint8_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    galleryRefresh();
}

int galleryRefresh() {
    s_count = 0;
    s_hangzhouCount = 0;
    if (!s_items) return 0;

    // 优先读取二进制索引缓存（~37KB，20ms 内完成 666 种鸟加载，避免每次开机遍历 1332 个文件耗时数秒）
    sdLock();
    if (s_sdfat.card() && s_sdfat.exists(GALLERY_INDEX_PATH)) {
        FsFile idxFile = s_sdfat.open(GALLERY_INDEX_PATH, O_READ);
        if (idxFile) {
            GalleryIndexHeader hdr = {};
            if (idxFile.read(&hdr, sizeof(hdr)) == (int)sizeof(hdr) &&
                hdr.magic == GALLERY_INDEX_MAGIC &&
                hdr.itemSize == sizeof(GalleryItem) &&
                hdr.count > 0 && hdr.count <= MAX_GALLERY_ITEMS) {
                const size_t bodyBytes = (size_t)hdr.count * sizeof(GalleryItem);
                if (idxFile.read(s_items, bodyBytes) == (int)bodyBytes) {
                    s_count = (int)hdr.count;
                    s_hangzhouCount = (int)hdr.hangzhouCount;
                    idxFile.close();
                    loadFavoritesLocked();
                    sdUnlock();
                    Serial.printf("gallery: fast-loaded %d birds (%d Hangzhou, %d fav) from index cache\n",
                                  s_count, s_hangzhouCount, s_favCount);
                    return s_count;
                }
            }
            idxFile.close();
        }
    }

    // 首次开机无缓存时扫描 /birds 目录并自动生成索引缓存文件
    if (s_sdfat.card() && s_sdfat.exists("/birds")) {
        FsFile dir = s_sdfat.open("/birds");
        if (dir && dir.isDirectory()) {
            FsFile child;
            while (s_count < MAX_GALLERY_ITEMS && child.openNext(&dir, O_RDONLY)) {
                if (child.isDirectory()) {
                    char name[48] = {0};
                    if (child.getName(name, sizeof(name)) && name[0] && name[0] != '.') {
                        int32_t spIdx = -1;
                        uint8_t rarity = 2;
                        uint8_t hz = 0;
                        if (quickReadMetaSummary(name, spIdx, rarity, hz)) {
                            snprintf(s_items[s_count].safeName,
                                     sizeof(s_items[s_count].safeName), "%s", name);
                            s_items[s_count].speciesIndex = spIdx;
                            s_items[s_count].rarity = rarity;
                            s_items[s_count].hangzhou = hz;
                            if (hz) s_hangzhouCount++;
                            s_count++;
                        }
                    }
                }
                child.close();
            }
        }
        dir.close();

        if (s_count > 0) {
            FsFile outIdx = s_sdfat.open(GALLERY_INDEX_PATH, O_WRONLY | O_CREAT | O_TRUNC);
            if (outIdx) {
                GalleryIndexHeader hdr = {
                    GALLERY_INDEX_MAGIC,
                    (uint32_t)s_count,
                    (uint32_t)s_hangzhouCount,
                    (uint32_t)sizeof(GalleryItem),
                };
                outIdx.write(&hdr, sizeof(hdr));
                outIdx.write(s_items, (size_t)s_count * sizeof(GalleryItem));
                outIdx.sync();
                outIdx.close();
            }
        }
    }
    loadFavoritesLocked();
    sdUnlock();

    Serial.printf("gallery: indexed %d birds (%d Hangzhou, %d fav) from TF card\n",
                  s_count, s_hangzhouCount, s_favCount);
    return s_count;
}

int galleryCount() {
    return s_count;
}

int galleryHangzhouCount() {
    return s_hangzhouCount;
}

uint8_t galleryRarity(int index) {
    if (!s_items || index < 0 || index >= s_count) return 2;
    return s_items[index].rarity;
}

bool galleryIsHangzhou(int index) {
    if (!s_items || index < 0 || index >= s_count) return false;
    return s_items[index].hangzhou != 0;
}

bool galleryIsFavorite(int index) {
    if (!s_favFlags || index < 0 || index >= s_count) return false;
    return s_favFlags[index] != 0;
}

bool galleryToggleFavorite(int index) {
    if (!s_favFlags || index < 0 || index >= s_count) return false;
    if (s_favFlags[index]) {
        s_favFlags[index] = 0;
        if (s_favCount > 0) s_favCount--;
    } else {
        s_favFlags[index] = 1;
        s_favCount++;
    }
    sdLock();
    saveFavoritesLocked();
    sdUnlock();
    return s_favFlags[index] != 0;
}

int galleryFavoriteCount() {
    return s_favCount;
}

int galleryStepIndex(int currentIndex, int delta, bool favoritesOnly) {
    if (s_count <= 0) return 0;
    if (!favoritesOnly || s_favCount <= 0) {
        int next = (currentIndex + delta) % s_count;
        if (next < 0) next += s_count;
        return next;
    }
    const int step = (delta >= 0) ? 1 : -1;
    int idx = currentIndex;
    for (int tried = 0; tried < s_count; tried++) {
        idx += step;
        if (idx < 0) idx = s_count - 1;
        else if (idx >= s_count) idx = 0;
        if (s_favFlags && s_favFlags[idx]) return idx;
    }
    return currentIndex;
}

int galleryRandomHangzhouIndex(int excludeIndex) {
    if (!s_items || s_count <= 0) return -1;
    if (s_hangzhouCount <= 0) {
        int idx = (int)(esp_random() % (uint32_t)s_count);
        if (idx == excludeIndex && s_count > 1) idx = (idx + 1) % s_count;
        return idx;
    }
    // 尝试随机抽取杭州可见鸟种（避免与上一题重复）
    for (int attempt = 0; attempt < 8; attempt++) {
        int targetRank = (int)(esp_random() % (uint32_t)s_hangzhouCount);
        int seen = 0;
        for (int i = 0; i < s_count; i++) {
            if (s_items[i].hangzhou) {
                if (seen == targetRank) {
                    if (i != excludeIndex || s_hangzhouCount <= 1) return i;
                    break;
                }
                seen++;
            }
        }
    }
    for (int i = 0; i < s_count; i++) {
        if (s_items[i].hangzhou && i != excludeIndex) return i;
    }
    return 0;
}

bool galleryLoadEntry(int index, CacheEntry& out) {
    if (!s_items || index < 0 || index >= s_count) return false;
    return cacheLookup(s_items[index].safeName, PERCH_MAP_VERSION, out) == CACHE_HIT;
}

int galleryFindByScientific(const char* scientificName) {
    if (!s_items || !scientificName || !*scientificName) return -1;
    char safe[48] = {0};
    sanitizeName(scientificName, safe, sizeof(safe));
    for (int i = 0; i < s_count; i++) {
        if (strcasecmp(s_items[i].safeName, safe) == 0) return i;
    }
    return -1;
}

int galleryFindBySpeciesIndex(int32_t speciesIndex) {
    if (!s_items || speciesIndex < 0) return -1;
    for (int i = 0; i < s_count; i++) {
        if (s_items[i].speciesIndex == speciesIndex) return i;
    }
    return -1;
}

bool gallerySaveBird(const char* safeName,
                     const uint8_t* metaData, size_t metaLen,
                     const uint8_t* stickerData, size_t stickerLen) {
    if (!safeName || !*safeName || !metaData || metaLen == 0) return false;
    char clean[48] = {0};
    sanitizeName(safeName, clean, sizeof(clean));
    if (!clean[0]) return false;

    sdLock();
    if (!s_sdfat.card()) {
        sdUnlock();
        return false;
    }
    if (!s_sdfat.exists("/birds")) {
        s_sdfat.mkdir("/birds");
    }
    char dirPath[80];
    snprintf(dirPath, sizeof(dirPath), "/birds/%s", clean);
    if (!s_sdfat.exists(dirPath)) {
        s_sdfat.mkdir(dirPath);
    }

    char metaPath[112];
    char stickerPath[112];
    snprintf(metaPath, sizeof(metaPath), "%s/meta.txt", dirPath);
    snprintf(stickerPath, sizeof(stickerPath), "%s/sticker.rgb565", dirPath);

    bool ok = true;
    if (stickerData && stickerLen == CACHE_STICKER_BYTES) {
        ok = writeFileAtomic(stickerPath, stickerData, stickerLen);
    }
    if (ok) {
        ok = writeFileAtomic(metaPath, metaData, metaLen);
    }
    if (ok) {
        s_sdfat.remove(GALLERY_INDEX_PATH);  // 新鸟入库后重建快速索引
    }
    sdUnlock();
    return ok;
}
