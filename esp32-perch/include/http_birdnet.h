#pragma once

#include <stddef.h>
#include <stdint.h>

#include "bird_cache.h"

struct HttpIdentifyResult {
    bool ok = false;
    bool found = false;
    float confidence = 0.0f;
    int32_t speciesIndex = -1;
    bool hasSticker = false;
    char safeName[48] = {0};
    char scientific[48] = {0};
    char zh[64] = {0};
    char en[64] = {0};
    char authority[64] = {0};
    char authorityYear[8] = {0};
    char error[64] = {0};
};

// 启动后台非阻塞 Wi-Fi 连接（自动重连 iPhone 个人热点）
void httpBirdnetInit();

// 周期性维护 Wi-Fi 状态（非阻塞，不影响音频合成）
void httpBirdnetTick();

// 当前是否已连上 iPhone 热点 / Wi-Fi
bool httpBirdnetWifiConnected();

// 上传 48kHz 16-bit 单声道 PCM 音频到 BirdNET HTTP 后端识别
bool httpBirdnetIdentify(const uint8_t* pcmData, size_t pcmBytes, HttpIdentifyResult& out);

// 若 TF 卡本地未缓存该鸟种贴纸，自动从后端拉取 meta.txt + sticker.rgb565 并写入 TF 卡
bool httpBirdnetEnsureStickerCached(const HttpIdentifyResult& res, CacheEntry& entryOut);
