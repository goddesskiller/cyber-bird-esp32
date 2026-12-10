#include "birdnet_link.h"

#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <errno.h>
#include <esp_heap_caps.h>
#include <stdlib.h>
#include <string.h>

#include "bird_cache.h"
#include "crc32.h"
#include "live_audio_buffer.h"
#include "live_session.h"

namespace {
constexpr uint8_t PROTOCOL_VERSION = 1;
constexpr uint8_t REC_START = 1;
constexpr uint8_t REC_DATA = 2;
constexpr uint8_t REC_END = 3;
constexpr uint8_t FILE_BEGIN = 4;
constexpr uint8_t FILE_DATA = 5;
constexpr uint8_t FILE_END = 6;
constexpr uint8_t CACHE_QUERY = 7;
constexpr uint8_t RESULT = 8;
constexpr uint8_t ACK = 9;
constexpr uint8_t NACK = 10;
constexpr uint8_t ABORT = 11;
constexpr uint8_t LOG = 12;
constexpr uint8_t ERROR_GENERIC = 1;
constexpr uint8_t ERROR_SEQUENCE = 2;
constexpr uint8_t ERROR_CRC = 3;
constexpr uint8_t ERROR_SD = 4;
constexpr uint16_t ACK_REQUIRED = 1;

struct Frame {
    uint8_t type = 0;
    uint16_t flags = 0;
    uint32_t transaction = 0;
    uint16_t sequence = 0;
    uint32_t payloadLength = 0;
    uint8_t* payload = nullptr;
};

Frame s_frame;
uint8_t s_header[20];
uint8_t* s_packet = nullptr;
size_t s_packetLength = 0;
size_t s_packetRead = 0;
uint32_t s_pcmTransaction = 0;
bool s_fileActive = false;
uint32_t s_fileTransaction = 0;
uint32_t s_fileSize = 0;
uint32_t s_fileCrc = 0;
uint16_t expectedSequence = 0;
uint32_t receivedBytes = 0;
bool s_fileCompleted = false;
uint32_t s_completedFileTransaction = 0;
uint16_t s_completedFileSequence = 0;
uint32_t s_completedFileSize = 0;
uint32_t s_liveAudioTransaction = 0;
bool s_resultReady = false;
uint32_t s_lastResultTransaction = 0;
bool s_haveResultTransaction = false;
LinkResult s_result;
bool s_detailProgressReady = false;
LinkDetailProgress s_detailProgress;
WiFiUDP s_udp;
IPAddress s_peerIp;
uint16_t s_peerPort = 0;
bool s_peerKnown = false;
bool s_mdnsStarted = false;
bool s_udpStarted = false;
bool s_hostExternalAudio = false;
uint32_t s_lastWifiStatusLog = 0;

void serviceUdp() {
    const bool connected = WiFi.status() == WL_CONNECTED;
    if (!connected) {
        s_peerKnown = false;
        s_udpStarted = false;
        if (millis() - s_lastWifiStatusLog >= 5000) {
            s_lastWifiStatusLog = millis();
            Serial.printf("link: WiFi status=%d\n", (int)WiFi.status());
        }
        return;
    }
    if (!s_udpStarted) {
        s_udp.stop();
        s_udpStarted = s_udp.begin(8765) == 1;
    }
    if (!s_mdnsStarted) {
        s_mdnsStarted = MDNS.begin("perch");
        Serial.printf("link: ip=%s\n", WiFi.localIP().toString().c_str());
        Serial.printf("link: mdns=%s\n", s_mdnsStarted ? "perch.local" : "failed");
        if (s_mdnsStarted) MDNS.addService("pbrd", "udp", 8765);
    }
}

int linkAvailable() {
#if LYREBIRD_RADAR_PREVIEW
    return Serial.available();
#else
    if (!s_packet) return 0;
    if (s_packetRead < s_packetLength) return (int)(s_packetLength - s_packetRead);
    serviceUdp();
    if (!s_udpStarted) return 0;
    const int length = s_udp.parsePacket();
    if (length <= 0) return 0;
    s_peerIp = s_udp.remoteIP();
    s_peerPort = s_udp.remotePort();
    s_peerKnown = true;
    if (length > (int)(LINK_MAX_PAYLOAD + 24)) {
        while (s_udp.available()) s_udp.read();
        return 0;
    }
    const int received = s_udp.read(s_packet, length);
    if (received != length) return 0;
    s_packetLength = (size_t)length;
    s_packetRead = 0;
    return length;
#endif
}

int linkRead() {
#if LYREBIRD_RADAR_PREVIEW
    return Serial.read();
#else
    if (linkAvailable() <= 0) return -1;
    return s_packet[s_packetRead++];
#endif
}

int linkReadBytes(uint8_t* data, size_t length) {
#if LYREBIRD_RADAR_PREVIEW
    return (int)Serial.readBytes((char*)data, length);
#else
    if (!data || linkAvailable() <= 0) return 0;
    const size_t count = length < s_packetLength - s_packetRead ? length : s_packetLength - s_packetRead;
    memcpy(data, s_packet + s_packetRead, count);
    s_packetRead += count;
    return (int)count;
#endif
}

size_t linkWrite(const uint8_t* data, size_t length) {
#if LYREBIRD_RADAR_PREVIEW
    return Serial.write(data, length);
#else
    serviceUdp();
    if (!s_peerKnown || !s_udpStarted) {
        Serial.printf("link: UDP send unavailable peer=%d socket=%d\n", (int)s_peerKnown, (int)s_udpStarted);
        return 0;
    }
    if (!s_udp.beginPacket(s_peerIp, s_peerPort)) {
        Serial.printf("link: UDP begin failed wifi=%d ip=%s port=%u free=%u largest=%u errno=%d\n",
                      (int)WiFi.status(), s_peerIp.toString().c_str(), (unsigned)s_peerPort,
                      (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                      errno);
        return 0;
    }
    const size_t written = s_udp.write(data, length);
    const int ended = s_udp.endPacket();
    if (ended != 1 || written != length) {
        Serial.printf("link: UDP finish failed written=%u/%u end=%d wifi=%d errno=%d free=%u largest=%u\n",
                      (unsigned)written, (unsigned)length, ended, (int)WiFi.status(), errno,
                      (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
        return 0;
    }
    return written;
#endif
}

uint16_t read16(const uint8_t* data) {
    return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

uint32_t read32(const uint8_t* data) {
    return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
           ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

void write16(uint8_t* output, uint16_t value) {
    output[0] = value & 0xff;
    output[1] = value >> 8;
}

void write32(uint8_t* output, uint32_t value) {
    output[0] = value & 0xff;
    output[1] = (value >> 8) & 0xff;
    output[2] = (value >> 16) & 0xff;
    output[3] = value >> 24;
}

bool readExact(uint8_t* output, size_t length, uint32_t timeoutMs) {
    const uint32_t start = millis();
    size_t received = 0;
    uint8_t discard[64];
    while (received < length) {
        const int available = linkAvailable();
        if (available > 0) {
            size_t wanted = length - received;
            if (wanted > (size_t)available) wanted = (size_t)available;
            if (!output && wanted > sizeof(discard)) wanted = sizeof(discard);
            const int count = linkReadBytes(output ? output + received : discard, wanted);
            if (count > 0) {
                received += (size_t)count;
                continue;
            }
        }
        if (timeoutMs == 0 || millis() - start >= timeoutMs) return false;
        delay(1);
    }
    return true;
}

bool sendBytes(const uint8_t* data, size_t length) {
    return linkWrite(data, length) == length;
}

bool sendFrame(uint8_t type, uint32_t transaction, uint16_t sequence,
               const uint8_t* payload, uint32_t length, uint16_t flags = 0) {
    if (length > LINK_MAX_PAYLOAD || !s_packet) return false;
    memcpy(s_packet, "PBRD", 4);
    s_packet[4] = PROTOCOL_VERSION;
    s_packet[5] = type;
    write16(s_packet + 6, flags);
    write32(s_packet + 8, transaction);
    write16(s_packet + 12, sequence);
    write16(s_packet + 14, 0);
    write32(s_packet + 16, length);
    if (length) memmove(s_packet + 20, payload, length);
    uint32_t crc = crc32Update(0, s_packet, 20 + length);
    write32(s_packet + 20 + length, crc);
    return sendBytes(s_packet, 20 + length + 4);
}

bool readFrame(Frame& frame, uint32_t timeoutMs = 2) {
    if (!readExact(s_header, sizeof(s_header), timeoutMs)) return false;
    const uint8_t version = s_header[4];
    const uint32_t length = read32(s_header + 16);
#if !LYREBIRD_RADAR_PREVIEW
    if (s_packetLength != length + 24) {
        s_packetRead = s_packetLength;
        return false;
    }
#endif
    if (memcmp(s_header, "PBRD", 4) || version != PROTOCOL_VERSION || length > LINK_MAX_PAYLOAD) {
        s_packetRead = s_packetLength;
        return false;
    }
    frame.type = s_header[5];
    frame.flags = read16(s_header + 6);
    frame.transaction = read32(s_header + 8);
    frame.sequence = read16(s_header + 12);
    frame.payloadLength = length;
    if (length && !s_frame.payload) return false;
    if (length && !readExact(frame.payload, length, 5000)) return false;
    uint8_t expectedCrcBytes[4];
    if (!readExact(expectedCrcBytes, sizeof(expectedCrcBytes), 5000)) return false;
    uint32_t actualCrc = crc32Update(0, s_header, sizeof(s_header));
    if (length) actualCrc = crc32Update(actualCrc, frame.payload, length);
    if (actualCrc != read32(expectedCrcBytes)) return false;
    return true;
}

void sendAck(uint8_t originalType, uint32_t transaction, uint16_t sequence,
             uint32_t offset, uint8_t error) {
    uint8_t payload[8];
    payload[0] = originalType;
    write16(payload + 1, sequence);
    write32(payload + 3, offset);
    payload[7] = error;
    sendFrame(ACK, transaction, 0, payload, sizeof(payload));
}

void sendNack(uint8_t originalType, uint32_t transaction, uint16_t sequence,
              uint32_t offset, uint8_t error) {
    uint8_t payload[8];
    payload[0] = originalType;
    write16(payload + 1, sequence);
    write32(payload + 3, offset);
    payload[7] = error;
    sendFrame(NACK, transaction, 0, payload, sizeof(payload));
}

bool waitAck(uint8_t originalType, uint32_t transaction, uint16_t sequence,
             uint32_t offset, uint32_t timeoutMs, void (*onProgress)() = nullptr) {
    const uint32_t start = millis();
    while (millis() - start < timeoutMs) {
        if (onProgress) onProgress();
        if (!readFrame(s_frame, 20)) continue;
        if (s_frame.type != ACK && s_frame.type != NACK) continue;
        if (s_frame.transaction != transaction || s_frame.payloadLength != 8) continue;
        const uint8_t original = s_frame.payload[0];
        const uint16_t acknowledgedSequence = read16(s_frame.payload + 1);
        const uint32_t acknowledgedOffset = read32(s_frame.payload + 3);
        const uint8_t error = s_frame.payload[7];
        if (original != originalType || acknowledgedSequence != sequence ||
            acknowledgedOffset != offset) continue;
        return s_frame.type == ACK && error == 0;
    }
    return false;
}

void resetTransaction() {
    if (s_fileActive) cacheWriterAbort();
    s_fileActive = false;
    s_fileTransaction = 0;
    s_fileSize = 0;
    s_fileCrc = 0;
    expectedSequence = 0;
    receivedBytes = 0;
}

void parseResult(const Frame& frame) {
    if (s_haveResultTransaction && s_lastResultTransaction == frame.transaction) {
        sendAck(RESULT, frame.transaction, frame.sequence, 0, 0);
        return;
    }
    const uint8_t* payload = frame.payload;
    const uint32_t length = frame.payloadLength;
    char text[LINK_MAX_TEXT + 1];
    if (length > LINK_MAX_TEXT) {
        sendNack(RESULT, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    memcpy(text, payload, length);
    text[length] = 0;
    LinkResult parsed;
    bool scientific = false;
    bool map = false;
    char* save = nullptr;
    for (char* line = strtok_r(text, "\n", &save); line; line = strtok_r(nullptr, "\n", &save)) {
        char* separator = strchr(line, '=');
        if (!separator) continue;
        *separator = 0;
        const char* value = separator + 1;
        if (!strcmp(line, "scientific")) {
            snprintf(parsed.scientificName, sizeof(parsed.scientificName), "%s", value);
            scientific = true;
        } else if (!strcmp(line, "en")) {
            snprintf(parsed.englishName, sizeof(parsed.englishName), "%s", value);
        } else if (!strcmp(line, "confidence")) {
            parsed.confidence = strtof(value, nullptr);
        } else if (!strcmp(line, "speciesIndex")) {
            parsed.speciesIndex = (int32_t)strtol(value, nullptr, 10);
        } else if (!strcmp(line, "mapVersion")) {
            snprintf(parsed.mapVersion, sizeof(parsed.mapVersion), "%s", value);
            map = true;
        } else if (!strcmp(line, "cacheStatus")) {
            parsed.cacheStatus = (uint8_t)strtoul(value, nullptr, 10);
        } else if (!strcmp(line, "detailStatus")) {
            parsed.detailStatus = (uint8_t)strtoul(value, nullptr, 10);
        } else if (!strcmp(line, "recipeVersion")) {
            snprintf(parsed.recipeVersion, sizeof(parsed.recipeVersion), "%s", value);
        } else if (!strcmp(line, "recordingVersion")) {
            snprintf(parsed.recordingVersion, sizeof(parsed.recordingVersion), "%s", value);
        }
    }
    if (!scientific || !map) {
        sendNack(RESULT, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    s_result = parsed;
    s_resultReady = true;
    s_lastResultTransaction = frame.transaction;
    s_haveResultTransaction = true;
    sendAck(RESULT, frame.transaction, frame.sequence, 0, 0);
}

void handleFileBegin(const Frame& frame) {
    resetTransaction();
    if (frame.payloadLength != 57 && frame.payloadLength != 73) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    char name[48];
    memcpy(name, frame.payload + 1, sizeof(name));
    name[sizeof(name) - 1] = 0;
    const uint8_t kind = frame.payload[0];
    const uint32_t size = read32(frame.payload + 49);
    const uint32_t crc = read32(frame.payload + 53);
    const char* recipe = nullptr;
    char recipeVersion[17] = {0};
    if (kind >= CACHE_FILE_MAP && kind <= CACHE_FILE_TOWER_TRANSITION) {
        if (frame.payloadLength != 73) {
            sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
            return;
        }
        memcpy(recipeVersion, frame.payload + 57, 16);
        recipe = recipeVersion;
    } else if (frame.payloadLength != 57) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    if (!cacheWriterBegin(kind, name, recipe, size, crc)) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_SD);
        return;
    }
    s_fileActive = true;
    s_fileCompleted = false;
    s_fileTransaction = frame.transaction;
    s_fileSize = size;
    s_fileCrc = crc;
    expectedSequence = 0;
    receivedBytes = 0;
    sendAck(frame.type, frame.transaction, frame.sequence, 0, 0);
}

void handleFileData(const Frame& frame) {
    if (!s_fileActive || frame.transaction != s_fileTransaction) {
        sendNack(frame.type, frame.transaction, frame.sequence, receivedBytes, ERROR_GENERIC);
        return;
    }
    if (frame.sequence < expectedSequence) {
        sendAck(frame.type, frame.transaction, frame.sequence, receivedBytes, 0);
        return;
    }
    if (frame.sequence != expectedSequence || receivedBytes + frame.payloadLength > s_fileSize) {
        sendNack(frame.type, frame.transaction, expectedSequence, receivedBytes, ERROR_SEQUENCE);
        return;
    }
    if (!cacheWriterWrite(frame.payload, frame.payloadLength)) {
        sendNack(frame.type, frame.transaction, expectedSequence, receivedBytes, ERROR_SD);
        resetTransaction();
        return;
    }
    receivedBytes += frame.payloadLength;
    expectedSequence++;
    if (frame.flags & ACK_REQUIRED) {
        sendAck(frame.type, frame.transaction, frame.sequence, receivedBytes, 0);
    }
}

void handleFileEnd(const Frame& frame) {
    if (s_fileCompleted && s_completedFileTransaction == frame.transaction &&
        s_completedFileSequence == frame.sequence && frame.payloadLength == 4) {
        sendAck(frame.type, frame.transaction, frame.sequence, s_completedFileSize, 0);
        return;
    }
    if (frame.payloadLength != 4) {
        sendNack(frame.type, frame.transaction, expectedSequence, receivedBytes, ERROR_GENERIC);
        resetTransaction();
        return;
    }
    const uint32_t expectedCrc = read32(frame.payload);
    const bool valid = s_fileActive && frame.transaction == s_fileTransaction &&
                       frame.sequence == expectedSequence && receivedBytes == s_fileSize &&
                       expectedCrc == s_fileCrc && frame.payloadLength == 4;
    if (!valid) {
        sendNack(frame.type, frame.transaction, expectedSequence, receivedBytes, ERROR_CRC);
        resetTransaction();
        return;
    }
    if (!cacheWriterFinish()) {
        sendNack(frame.type, frame.transaction, expectedSequence, receivedBytes, ERROR_SD);
        resetTransaction();
        return;
    }
    s_fileCompleted = true;
    s_completedFileTransaction = frame.transaction;
    s_completedFileSequence = frame.sequence;
    s_completedFileSize = receivedBytes;
    sendAck(frame.type, frame.transaction, frame.sequence, receivedBytes, 0);
    resetTransaction();
}

void handleCacheQuery(const Frame& frame) {
    const uint32_t started = micros();
    if (frame.payloadLength != 113) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    char name[48];
    char map[65];
    memcpy(name, frame.payload, sizeof(name));
    memcpy(map, frame.payload + 48, sizeof(map));
    name[sizeof(name) - 1] = 0;
    map[sizeof(map) - 1] = 0;
    CacheEntry entry;
    const CacheStatus status = cacheLookup(name, map, entry);
    sendAck(frame.type, frame.transaction, frame.sequence,
            status == CACHE_HIT ? CACHE_STICKER_BYTES : 0, status);
    Serial.printf("timing: cache query status=%d elapsed=%lu us\n", (int)status,
                  (unsigned long)(micros() - started));
}

void handleDetailQuery(const Frame& frame) {
    const uint32_t started = micros();
    if (frame.payloadLength != 129) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    char name[48];
    char map[65];
    char recipe[17];
    memcpy(name, frame.payload, sizeof(name));
    memcpy(map, frame.payload + 48, sizeof(map));
    memcpy(recipe, frame.payload + 113, 16);
    name[sizeof(name) - 1] = 0;
    map[sizeof(map) - 1] = 0;
    recipe[sizeof(recipe) - 1] = 0;
    DetailCacheEntry entry;
    const CacheStatus status = cacheLookupDetail(name, map, recipe, entry);
    sendAck(frame.type, frame.transaction, frame.sequence, 0, status);
    Serial.printf("timing: detail query status=%d elapsed=%lu us\n", (int)status,
                  (unsigned long)(micros() - started));
}

void handleCallQuery(const Frame& frame) {
    if (frame.payloadLength != 129) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    char name[48];
    char map[65];
    char recording[17];
    memcpy(name, frame.payload, sizeof(name));
    memcpy(map, frame.payload + 48, sizeof(map));
    memcpy(recording, frame.payload + 113, 16);
    name[sizeof(name) - 1] = 0;
    map[sizeof(map) - 1] = 0;
    recording[sizeof(recording) - 1] = 0;
    DetailCacheEntry entry;
    const CacheStatus status = cacheLookupCall(name, map, recording, entry);
    sendAck(frame.type, frame.transaction, frame.sequence, 0, status);
}

void handleWorldQuery(const Frame& frame) {
    const uint32_t started = micros();
    if (frame.payloadLength != 4) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    const CacheStatus status = cacheLookupWorld(read32(frame.payload));
    sendAck(frame.type, frame.transaction, frame.sequence, 0, status);
    Serial.printf("timing: world query status=%d elapsed=%lu us\n", (int)status,
                  (unsigned long)(micros() - started));
}

void handleMediaQuery(const Frame& frame) {
    const uint32_t started = micros();
    if (frame.payloadLength != 5) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    const CacheStatus status = cacheLookupMedia(frame.payload[0], read32(frame.payload + 1));
    sendAck(frame.type, frame.transaction, frame.sequence, 0, status);
    Serial.printf("timing: media query status=%d elapsed=%lu us\n", (int)status,
                  (unsigned long)(micros() - started));
}

void handleLiveDetail(const Frame& frame) {
    if (!liveSessionBeginDetail(frame.payload, frame.payloadLength)) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    sendAck(frame.type, frame.transaction, frame.sequence, 0, 0);
    Serial.printf("live: session=%s\n", liveSessionInfo().session);
}

void handleLiveAudioBegin(const Frame& frame) {
    if (!liveSessionBeginAudio(frame.payload, frame.payloadLength)) {
        sendNack(frame.type, frame.transaction, frame.sequence, 0, ERROR_GENERIC);
        return;
    }
    s_liveAudioTransaction = frame.transaction;
    sendAck(frame.type, frame.transaction, frame.sequence, 0, 0);
}

void handleLiveAudioData(const Frame& frame) {
    if (frame.transaction != s_liveAudioTransaction) {
        sendNack(frame.type, frame.transaction, frame.sequence,
                 liveAudioWrittenBytes(), ERROR_GENERIC);
        return;
    }
    if (frame.sequence < liveAudioExpectedSequence()) {
        sendAck(frame.type, frame.transaction, frame.sequence, liveAudioWrittenBytes(), 0);
        return;
    }
    if (frame.sequence != liveAudioExpectedSequence() ||
        !liveSessionWriteAudio(frame.sequence, frame.payload, frame.payloadLength)) {
        sendNack(frame.type, frame.transaction, liveAudioExpectedSequence(),
                 liveAudioWrittenBytes(), ERROR_SEQUENCE);
        return;
    }
    if (frame.flags & ACK_REQUIRED) {
        sendAck(frame.type, frame.transaction, frame.sequence, liveAudioWrittenBytes(), 0);
    }
}

void handleLiveAudioEnd(const Frame& frame) {
    if (frame.transaction != s_liveAudioTransaction) {
        sendNack(frame.type, frame.transaction, frame.sequence,
                 liveAudioWrittenBytes(), ERROR_GENERIC);
        return;
    }
    if (!liveSessionEndAudio(frame.sequence, frame.payload, frame.payloadLength)) {
        sendNack(frame.type, frame.transaction, liveAudioExpectedSequence(),
                 liveAudioWrittenBytes(), ERROR_CRC);
        return;
    }
    sendAck(frame.type, frame.transaction, frame.sequence, liveAudioWrittenBytes(), 0);
    Serial.printf("live: END bytes=%lu frames=%lu\n",
                  (unsigned long)liveAudioWrittenBytes(), (unsigned long)liveAudioFrames());
}

void parseDetailProgress(const Frame& frame) {
    if (frame.payloadLength != 18) return;
    LinkDetailProgress parsed;
    parsed.phase = frame.payload[0];
    parsed.percent = frame.payload[1] > 100 ? 100 : frame.payload[1];
    memcpy(parsed.recipeVersion, frame.payload + 2, 16);
    parsed.recipeVersion[sizeof(parsed.recipeVersion) - 1] = 0;
    s_detailProgress = parsed;
    s_detailProgressReady = true;
}
}

void linkInit() {
    if (!s_packet) {
        s_packet = (uint8_t*)heap_caps_malloc(LINK_MAX_PAYLOAD + 24, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    if (!s_packet) {
        s_frame.payload = nullptr;
        Serial.println("link: UDP packet allocation failed");
        return;
    }
    s_frame.payload = s_packet + 20;
    cacheInit();
    resetTransaction();
    s_resultReady = false;
    s_detailProgressReady = false;
    s_hostExternalAudio = false;
#if !LYREBIRD_RADAR_PREVIEW
    WiFi.setSleep(false);
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    if (strlen(PERCH_WIFI_SSID)) {
        WiFi.begin(PERCH_WIFI_SSID, PERCH_WIFI_PASSWORD);
    } else {
        WiFi.begin();
    }
    s_udpStarted = s_udp.begin(8765) == 1;
    Serial.println("link: joining router LAN as perch.local:8765/udp");
#endif
}

bool linkSendPcm(const uint8_t* data, size_t length, void (*onProgress)()) {
    Serial.printf("link: PCM start peer=%d socket=%d bytes=%u\n",
                  (int)s_peerKnown, (int)s_udpStarted, (unsigned)length);
    if (!data || length != 288000) return false;
    const uint32_t transaction = ++s_pcmTransaction;
    if (transaction == 0) return false;
    const uint32_t crc = crc32Update(0, data, length);
    uint8_t startPayload[12];
    write32(startPayload, 48000);
    write32(startPayload + 4, length);
    write32(startPayload + 8, crc);
    if (!sendFrame(REC_START, transaction, 0, startPayload, sizeof(startPayload))) {
        Serial.println("link: REC_START send failed");
        return false;
    }
    if (!waitAck(REC_START, transaction, 0, 0, 1500, onProgress)) {
        Serial.println("link: REC_START ACK failed");
        return false;
    }
    uint16_t sequence = 1;
    uint32_t offset = 0;
    while (offset < length) {
        const uint32_t wanted = length - offset > 1200 ? 1200 : length - offset;
        if (onProgress) onProgress();
        if (!sendFrame(REC_DATA, transaction, sequence, data + offset, wanted) ||
            !waitAck(REC_DATA, transaction, sequence, offset + wanted, 1500, onProgress)) {
            Serial.printf("link: REC_DATA failed seq=%u offset=%lu\n",
                          sequence, (unsigned long)offset);
            return false;
        }
        offset += wanted;
        sequence++;
    }
    uint8_t crcPayload[4];
    write32(crcPayload, crc);
    if (!sendFrame(REC_END, transaction, sequence, crcPayload, sizeof(crcPayload))) {
        Serial.println("link: REC_END send failed");
        return false;
    }
    if (!waitAck(REC_END, transaction, sequence, length, 1500, onProgress)) {
        Serial.println("link: REC_END ACK failed");
        return false;
    }
    Serial.println("link: PCM complete");
    return true;
}

void linkService() {
#if !LYREBIRD_RADAR_PREVIEW
    serviceUdp();
#endif
}

bool linkHostExternalAudio() {
    return s_hostExternalAudio;
}

void linkPoll(void (*onProgress)()) {
    const bool active = s_fileActive ||
                        (liveAudioWrittenBytes() > 0 && !liveAudioComplete() && !liveAudioFailed());
    const uint8_t budget = active ? 4 : 1;
    for (uint8_t frameIndex = 0; frameIndex < budget; frameIndex++) {
        if (!readFrame(s_frame)) return;
        switch (s_frame.type) {
        case FILE_BEGIN:
            handleFileBegin(s_frame);
            break;
        case FILE_DATA:
            handleFileData(s_frame);
            break;
        case FILE_END:
            handleFileEnd(s_frame);
            break;
        case CACHE_QUERY:
            handleCacheQuery(s_frame);
            break;
        case DETAIL_QUERY:
            handleDetailQuery(s_frame);
            break;
        case DETAIL_PROGRESS:
            parseDetailProgress(s_frame);
            break;
        case CALL_QUERY:
            handleCallQuery(s_frame);
            break;
        case WORLD_QUERY:
            handleWorldQuery(s_frame);
            break;
        case MEDIA_QUERY:
            handleMediaQuery(s_frame);
            break;
        case LIVE_DETAIL:
            handleLiveDetail(s_frame);
            break;
        case LIVE_AUDIO_BEGIN:
            handleLiveAudioBegin(s_frame);
            break;
        case LIVE_AUDIO_DATA:
            handleLiveAudioData(s_frame);
            break;
        case LIVE_AUDIO_END:
            handleLiveAudioEnd(s_frame);
            break;
        case RESULT:
            parseResult(s_frame);
            break;
        case ABORT:
            liveAudioAbort();
            resetTransaction();
            sendAck(s_frame.type, s_frame.transaction, s_frame.sequence, 0, 0);
            break;
        case LOG:
            if (s_frame.flags & ACK_REQUIRED) {
                sendAck(s_frame.type, s_frame.transaction, s_frame.sequence, 0, 0);
            }
            if (s_frame.payloadLength == 19 &&
                !memcmp(s_frame.payload, "host-audio-external", 19)) {
                s_hostExternalAudio = true;
            } else if (s_frame.payloadLength == 11 &&
                       !memcmp(s_frame.payload, "host-online", 11)) {
                s_hostExternalAudio = false;
            }
            break;
        default:
            sendNack(s_frame.type, s_frame.transaction, s_frame.sequence, 0, ERROR_GENERIC);
            break;
        }
        if (onProgress && (s_frame.type == FILE_DATA || s_frame.type == LIVE_AUDIO_DATA)) {
            onProgress();
        }
    }
}

void linkAbort() {
    sendFrame(ABORT, s_fileTransaction, expectedSequence, nullptr, 0);
    resetTransaction();
}

void linkLog(const char* message) {
    if (!message) return;
    sendFrame(LOG, 0, 0, (const uint8_t*)message, strnlen(message, LINK_MAX_TEXT));
}

bool linkManualCapture(const char* message, void (*onProgress)()) {
    if (!message) return false;
    const uint32_t transaction = ++s_pcmTransaction;
    const size_t length = strnlen(message, LINK_MAX_TEXT);
    for (uint8_t attempt = 0; attempt < 3; ++attempt) {
        if (sendFrame(LOG, transaction, 0, (const uint8_t*)message, length, ACK_REQUIRED) &&
            waitAck(LOG, transaction, 0, 0, 200, onProgress)) {
            return true;
        }
        if (attempt < 2) Serial.printf("link: capture command retry %u/3\n", (unsigned)(attempt + 2));
    }
    Serial.println("link: capture command failed");
    return false;
}

bool linkTakeResult(LinkResult& result) {
    if (!s_resultReady) return false;
    result = s_result;
    s_resultReady = false;
    return true;
}

bool linkTakeDetailProgress(LinkDetailProgress& progress) {
    if (!s_detailProgressReady) return false;
    progress = s_detailProgress;
    s_detailProgressReady = false;
    return true;
}
