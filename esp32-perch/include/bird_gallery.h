#pragma once

#include <stddef.h>
#include <stdint.h>

#include "bird_cache.h"

// 离线鸟类贴纸图鉴索引（扫描 TF 卡 /birds/<scientific>/ 目录）
void galleryInit();
int galleryRefresh();
int galleryCount();
int galleryHangzhouCount();
uint8_t galleryRarity(int index);
bool galleryIsHangzhou(int index);
int galleryRandomHangzhouIndex(int excludeIndex);
bool galleryIsFavorite(int index);
bool galleryToggleFavorite(int index);
int galleryFavoriteCount();
int galleryRandomFavoriteIndex(int excludeIndex);
int galleryCollectFavoriteSpecies(int* outSpecies, int maxCount);
int galleryStepIndex(int currentIndex, int delta, bool favoritesOnly);
bool galleryLoadEntry(int index, CacheEntry& out);
// 极速 0ms 内存加载（跳过 meta.txt 和 100KB CRC32）+ 16 槽 PSRAM 贴纸缓存与后台预取
bool galleryFastLoad(int index, CacheEntry& out);
const uint16_t* galleryGetStickerFast(int index);
bool galleryPrefetchSticker(int index);
int galleryFindByScientific(const char* scientificName);
int galleryFindBySpeciesIndex(int32_t speciesIndex);

// 将在线识别下载的 meta.txt 和 sticker.rgb565 写入 TF 卡 /birds/<safeName>/
bool gallerySaveBird(const char* safeName,
                     const uint8_t* metaData, size_t metaLen,
                     const uint8_t* stickerData, size_t stickerLen);
