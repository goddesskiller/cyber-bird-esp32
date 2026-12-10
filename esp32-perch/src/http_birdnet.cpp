#include "http_birdnet.h"

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <esp_heap_caps.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bird_gallery.h"
#include "perch_user_config.h"

namespace {
uint32_t s_lastReconnectAttempt = 0;
bool s_wifiConfigured = false;
bool s_wasConnected = false;

void copyField(char* dst, size_t cap, const char* val) {
    if (!dst || cap == 0) return;
    snprintf(dst, cap, "%s", val ? val : "");
}

void parseKeyValueResponse(const String& body, HttpIdentifyResult& out) {
    int start = 0;
    const int len = body.length();
    while (start < len) {
        int end = body.indexOf('\n', start);
        if (end < 0) end = len;
        String line = body.substring(start, end);
        line.trim();
        const int eq = line.indexOf('=');
        if (eq > 0) {
            const String key = line.substring(0, eq);
            const String val = line.substring(eq + 1);
            if (key == "ok") out.ok = (val == "1" || val == "true");
            else if (key == "found") out.found = (val == "1" || val == "true");
            else if (key == "confidence") out.confidence = val.toFloat();
            else if (key == "speciesIndex") out.speciesIndex = (int32_t)val.toInt();
            else if (key == "hasSticker") out.hasSticker = (val == "1" || val == "true");
            else if (key == "safeName") copyField(out.safeName, sizeof(out.safeName), val.c_str());
            else if (key == "scientific") copyField(out.scientific, sizeof(out.scientific), val.c_str());
            else if (key == "zh") copyField(out.zh, sizeof(out.zh), val.c_str());
            else if (key == "en") copyField(out.en, sizeof(out.en), val.c_str());
            else if (key == "authority") copyField(out.authority, sizeof(out.authority), val.c_str());
            else if (key == "authorityYear") copyField(out.authorityYear, sizeof(out.authorityYear), val.c_str());
            else if (key == "error") copyField(out.error, sizeof(out.error), val.c_str());
        }
        start = end + 1;
    }
}

bool downloadToBuffer(const String& url, uint8_t* buffer, size_t maxBytes, size_t& outLen) {
    outLen = 0;
    HTTPClient http;
    http.setTimeout(USER_HTTP_TIMEOUT_MS);
    if (!http.begin(url)) return false;
    const int code = http.GET();
    if (code != 200) {
        Serial.printf("http: GET %s -> %d\n", url.c_str(), code);
        http.end();
        return false;
    }
    const int contentLen = http.getSize();
    if (contentLen > 0 && (size_t)contentLen > maxBytes) {
        http.end();
        return false;
    }
    WiFiClient* stream = http.getStreamPtr();
    const uint32_t deadline = millis() + USER_HTTP_TIMEOUT_MS;
    while (http.connected() && (contentLen < 0 || outLen < (size_t)contentLen)) {
        const size_t avail = stream->available();
        if (avail > 0) {
            size_t toRead = avail;
            if (outLen + toRead > maxBytes) toRead = maxBytes - outLen;
            if (toRead == 0) break;
            const int n = stream->readBytes(buffer + outLen, toRead);
            if (n > 0) outLen += (size_t)n;
        } else {
            if (millis() > deadline) break;
            delay(2);
        }
    }
    http.end();
    return outLen > 0 && (contentLen < 0 || outLen == (size_t)contentLen);
}
}  // namespace

void httpBirdnetInit() {
    const char* ssid = perchWifiSsid();
    const char* pass = perchWifiPassword();
    if (!ssid || !*ssid) {
        Serial.println("http_birdnet: Wi-Fi SSID empty, running offline only");
        return;
    }
    s_wifiConfigured = true;
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.setSleep(false);
    WiFi.begin(ssid, pass);
    s_lastReconnectAttempt = millis();
    Serial.printf("http_birdnet: background Wi-Fi connecting to '%s'\n", ssid);
}

void httpBirdnetTick() {
    if (!s_wifiConfigured) return;
    const bool connected = (WiFi.status() == WL_CONNECTED);
    if (connected != s_wasConnected) {
        s_wasConnected = connected;
        if (connected) {
            Serial.printf("http_birdnet: connected! IP=%s\n", WiFi.localIP().toString().c_str());
        } else {
            Serial.println("http_birdnet: Wi-Fi disconnected (offline mode active)");
        }
    }
    if (!connected && millis() - s_lastReconnectAttempt >= 15000) {
        s_lastReconnectAttempt = millis();
        WiFi.begin(perchWifiSsid(), perchWifiPassword());
    }
}

bool httpBirdnetWifiConnected() {
    return WiFi.status() == WL_CONNECTED;
}

bool httpBirdnetIdentify(const uint8_t* pcmData, size_t pcmBytes, HttpIdentifyResult& out) {
    out = HttpIdentifyResult{};
    if (!httpBirdnetWifiConnected()) {
        copyField(out.error, sizeof(out.error), "未连接 iPhone 热点");
        return false;
    }
    if (!pcmData || pcmBytes == 0) {
        copyField(out.error, sizeof(out.error), "录音数据为空");
        return false;
    }

    String url = String(perchApiUrl()) + "/api/identify?sr=48000&min_conf=" +
                 String(USER_CONFIDENCE_MIN, 2);
    HTTPClient http;
    http.setTimeout(USER_HTTP_TIMEOUT_MS);
    if (!http.begin(url)) {
        copyField(out.error, sizeof(out.error), "后端地址无效");
        return false;
    }
    http.addHeader("Content-Type", "application/octet-stream");
    const int code = http.POST((uint8_t*)pcmData, pcmBytes);
    if (code != 200) {
        snprintf(out.error, sizeof(out.error), "后端错误 HTTP %d", code);
        Serial.printf("http_birdnet: POST %s -> %d\n", url.c_str(), code);
        http.end();
        return false;
    }
    const String body = http.getString();
    http.end();

    parseKeyValueResponse(body, out);
    if (!out.ok && !out.error[0]) {
        copyField(out.error, sizeof(out.error), "响应解析失败");
    }
    Serial.printf("http_birdnet: ok=%d found=%d sci=%s zh=%s conf=%.2f idx=%d\n",
                  (int)out.ok, (int)out.found, out.scientific, out.zh,
                  out.confidence, (int)out.speciesIndex);
    return out.ok;
}

bool httpBirdnetEnsureStickerCached(const HttpIdentifyResult& res, CacheEntry& entryOut) {
    memset(&entryOut, 0, sizeof(entryOut));
    snprintf(entryOut.zh, sizeof(entryOut.zh), "%s", res.zh[0] ? res.zh : res.en);
    snprintf(entryOut.en, sizeof(entryOut.en), "%s", res.en);
    snprintf(entryOut.scientific, sizeof(entryOut.scientific), "%s", res.scientific);
    snprintf(entryOut.matchScientific, sizeof(entryOut.matchScientific), "%s",
             res.safeName[0] ? res.safeName : res.scientific);
    snprintf(entryOut.authority, sizeof(entryOut.authority), "%s",
             res.authority[0] ? res.authority : res.en);
    snprintf(entryOut.authorityYear, sizeof(entryOut.authorityYear), "%s", res.authorityYear);
    entryOut.speciesIndex = res.speciesIndex;
    entryOut.hasSticker = false;

    const char* lookupName = res.safeName[0] ? res.safeName : res.scientific;
    if (cacheLookup(lookupName, PERCH_MAP_VERSION, entryOut) == CACHE_HIT) {
        entryOut.speciesIndex = res.speciesIndex;
        return true;
    }

    if (!res.hasSticker || !res.safeName[0] || !httpBirdnetWifiConnected()) {
        return false;
    }

    uint8_t* metaBuf = (uint8_t*)heap_caps_malloc(CACHE_META_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    uint8_t* stickerBuf = (uint8_t*)heap_caps_malloc(CACHE_STICKER_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!metaBuf || !stickerBuf) {
        free(metaBuf);
        free(stickerBuf);
        return false;
    }

    size_t metaLen = 0;
    size_t stickerLen = 0;
    const String baseUrl = String(perchApiUrl());
    const bool metaOk = downloadToBuffer(baseUrl + "/api/meta/" + res.safeName,
                                         metaBuf, CACHE_META_MAX, metaLen);
    const bool stickerOk = metaOk && downloadToBuffer(baseUrl + "/api/sticker/" + res.safeName,
                                                      stickerBuf, CACHE_STICKER_BYTES, stickerLen);

    bool cached = false;
    if (metaOk && stickerOk && stickerLen == CACHE_STICKER_BYTES) {
        if (gallerySaveBird(res.safeName, metaBuf, metaLen, stickerBuf, stickerLen)) {
            galleryRefresh();
            if (cacheLookup(res.safeName, PERCH_MAP_VERSION, entryOut) == CACHE_HIT) {
                entryOut.speciesIndex = res.speciesIndex;
                cached = true;
            }
        }
    }

    free(metaBuf);
    free(stickerBuf);
    return cached;
}
