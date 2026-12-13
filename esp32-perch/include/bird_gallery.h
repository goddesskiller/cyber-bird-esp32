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
int galleryStepIndex(int currentIndex, int delta, bool favoritesOnly);
bool galleryLoadEntry(int index, CacheEntry& out);
int galleryFindByScientific(const char* scientificName);
int galleryFindBySpeciesIndex(int32_t speciesIndex);

// 将在线识别下载的 meta.txt 和 sticker.rgb565 写入 TF 卡 /birds/<safeName>/
bool gallerySaveBird(const char* safeName,
                     const uint8_t* metaData, size_t metaLen,
                     const uint8_t* stickerData, size_t stickerLen);
