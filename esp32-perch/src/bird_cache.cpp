#include "bird_cache.h"

#include <Arduino.h>
#include <SdFat.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include "crc32.h"
#include "wav_pcm.h"

extern SdFs s_sdfat;

namespace {
SemaphoreHandle_t s_sdMutex = nullptr;
FsFile s_writer;
bool s_writerActive = false;
uint8_t s_writerKind = 0;
uint32_t s_writerSize = 0;
uint32_t s_writerCrc = 0;
uint32_t s_writerExpectedCrc = 0;
uint32_t s_writerReceived = 0;
char s_writerName[48];
char s_writerRecipe[17];
char s_partPath[160];
char s_finalPath[160];
bool s_lineOverflow = false;
char s_readMetaLine[CACHE_DETAIL_PROFILE_MAX];
bool s_lookupMemoValid = false;
char s_lookupMemoName[48] = {0};
char s_lookupMemoMap[65] = {0};
CacheEntry s_lookupMemoEntry;
bool s_detailMemoValid = false;
char s_detailMemoName[48] = {0};
char s_detailMemoMap[65] = {0};
char s_detailMemoRecipe[17] = {0};
DetailCacheEntry s_detailMemoEntry;
bool s_worldMemoValid = false;
uint32_t s_worldMemoCrc = 0;
CacheProgressCallback s_progressCallback = nullptr;

void cacheProgress() {
    if (s_progressCallback) s_progressCallback();
}

void invalidateLookupMemos() {
    s_lookupMemoValid = false;
    s_detailMemoValid = false;
    s_worldMemoValid = false;
}

struct SdGuard {
    SdGuard() { sdLock(); }
    ~SdGuard() { sdUnlock(); }
};

struct TimingGuard {
    const char* stage;
    const uint32_t started = micros();
    ~TimingGuard() {
        const uint32_t elapsed = micros() - started;
        if (elapsed >= 1000) Serial.printf("timing: %s elapsed=%lu us\n", stage, (unsigned long)elapsed);
    }
};

void copyText(char* destination, size_t capacity, const char* value) {
    if (!value || !*value) value = "暂无资料";
    snprintf(destination, capacity, "%s", value);
}

bool validScientific(const char* name) {
    if (!name || !isalpha((unsigned char)name[0])) return false;
    const size_t length = strlen(name);
    if (length == 0 || length >= 48 || strstr(name, "..")) return false;
    for (size_t i = 0; i < length; i++) {
        const unsigned char c = name[i];
        if (!isalnum(c) && c != '_' && c != '.' && c != '-') return false;
    }
    return true;
}

bool scientificPathName(const char* scientificName, char* output, size_t capacity) {
    if (!scientificName || !output || capacity < 2) return false;
    size_t length = 0;
    bool separator = false;
    for (const uint8_t* p = (const uint8_t*)scientificName; *p && length + 1 < capacity; p++) {
        const uint8_t c = *p;
        if (isalnum(c) || c == '_' || c == '.' || c == '-') {
            output[length++] = (char)c;
            separator = false;
        } else if (!separator) {
            output[length++] = '_';
            separator = true;
        }
    }
    output[length] = 0;
    return validScientific(output);
}

bool scientificMatches(const char* displayName, const char* safeName) {
    if (!displayName || !safeName) return false;
    while (true) {
        while (*displayName == ' ' || *displayName == '_') displayName++;
        while (*safeName == ' ' || *safeName == '_') safeName++;
        if (*displayName != *safeName) return false;
        if (!*displayName) return true;
        displayName++;
        safeName++;
    }
}

bool makePath(char* output, size_t capacity, const char* name, const char* filename) {
    if (!validScientific(name)) return false;
    const int written = snprintf(output, capacity, "/birds/%s/%s", name, filename);
    return written > 0 && (size_t)written < capacity;
}

bool detailKind(uint8_t kind) {
    return kind >= CACHE_FILE_MAP && kind <= CACHE_FILE_TOWER_TRANSITION;
}

bool validRecipeVersion(const char* version) {
    if (!version || strlen(version) != 16) return false;
    for (size_t i = 0; i < 16; i++) {
        const char c = version[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

bool makePackagePath(char* output, size_t capacity, const char* name,
                     const char* recipe, const char* filename) {
    if (!validScientific(name) || !validRecipeVersion(recipe)) return false;
    const int written = snprintf(output, capacity, "/birds/%s/packages/%s/%s",
                                 name, recipe, filename);
    return written > 0 && (size_t)written < capacity;
}

bool makeCallPath(char* output, size_t capacity, const char* name,
                  const char* recipe, const char* recording, const char* filename,
                  bool staging) {
    if (!validScientific(name) || !validRecipeVersion(recipe)) return false;
    int written;
    if (staging) {
        written = snprintf(output, capacity, "/birds/%s/packages/%s/calls/.staging/%s",
                           name, recipe, filename);
    } else {
        if (!validRecipeVersion(recording)) return false;
        written = snprintf(output, capacity, "/birds/%s/packages/%s/calls/%s/%s",
                           name, recipe, recording, filename);
    }
    return written > 0 && (size_t)written < capacity;
}

bool makeWorldPath(char* output, size_t capacity, bool temporary) {
    const int written = snprintf(output, capacity, temporary ? "/birds/world.part" : "/birds/world.rgb565");
    return written > 0 && (size_t)written < capacity;
}

bool makeMediaPath(char* output, size_t capacity, uint8_t kind, bool temporary) {
    const char* filename = nullptr;
    if (kind == CACHE_FILE_SCAN_VIDEO) filename = temporary ? "scan.part" : "scan.pvb";
    else if (kind == CACHE_FILE_INFER_VIDEO) filename = temporary ? "infer.part" : "infer.pvb";
    else if (kind == CACHE_FILE_CLICK_SOUND) filename = temporary ? "click.part" : "click.wav";
    else if (kind == CACHE_FILE_TOWER_TRANSITION) filename = temporary ? "tower.part" : "tower.wav";
    if (!filename) return false;
    const int written = snprintf(output, capacity, "/media/%s", filename);
    return written > 0 && (size_t)written < capacity;
}

const char* filenameFor(uint8_t kind, bool temporary) {
    if (kind == CACHE_FILE_STICKER) return temporary ? "sticker.part" : "sticker.rgb565";
    if (kind == CACHE_FILE_META) return temporary ? "meta.part" : "meta.txt";
    if (kind == CACHE_FILE_MAP) return temporary ? "map.part" : "map.bin";
    if (kind == CACHE_FILE_NARRATION) return temporary ? "narration.part" : "narration.wav";
    if (kind == CACHE_FILE_CALL) return temporary ? "call.part" : "call.wav";
    if (kind == CACHE_FILE_PACKAGE) return temporary ? "package.part" : "package.txt";
    if (kind == CACHE_FILE_DETAIL) return temporary ? "detail.part" : "detail.txt";
    if (kind == CACHE_FILE_DETAIL_STICKER) return temporary ? "sticker.part" : "sticker.rgb565";
    if (kind == CACHE_FILE_VISUAL) return temporary ? "call-visual.part" : "call-visual.bin";
    if (kind == CACHE_FILE_WORLD) return temporary ? "world.part" : "world.rgb565";
    if (kind == CACHE_FILE_CALL_PACKAGE) return temporary ? "call.part" : "call.txt";
    if (kind == CACHE_FILE_MONTHLY) return temporary ? "monthly.part" : "monthly.bin";
    if (kind == CACHE_FILE_PROFILE) return temporary ? "profile.part" : "profile.txt";
    if (kind == CACHE_FILE_SCAN_VIDEO) return temporary ? "scan.part" : "scan.pvb";
    if (kind == CACHE_FILE_INFER_VIDEO) return temporary ? "infer.part" : "infer.pvb";
    if (kind == CACHE_FILE_CLICK_SOUND) return temporary ? "click.part" : "click.wav";
    if (kind == CACHE_FILE_TOWER_TRANSITION) return temporary ? "tower.part" : "tower.wav";
    return nullptr;
}

bool recoverWithBackup(const char* path) {
    if (s_sdfat.exists(path)) return true;
    char backupPath[160];
    const int written = snprintf(backupPath, sizeof(backupPath), "%s.bak", path);
    if (written <= 0 || (size_t)written >= sizeof(backupPath) || !s_sdfat.exists(backupPath)) {
        return true;
    }
    return s_sdfat.rename(backupPath, path);
}

bool replaceWithBackup() {
    char backupPath[160];
    const int written = snprintf(backupPath, sizeof(backupPath), "%s.bak", s_finalPath);
    if (written <= 0 || (size_t)written >= sizeof(backupPath)) return false;
    if (s_sdfat.exists(backupPath)) s_sdfat.remove(backupPath);
    const bool hadFinal = s_sdfat.exists(s_finalPath);
    if (hadFinal && !s_sdfat.rename(s_finalPath, backupPath)) return false;
    if (!s_sdfat.rename(s_partPath, s_finalPath)) {
        if (hadFinal) s_sdfat.rename(backupPath, s_finalPath);
        return false;
    }
    if (hadFinal) s_sdfat.remove(backupPath);
    return true;
}

bool crc32File(const char* path, uint32_t expectedSize, uint32_t& result) {
    if (!recoverWithBackup(path)) return false;
    FsFile file = s_sdfat.open(path, O_READ);
    if (!file || file.fileSize() != expectedSize) {
        file.close();
        return false;
    }
    uint8_t buffer[512];
    uint32_t crc = 0;
    uint32_t remaining = expectedSize;
    while (remaining) {
        const uint32_t wanted = remaining > sizeof(buffer) ? sizeof(buffer) : remaining;
        const int actual = file.read(buffer, wanted);
        if (actual <= 0 || (uint32_t)actual != wanted) {
            file.close();
            return false;
        }
        crc = crc32Update(crc, buffer, actual);
        remaining -= actual;
        cacheProgress();
    }
    file.close();
    result = crc;
    return true;
}

bool nextLine(FsFile& file, char* line, size_t capacity) {
    size_t length = 0;
    int value = 0;
    while ((value = file.read()) >= 0) {
        if (value == '\n') break;
        if (length + 1 >= capacity) {
            s_lineOverflow = true;
            return false;
        }
        line[length++] = (char)value;
    }
    if (length && line[length - 1] == '\r') length--;
    line[length] = 0;
    cacheProgress();
    return value >= 0 || length > 0;
}

void setMetaField(CacheEntry& entry, const char* key, const char* value) {
    if (!strcmp(key, "zh")) copyText(entry.zh, sizeof(entry.zh), value);
    else if (!strcmp(key, "en")) copyText(entry.en, sizeof(entry.en), value);
    else if (!strcmp(key, "scientific")) copyText(entry.scientific, sizeof(entry.scientific), value);
    else if (!strcmp(key, "matchScientific")) copyText(entry.matchScientific, sizeof(entry.matchScientific), value);
    else if (!strcmp(key, "authority")) copyText(entry.authority, sizeof(entry.authority), value);
    else if (!strcmp(key, "authorityYear")) copyText(entry.authorityYear, sizeof(entry.authorityYear), value);
    else if (!strcmp(key, "stickerCredit")) copyText(entry.stickerCredit, sizeof(entry.stickerCredit), value);
    else if (!strcmp(key, "sourceCredit")) copyText(entry.sourceCredit, sizeof(entry.sourceCredit), value);
}

bool parseMeta(FsFile& file, CacheEntry& entry, bool& formatOk, bool& mapOk,
               bool& scientificOk, bool& crcOk) {
    char line[256];
    s_lineOverflow = false;
    while (nextLine(file, line, sizeof(line))) {
        char* separator = strchr(line, '=');
        if (!separator) continue;
        *separator = 0;
        const char* key = line;
        const char* value = separator + 1;
        if (!strcmp(key, "formatVersion")) formatOk = !strcmp(value, "3");
        else if (!strcmp(key, "mapVersion")) {
            copyText(entry.mapVersion, sizeof(entry.mapVersion), value);
            mapOk = true;
        } else if (!strcmp(key, "speciesIndex")) {
            entry.speciesIndex = (int32_t)strtol(value, nullptr, 10);
        } else if (!strcmp(key, "stickerCrc")) {
            copyText(entry.stickerCrc, sizeof(entry.stickerCrc), value);
            crcOk = strlen(value) == 8;
        } else if (!strcmp(key, "scientific")) {
            scientificOk = true;
        }
        setMetaField(entry, key, value);
    }
    return !s_lineOverflow;
}

bool validatePair(const char* scientificName, const CacheEntry& entry) {
    char stickerPath[96];
    if (!makePath(stickerPath, sizeof(stickerPath), scientificName, "sticker.rgb565")) return false;
    uint32_t actualCrc = 0;
    if (!crc32File(stickerPath, CACHE_STICKER_BYTES, actualCrc)) return false;
    const uint32_t expectedCrc = (uint32_t)strtoul(entry.stickerCrc, nullptr, 16);
    return actualCrc == expectedCrc;
}

bool readMetaValue(const char* path, const char* wanted, char* output, size_t capacity) {
    if (!recoverWithBackup(path)) return false;
    FsFile file = s_sdfat.open(path, O_READ);
    if (!file) return false;
    bool found = false;
    while (!found && nextLine(file, s_readMetaLine, CACHE_DETAIL_PROFILE_MAX)) {
        char* separator = strchr(s_readMetaLine, '=');
        if (!separator) continue;
        *separator = 0;
        if (strcmp(s_readMetaLine, wanted)) continue;
        copyText(output, capacity, separator + 1);
        found = true;
    }
    file.close();
    return found;
}

uint16_t little16(const uint8_t* data) {
    return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

uint32_t little32(const uint8_t* data) {
    return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
           ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

uint32_t manifestUint(const char* path, const char* key) {
    char value[24];
    if (!readMetaValue(path, key, value, sizeof(value))) return 0;
    return (uint32_t)strtoul(value, nullptr, 10);
}

uint32_t manifestHex(const char* path, const char* key) {
    char value[24];
    if (!readMetaValue(path, key, value, sizeof(value))) return 0;
    return (uint32_t)strtoul(value, nullptr, 16);
}

bool manifestEquals(const char* path, const char* key, const char* expected) {
    char value[128];
    return readMetaValue(path, key, value, sizeof(value)) && !strcmp(value, expected);
}

bool validatePackageFile(const char* packagePath, const char* name,
                         const char* recipe, const char* key) {
    char filename[48];
    if (!readMetaValue(packagePath, key, filename, sizeof(filename)) ||
        strchr(filename, '/') || strstr(filename, "..")) return false;
    char sizeKey[40];
    char crcKey[40];
    snprintf(sizeKey, sizeof(sizeKey), "%sSize", key);
    snprintf(crcKey, sizeof(crcKey), "%sCrc", key);
    const uint32_t expectedSize = manifestUint(packagePath, sizeKey);
    char expectedCrcText[16];
    if (!readMetaValue(packagePath, crcKey, expectedCrcText, sizeof(expectedCrcText))) return false;
    char path[160];
    if (!makePackagePath(path, sizeof(path), name, recipe, filename)) return false;
    uint32_t actualCrc = 0;
    return crc32File(path, expectedSize, actualCrc) &&
           actualCrc == (uint32_t)strtoul(expectedCrcText, nullptr, 16);
}

bool validateCallFile(const char* callPath, const char* name, const char* recipe,
                      const char* recording, const char* key, bool staging) {
    char filename[48];
    if (!readMetaValue(callPath, key, filename, sizeof(filename)) ||
        strchr(filename, '/') || strstr(filename, "..")) return false;
    char sizeKey[40];
    char crcKey[40];
    snprintf(sizeKey, sizeof(sizeKey), "%sSize", key);
    snprintf(crcKey, sizeof(crcKey), "%sCrc", key);
    const uint32_t expectedSize = manifestUint(callPath, sizeKey);
    char expectedCrcText[16];
    if (!readMetaValue(callPath, crcKey, expectedCrcText, sizeof(expectedCrcText))) return false;
    char path[192];
    if (!makeCallPath(path, sizeof(path), name, recipe, recording, filename, staging)) return false;
    uint32_t actualCrc = 0;
    return crc32File(path, expectedSize, actualCrc) &&
           actualCrc == (uint32_t)strtoul(expectedCrcText, nullptr, 16);
}

bool validateWavFile(const char* path, uint32_t expectedFrames) {
    if (!recoverWithBackup(path)) return false;
    FsFile file = s_sdfat.open(path, O_READ);
    WavDataInfo info;
    const bool valid = file && wavPcmReadInfo(file, expectedFrames, info);
    file.close();
    return valid;
}

constexpr uint8_t ROUTE_ORIGIN = 1;
constexpr uint8_t ROUTE_STOPOVER = 2;
constexpr uint8_t ROUTE_TOWER = 3;
constexpr uint8_t ROUTE_DESTINATION = 4;

bool validateMapFile(const char* packagePath, const char* name, const char* recipe,
                     uint32_t expectedCount = 0) {
    char filename[48];
    if (!readMetaValue(packagePath, "map", filename, sizeof(filename))) return false;
    char path[160];
    if (!makePackagePath(path, sizeof(path), name, recipe, filename)) return false;
    if (!recoverWithBackup(path)) return false;
    FsFile file = s_sdfat.open(path, O_READ);
    uint8_t header[12];
    bool valid = file && file.read(header, sizeof(header)) == sizeof(header) &&
        !memcmp(header, "PRTE", 4) && little16(header + 4) == 1 &&
        little16(header + 6) == 0 && little32(header + 8) >= 3 && little32(header + 8) <= 7 &&
        file.fileSize() == sizeof(header) + little32(header + 8) * 8;
    const uint32_t count = valid ? little32(header + 8) : 0;
    if (expectedCount && count != expectedCount) valid = false;
    uint8_t towers = 0;
    for (uint32_t i = 0; valid && i < count; i++) {
        uint8_t point[8];
        if (file.read(point, sizeof(point)) != sizeof(point) ||
            little16(point) > 1000 || little16(point + 2) > 400 ||
            point[4] == 0 || point[5] > ROUTE_DESTINATION || little16(point + 6) != 0) {
            valid = false;
            break;
        }
        const uint8_t role = point[5];
        if (i == 0 && role != ROUTE_ORIGIN) valid = false;
        if (i + 1 == count && role != ROUTE_DESTINATION) valid = false;
        if (i > 0 && i + 1 < count && role != ROUTE_STOPOVER && role != ROUTE_TOWER) valid = false;
        if (role == ROUTE_TOWER) towers++;
    }
    file.close();
    return valid && towers == 1;
}

bool manifestScientificMatches(const char* manifestPath, const char* name) {
    char scientific[64];
    char matchScientific[64];
    if (!readMetaValue(manifestPath, "scientific", scientific, sizeof(scientific))) return false;
    if (!readMetaValue(manifestPath, "matchScientific", matchScientific, sizeof(matchScientific))) {
        snprintf(matchScientific, sizeof(matchScientific), "%s", scientific);
    }
    return scientificMatches(scientific, name) || scientificMatches(matchScientific, name);
}

bool validatePackageManifest(const char* packagePath, const char* name,
                             const char* recipe, const char* expectedMap) {
    if (!manifestEquals(packagePath, "formatVersion", "1") ||
        !manifestEquals(packagePath, "recipeVersion", recipe)) return false;
    if (expectedMap && !manifestEquals(packagePath, "mapVersion", expectedMap)) return false;
    if (!manifestScientificMatches(packagePath, name)) return false;
    const uint32_t frames = manifestUint(packagePath, "narrationFrames");
    if (!frames || frames > 45 * 22050) return false;
    if (manifestUint(packagePath, "sampleRate") != 22050 ||
        manifestUint(packagePath, "channels") < 1 || manifestUint(packagePath, "channels") > 2 ||
        manifestUint(packagePath, "bitsPerSample") != 16) return false;
    for (const char* key : {"sticker", "map", "narration"}) {
        if (!validatePackageFile(packagePath, name, recipe, key)) return false;
    }
    if (!validateMapFile(packagePath, name, recipe)) return false;
    char narrationPath[160];
    return makePackagePath(narrationPath, sizeof(narrationPath), name, recipe, "narration.wav") &&
           validateWavFile(narrationPath, frames);
}

bool makeCallDirectory(char* output, size_t capacity, const char* name,
                       const char* recipe, const char* directory) {
    const int written = snprintf(output, capacity, "/birds/%s/packages/%s/calls/%s",
                                 name, recipe, directory);
    return written > 0 && (size_t)written < capacity;
}

bool makeCallBackupDirectory(char* output, size_t capacity, const char* name,
                             const char* recipe, const char* recording) {
    const int written = snprintf(output, capacity, "/birds/%s/packages/%s/calls/.%s.bak",
                                 name, recipe, recording);
    return written > 0 && (size_t)written < capacity;
}

bool removeCallDirectory(const char* path) {
    for (const char* filename : {"call.wav", "call-visual.bin", "call.txt"}) {
        char child[192];
        const int written = snprintf(child, sizeof(child), "%s/%s", path, filename);
        if (written > 0 && (size_t)written < sizeof(child) && s_sdfat.exists(child)) {
            s_sdfat.remove(child);
        }
    }
    return !s_sdfat.exists(path) || s_sdfat.rmdir(path);
}

bool recoverCallDirectory(const char* name, const char* recipe, const char* recording) {
    char finalDirectory[160];
    char backupDirectory[160];
    if (!makeCallDirectory(finalDirectory, sizeof(finalDirectory), name, recipe, recording) ||
        !makeCallBackupDirectory(backupDirectory, sizeof(backupDirectory), name, recipe, recording)) {
        return false;
    }
    if (s_sdfat.exists(finalDirectory) || !s_sdfat.exists(backupDirectory)) return true;
    return s_sdfat.rename(backupDirectory, finalDirectory);
}

bool validateCallManifest(const char* callPath, const char* name, const char* recipe,
                          const char* recording, const char* expectedMap, bool staging) {
    if (!staging && !recoverCallDirectory(name, recipe, recording)) return false;
    if (!manifestEquals(callPath, "formatVersion", "1") ||
        !manifestEquals(callPath, "recipeVersion", recipe) ||
        !manifestEquals(callPath, "recordingVersion", recording)) return false;
    if (expectedMap && !manifestEquals(callPath, "mapVersion", expectedMap)) return false;
    if (!manifestScientificMatches(callPath, name)) return false;
    const uint32_t frames = manifestUint(callPath, "callFrames");
    if (frames < 22050 || frames > 4 * 22050) return false;
    if (manifestUint(callPath, "sampleRate") != 22050 ||
        manifestUint(callPath, "channels") != 2 ||
        manifestUint(callPath, "bitsPerSample") != 16) return false;
    for (const char* key : {"call", "visual"}) {
        if (!validateCallFile(callPath, name, recipe, recording, key, staging)) return false;
    }
    char callAudioPath[192];
    if (!makeCallPath(callAudioPath, sizeof(callAudioPath), name, recipe, recording,
                      "call.wav", staging) || !validateWavFile(callAudioPath, frames)) return false;
    char cosineText[24];
    char f0Text[24];
    if (!readMetaValue(callPath, "resynthesisCosine", cosineText, sizeof(cosineText)) ||
        !readMetaValue(callPath, "f0ErrorPercent", f0Text, sizeof(f0Text))) return false;
    const float cosine = strtof(cosineText, nullptr);
    const float f0Error = strtof(f0Text, nullptr);
    return isfinite(cosine) && isfinite(f0Error) && cosine >= 0.45f && fabsf(f0Error) <= 20.0f;
}

bool publishCallDirectory(const char* name, const char* recipe,
                          const char* recording, const char* expectedMap) {
    if (!recoverCallDirectory(name, recipe, recording)) return false;
    char stagingDirectory[160];
    char finalDirectory[160];
    char backupDirectory[160];
    char stagingCall[192];
    if (!makeCallDirectory(stagingDirectory, sizeof(stagingDirectory), name, recipe, ".staging") ||
        !makeCallDirectory(finalDirectory, sizeof(finalDirectory), name, recipe, recording) ||
        !makeCallBackupDirectory(backupDirectory, sizeof(backupDirectory), name, recipe, recording) ||
        !makeCallPath(stagingCall, sizeof(stagingCall), name, recipe, recording, "call.txt", true)) {
        return false;
    }
    if (s_sdfat.exists(stagingCall)) s_sdfat.remove(stagingCall);
    if (!s_sdfat.rename(s_partPath, stagingCall)) return false;
    if (s_sdfat.exists(backupDirectory) && !removeCallDirectory(backupDirectory)) return false;
    const bool hadFinal = s_sdfat.exists(finalDirectory);
    if (hadFinal && !s_sdfat.rename(finalDirectory, backupDirectory)) return false;
    if (!s_sdfat.rename(stagingDirectory, finalDirectory)) {
        if (hadFinal) s_sdfat.rename(backupDirectory, finalDirectory);
        return false;
    }
    char finalCall[192];
    const bool valid = makeCallPath(finalCall, sizeof(finalCall), name, recipe, recording,
                                    "call.txt", false) &&
                       validateCallManifest(finalCall, name, recipe, recording, expectedMap, false);
    if (!valid) {
        removeCallDirectory(finalDirectory);
        if (hadFinal) s_sdfat.rename(backupDirectory, finalDirectory);
        return false;
    }
    if (hadFinal) removeCallDirectory(backupDirectory);
    return true;
}

bool validateRootPointer(const char* pointerPath, const char* name,
                         const char* recipe, const char* expectedMap) {
    if (!manifestEquals(pointerPath, "formatVersion", "1") ||
        !manifestEquals(pointerPath, "recipeVersion", recipe)) return false;
    if (expectedMap && !manifestEquals(pointerPath, "mapVersion", expectedMap)) return false;
    if (!manifestScientificMatches(pointerPath, name)) return false;
    char recording[17];
    if (!readMetaValue(pointerPath, "recordingVersion", recording, sizeof(recording)) ||
        !validRecipeVersion(recording)) return false;
    char expectedPackage[64];
    snprintf(expectedPackage, sizeof(expectedPackage), "packages/%s/package.txt", recipe);
    if (!manifestEquals(pointerPath, "package", expectedPackage)) return false;
    char expectedCall[96];
    snprintf(expectedCall, sizeof(expectedCall), "packages/%s/calls/%s/call.txt", recipe, recording);
    if (!manifestEquals(pointerPath, "callPackage", expectedCall)) return false;
    char packagePath[160];
    if (!makePackagePath(packagePath, sizeof(packagePath), name, recipe, "package.txt")) return false;
    char callPath[192];
    if (!makeCallPath(callPath, sizeof(callPath), name, recipe, recording, "call.txt", false)) return false;
    FsFile package = s_sdfat.open(packagePath, O_READ);
    if (!package) return false;
    const uint32_t packageSize = package.fileSize();
    package.close();
    FsFile call = s_sdfat.open(callPath, O_READ);
    if (!call) return false;
    const uint32_t callSize = call.fileSize();
    call.close();
    uint32_t actualCrc = 0;
    char expectedText[16];
    if (!readMetaValue(pointerPath, "packageCrc", expectedText, sizeof(expectedText)) ||
        !crc32File(packagePath, packageSize, actualCrc) ||
        actualCrc != (uint32_t)strtoul(expectedText, nullptr, 16)) return false;
    if (!readMetaValue(pointerPath, "callPackageCrc", expectedText, sizeof(expectedText)) ||
        !crc32File(callPath, callSize, actualCrc) ||
        actualCrc != (uint32_t)strtoul(expectedText, nullptr, 16)) return false;
    if (!validatePackageManifest(packagePath, name, recipe, expectedMap) ||
        !validateCallManifest(callPath, name, recipe, recording, expectedMap, false)) return false;
    return manifestUint(pointerPath, "audioFrames") == manifestUint(packagePath, "narrationFrames") &&
           manifestUint(pointerPath, "narrationFrames") == manifestUint(packagePath, "narrationFrames") &&
           manifestUint(pointerPath, "callFrames") == manifestUint(callPath, "callFrames");
}

bool validConservationStatus(const char* status) {
    return status && (!strcmp(status, "CR") || !strcmp(status, "EN") || !strcmp(status, "VU") ||
                      !strcmp(status, "NT") || !strcmp(status, "LC") ||
                      !strcmp(status, "DD") || !strcmp(status, "NE"));
}

bool validateMonthlyFile(const char* path, uint32_t expectedCount) {
    FsFile file = s_sdfat.open(path, O_READ);
    uint8_t data[CACHE_DETAIL_MONTHLY_BYTES];
    const bool valid = file && file.fileSize() == sizeof(data) && file.read(data, sizeof(data)) == sizeof(data) &&
        !memcmp(data, "PM12", 4) && little16(data + 4) == 1 && little16(data + 6) == 0;
    uint32_t total = 0;
    if (valid) {
        for (uint8_t i = 0; i < 12; i++) total += little32(data + 8 + i * 4);
    }
    file.close();
    return valid && total > 0 && (!expectedCount || total == expectedCount);
}

bool validateProfileFile(const char* path) {
    char status[4];
    if (!readMetaValue(path, "status", status, sizeof(status)) || !validConservationStatus(status)) return false;
    for (const char* key : {"slogan", "bodyText", "diet", "habitat", "identification",
                            "months", "places", "origin", "destination", "tower",
                            "migrationWindow", "distanceText", "seasonalStatus", "movement", "narration"}) {
        char value[1024];
        if (!readMetaValue(path, key, value, sizeof(value)) || !value[0]) return false;
        if (!strcmp(key, "movement") && strcmp(value, "migrant") && strcmp(value, "resident")) return false;
    }
    char basis[256];
    return readMetaValue(path, "recordBasis", basis, sizeof(basis)) &&
           strstr(basis, "AI参考，非观测轨迹");
}

bool validateVideoResource(const char* path) {
    FsFile file = s_sdfat.open(path, O_READ);
    uint8_t header[20];
    bool valid = file && file.fileSize() > sizeof(header) && file.read(header, sizeof(header)) == sizeof(header) &&
        !memcmp(header, "PV12", 4) &&
        (little16(header + 6) != 480 && little16(header + 6) != 320) == false &&
        (little16(header + 8) != 480 && little16(header + 8) != 320) == false &&
        little16(header + 10) > 0 && little16(header + 10) <= 30 &&
        little32(header + 12) > 0;
    if (valid) {
        const uint16_t version = little16(header + 4);
        const uint32_t audioOffset = little32(header + 16);
        valid = version == 1 ? audioOffset == 0
            : version == 2 && audioOffset > sizeof(header) && audioOffset < file.fileSize() &&
                (file.fileSize() - audioOffset) % 4 == 0;
    }
    file.close();
    return valid;
}

bool validateWavResource(const char* path) {
    FsFile file = s_sdfat.open(path, O_READ);
    WavDataInfo info;
    const bool valid = file && wavPcmReadInfo(file, 0, info);
    file.close();
    return valid;
}

bool validateV12Package(const char* packagePath, const char* name,
                        const char* recipe, const char* expectedMap) {
    if (!manifestEquals(packagePath, "formatVersion", "2") ||
        !manifestEquals(packagePath, "recipeVersion", recipe)) return false;
    if (expectedMap && !manifestEquals(packagePath, "mapVersion", expectedMap)) return false;
    if (!manifestScientificMatches(packagePath, name) ||
        !manifestEquals(packagePath, "structureVersion", "migration-tower-1") ||
        !manifestEquals(packagePath, "dataSource", "MiniCPM5-15B-A2.5B")) return false;
    const uint32_t records = manifestUint(packagePath, "recordCount");
    if (!records) return false;
    const uint32_t frames = manifestUint(packagePath, "narrationFrames");
    if (!frames || frames > 45 * 22050) return false;
    if (manifestUint(packagePath, "sampleRate") != 22050 ||
        manifestUint(packagePath, "channels") < 1 || manifestUint(packagePath, "channels") > 2 ||
        manifestUint(packagePath, "bitsPerSample") != 16) return false;
    for (const char* key : {"sticker", "map", "profile", "narration"}) {
        if (!validatePackageFile(packagePath, name, recipe, key)) return false;
    }
    if (!validateMapFile(packagePath, name, recipe, records)) return false;
    char profilePath[160];
    char narrationPath[160];
    return makePackagePath(profilePath, sizeof(profilePath), name, recipe, "profile.txt") &&
           makePackagePath(narrationPath, sizeof(narrationPath), name, recipe, "narration.wav") &&
           validateProfileFile(profilePath) && validateWavFile(narrationPath, frames);
}

bool validateV12RootPointer(const char* pointerPath, const char* name,
                            const char* recipe, const char* expectedMap) {
    if (!manifestEquals(pointerPath, "formatVersion", "2") ||
        !manifestEquals(pointerPath, "recipeVersion", recipe)) return false;
    if (expectedMap && !manifestEquals(pointerPath, "mapVersion", expectedMap)) return false;
    if (!manifestScientificMatches(pointerPath, name)) return false;
    char expectedPackage[64];
    snprintf(expectedPackage, sizeof(expectedPackage), "packages/%s/package.txt", recipe);
    if (!manifestEquals(pointerPath, "package", expectedPackage)) return false;
    char packagePath[160];
    if (!makePackagePath(packagePath, sizeof(packagePath), name, recipe, "package.txt")) return false;
    FsFile package = s_sdfat.open(packagePath, O_READ);
    if (!package) return false;
    const uint32_t packageSize = package.fileSize();
    package.close();
    uint32_t actualCrc = 0;
    char expectedText[16];
    if (!readMetaValue(pointerPath, "packageCrc", expectedText, sizeof(expectedText)) ||
        !crc32File(packagePath, packageSize, actualCrc) ||
        actualCrc != (uint32_t)strtoul(expectedText, nullptr, 16)) return false;
    if (!validateV12Package(packagePath, name, recipe, expectedMap)) return false;
    return manifestUint(pointerPath, "recordCount") == manifestUint(packagePath, "recordCount") &&
           manifestUint(pointerPath, "narrationFrames") == manifestUint(packagePath, "narrationFrames");
}

void removePart() {
    if (s_writerActive) {
        s_writer.close();
        if (s_partPath[0]) s_sdfat.remove(s_partPath);
    }
    s_writerActive = false;
}
}

void cacheSetProgressCallback(CacheProgressCallback callback) {
    s_progressCallback = callback;
}

void cacheInit() {
    if (!s_sdMutex) s_sdMutex = xSemaphoreCreateMutex();
}

void sdLock() {
    cacheInit();
    if (s_sdMutex) xSemaphoreTake(s_sdMutex, portMAX_DELAY);
}

void sdUnlock() {
    if (s_sdMutex) xSemaphoreGive(s_sdMutex);
}

CacheStatus cacheLookup(const char* scientificName, const char* mapVersion, CacheEntry& entry) {
    char safeName[48];
    if (!scientificPathName(scientificName, safeName, sizeof(safeName))) return CACHE_CORRUPT;
    if (s_lookupMemoValid && scientificName && mapVersion &&
        !strcmp(s_lookupMemoName, safeName) && !strcmp(s_lookupMemoMap, mapVersion)) {
        entry = s_lookupMemoEntry;
        return CACHE_HIT;
    }
    TimingGuard timing{"cacheLookup"};
    SdGuard guard;
    memset(&entry, 0, sizeof(entry));
    entry.speciesIndex = -1;
    copyText(entry.zh, sizeof(entry.zh), nullptr);
    copyText(entry.en, sizeof(entry.en), nullptr);
    copyText(entry.scientific, sizeof(entry.scientific), nullptr);
    copyText(entry.authority, sizeof(entry.authority), nullptr);
    copyText(entry.authorityYear, sizeof(entry.authorityYear), nullptr);
    copyText(entry.length, sizeof(entry.length), nullptr);
    copyText(entry.mass, sizeof(entry.mass), nullptr);
    copyText(entry.months, sizeof(entry.months), nullptr);
    copyText(entry.places, sizeof(entry.places), nullptr);
    copyText(entry.recordCutoff, sizeof(entry.recordCutoff), nullptr);
    copyText(entry.recordBasis, sizeof(entry.recordBasis), nullptr);
    copyText(entry.stickerCredit, sizeof(entry.stickerCredit), nullptr);
    copyText(entry.dataCredit, sizeof(entry.dataCredit), nullptr);
    copyText(entry.sourceCredit, sizeof(entry.sourceCredit), nullptr);
    copyText(entry.stickerCrc, sizeof(entry.stickerCrc), nullptr);
    copyText(entry.mapVersion, sizeof(entry.mapVersion), mapVersion);
    if (!mapVersion || !*mapVersion) return CACHE_CORRUPT;
    if (!s_sdfat.card()) return CACHE_SD_ERROR;

    char metaPath[96];
    char stickerPath[96];
    if (!makePath(metaPath, sizeof(metaPath), safeName, "meta.txt") ||
        !makePath(stickerPath, sizeof(stickerPath), safeName, "sticker.rgb565")) {
        return CACHE_CORRUPT;
    }
    if (!recoverWithBackup(metaPath) || !recoverWithBackup(stickerPath)) return CACHE_SD_ERROR;
    if (!s_sdfat.exists(metaPath) || !s_sdfat.exists(stickerPath)) return CACHE_MISS;
    FsFile meta = s_sdfat.open(metaPath, O_READ);
    if (!meta || meta.fileSize() == 0 || meta.fileSize() > CACHE_META_MAX) {
        meta.close();
        return CACHE_SD_ERROR;
    }
    bool formatOk = false;
    bool mapOk = false;
    bool scientificOk = false;
    bool crcOk = false;
    const bool parsed = parseMeta(meta, entry, formatOk, mapOk, scientificOk, crcOk);
    meta.close();
    if (!parsed || !formatOk || !mapOk || !scientificOk || !crcOk) return CACHE_CORRUPT;
    if (strcmp(entry.mapVersion, mapVersion)) return CACHE_STALE;
    const char* matchName = entry.matchScientific[0] ? entry.matchScientific : entry.scientific;
    if (!scientificMatches(entry.scientific, scientificName) &&
        !scientificMatches(matchName, scientificName)) return CACHE_CORRUPT;
    if (!entry.zh[0] || !strcmp(entry.zh, "暂无资料") ||
        !entry.scientific[0] || !strcmp(entry.scientific, "暂无资料") ||
        !entry.authority[0] || !strcmp(entry.authority, "暂无资料") ||
        !entry.authorityYear[0] || !strcmp(entry.authorityYear, "暂无资料") ||
        entry.speciesIndex < -1) return CACHE_CORRUPT;
    if (!validatePair(safeName, entry)) return CACHE_CORRUPT;
    entry.hasSticker = true;
    s_lookupMemoEntry = entry;
    snprintf(s_lookupMemoName, sizeof(s_lookupMemoName), "%s", safeName);
    snprintf(s_lookupMemoMap, sizeof(s_lookupMemoMap), "%s", mapVersion);
    s_lookupMemoValid = true;
    return CACHE_HIT;
}

CacheStatus cacheLookupDetail(const char* scientificName, const char* mapVersion,
                              const char* recipeVersion, DetailCacheEntry& entry) {
    char safeName[48];
    if (!scientificPathName(scientificName, safeName, sizeof(safeName))) return CACHE_CORRUPT;
    if (s_detailMemoValid && scientificName && mapVersion && recipeVersion &&
        !strcmp(s_detailMemoName, safeName) && !strcmp(s_detailMemoMap, mapVersion) &&
        !strcmp(s_detailMemoRecipe, recipeVersion)) {
        entry = s_detailMemoEntry;
        return CACHE_HIT;
    }
    TimingGuard timing{"cacheLookupDetail"};
    SdGuard guard;
    memset(&entry, 0, sizeof(entry));
    if (!mapVersion || !*mapVersion || !validRecipeVersion(recipeVersion)) return CACHE_CORRUPT;
    if (!s_sdfat.card()) return CACHE_SD_ERROR;
    char pointerPath[96];
    if (!makePath(pointerPath, sizeof(pointerPath), safeName, "detail.txt")) return CACHE_CORRUPT;
    if (!recoverWithBackup(pointerPath)) return CACHE_SD_ERROR;
    if (!s_sdfat.exists(pointerPath)) return CACHE_MISS;
    char storedMap[65];
    if (!readMetaValue(pointerPath, "mapVersion", storedMap, sizeof(storedMap))) return CACHE_CORRUPT;
    if (strcmp(storedMap, mapVersion)) return CACHE_STALE;
    char storedRecipe[17];
    if (!readMetaValue(pointerPath, "recipeVersion", storedRecipe, sizeof(storedRecipe))) {
        return CACHE_CORRUPT;
    }
    if (strcmp(storedRecipe, recipeVersion)) return CACHE_STALE;
    char format[4];
    if (!readMetaValue(pointerPath, "formatVersion", format, sizeof(format))) return CACHE_CORRUPT;
    if (!strcmp(format, "2")) {
        if (!validateV12RootPointer(pointerPath, safeName, recipeVersion, mapVersion)) return CACHE_CORRUPT;
    } else if (!validateRootPointer(pointerPath, safeName, recipeVersion, mapVersion)) {
        return CACHE_CORRUPT;
    }
    snprintf(entry.directory, sizeof(entry.directory), "/birds/%s/packages/%s", safeName, recipeVersion);
    snprintf(entry.recipeVersion, sizeof(entry.recipeVersion), "%s", recipeVersion);
    if (!strcmp(format, "2")) {
        entry.recordingVersion[0] = 0;
    } else if (!readMetaValue(pointerPath, "recordingVersion", entry.recordingVersion,
                              sizeof(entry.recordingVersion))) {
        return CACHE_CORRUPT;
    }
    entry.audioFrames = manifestUint(pointerPath, "audioFrames");
    entry.narrationFrames = manifestUint(pointerPath, "narrationFrames");
    entry.callFrames = manifestUint(pointerPath, "callFrames");
    entry.worldCrc = manifestHex(pointerPath, "worldCrc");
    entry.durationMs = entry.narrationFrames * 1000 / 22050;
    s_detailMemoEntry = entry;
    snprintf(s_detailMemoName, sizeof(s_detailMemoName), "%s", safeName);
    snprintf(s_detailMemoMap, sizeof(s_detailMemoMap), "%s", mapVersion);
    snprintf(s_detailMemoRecipe, sizeof(s_detailMemoRecipe), "%s", recipeVersion);
    s_detailMemoValid = true;
    return CACHE_HIT;
}

CacheStatus cacheLookupCall(const char* scientificName, const char* mapVersion,
                            const char* recordingVersion, DetailCacheEntry& entry) {
    SdGuard guard;
    memset(&entry, 0, sizeof(entry));
    if (!mapVersion || !*mapVersion || !validRecipeVersion(recordingVersion)) return CACHE_CORRUPT;
    char safeName[48];
    if (!scientificPathName(scientificName, safeName, sizeof(safeName))) return CACHE_CORRUPT;
    if (!s_sdfat.card()) return CACHE_SD_ERROR;
    char pointerPath[96];
    if (!makePath(pointerPath, sizeof(pointerPath), safeName, "detail.txt")) return CACHE_CORRUPT;
    if (!recoverWithBackup(pointerPath)) return CACHE_SD_ERROR;
    if (!s_sdfat.exists(pointerPath)) return CACHE_MISS;
    char storedMap[65];
    if (!readMetaValue(pointerPath, "mapVersion", storedMap, sizeof(storedMap))) return CACHE_CORRUPT;
    if (strcmp(storedMap, mapVersion)) return CACHE_STALE;
    char storedRecording[17];
    if (!readMetaValue(pointerPath, "recordingVersion", storedRecording, sizeof(storedRecording))) {
        return CACHE_CORRUPT;
    }
    if (strcmp(storedRecording, recordingVersion)) return CACHE_STALE;
    if (!readMetaValue(pointerPath, "recipeVersion", entry.recipeVersion,
                       sizeof(entry.recipeVersion))) return CACHE_CORRUPT;
    if (!validateRootPointer(pointerPath, safeName, entry.recipeVersion, mapVersion)) return CACHE_CORRUPT;
    snprintf(entry.directory, sizeof(entry.directory), "/birds/%s/packages/%s", safeName, entry.recipeVersion);
    snprintf(entry.recordingVersion, sizeof(entry.recordingVersion), "%s", recordingVersion);
    entry.audioFrames = manifestUint(pointerPath, "audioFrames");
    entry.narrationFrames = manifestUint(pointerPath, "narrationFrames");
    entry.callFrames = manifestUint(pointerPath, "callFrames");
    entry.worldCrc = manifestHex(pointerPath, "worldCrc");
    entry.durationMs = entry.narrationFrames * 1000 / 22050;
    return CACHE_HIT;
}

CacheStatus cacheLookupWorld(uint32_t expectedCrc) {
    if (s_worldMemoValid && s_worldMemoCrc == expectedCrc) return CACHE_HIT;
    TimingGuard timing{"cacheLookupWorld"};
    SdGuard guard;
    char path[32];
    if (!makeWorldPath(path, sizeof(path), false)) return CACHE_CORRUPT;
    if (!s_sdfat.card()) return CACHE_SD_ERROR;
    if (!recoverWithBackup(path)) return CACHE_SD_ERROR;
    if (!s_sdfat.exists(path)) return CACHE_MISS;
    uint32_t actualCrc = 0;
    if (!crc32File(path, CACHE_WORLD_BYTES, actualCrc) || actualCrc != expectedCrc) return CACHE_STALE;
    s_worldMemoCrc = expectedCrc;
    s_worldMemoValid = true;
    return CACHE_HIT;
}

CacheStatus cacheLookupMedia(uint8_t kind, uint32_t expectedCrc) {
    TimingGuard timing{"cacheLookupMedia"};
    SdGuard guard;
    char path[48];
    if (!makeMediaPath(path, sizeof(path), kind, false)) return CACHE_CORRUPT;
    if (!s_sdfat.card()) return CACHE_SD_ERROR;
    if (!recoverWithBackup(path)) return CACHE_SD_ERROR;
    if (!s_sdfat.exists(path)) return CACHE_MISS;
    FsFile file = s_sdfat.open(path, O_READ);
    if (!file) return CACHE_SD_ERROR;
    const uint32_t size = file.fileSize();
    file.close();
    uint32_t actualCrc = 0;
    return crc32File(path, size, actualCrc) && actualCrc == expectedCrc
        ? CACHE_HIT : CACHE_STALE;
}

bool cacheReadSticker(const char* scientificName, uint16_t* output, size_t pixels) {
    SdGuard guard;
    if (!output || pixels != CACHE_STICKER_BYTES / sizeof(uint16_t)) return false;
    char safeName[48];
    if (!scientificPathName(scientificName, safeName, sizeof(safeName))) return false;
    char path[96];
    if (!makePath(path, sizeof(path), safeName, "sticker.rgb565")) return false;
    if (!recoverWithBackup(path)) return false;
    FsFile file = s_sdfat.open(path, O_READ);
    if (!file || file.fileSize() != CACHE_STICKER_BYTES) {
        file.close();
        return false;
    }
    uint8_t* destination = (uint8_t*)output;
    size_t remaining = CACHE_STICKER_BYTES;
    while (remaining) {
        const size_t wanted = remaining > 16384 ? 16384 : remaining;
        const int actual = file.read(destination, wanted);
        if (actual <= 0 || (size_t)actual != wanted) {
            file.close();
            return false;
        }
        destination += actual;
        remaining -= actual;
    }
    file.close();
    return true;
}

bool cacheWriterBegin(uint8_t kind, const char* scientificName, const char* recipeVersion,
                      uint32_t size, uint32_t crc) {
    SdGuard guard;
    invalidateLookupMemos();
    removePart();
    const bool detail = detailKind(kind);
    const char* part = filenameFor(kind, true);
    const char* final = filenameFor(kind, false);
    if (!part || !final || !validScientific(scientificName) || !s_sdfat.card()) return false;
    if ((detail && !validRecipeVersion(recipeVersion)) || (!detail && recipeVersion)) return false;
    if ((kind == CACHE_FILE_STICKER && size != CACHE_STICKER_BYTES) ||
        (kind == CACHE_FILE_DETAIL_STICKER && size != CACHE_STICKER_BYTES) ||
        (kind == CACHE_FILE_WORLD && size != CACHE_WORLD_BYTES) ||
        (kind == CACHE_FILE_MAP && (size == 0 || size > CACHE_DETAIL_MAP_MAX)) ||
        (kind == CACHE_FILE_META && (size == 0 || size > CACHE_META_MAX)) ||
        ((kind == CACHE_FILE_NARRATION || kind == CACHE_FILE_CALL) &&
         (size <= 44 || size > CACHE_DETAIL_AUDIO_MAX)) ||
        (kind == CACHE_FILE_VISUAL && size != CACHE_DETAIL_VISUAL_BYTES) ||
        (kind == CACHE_FILE_MONTHLY && size != CACHE_DETAIL_MONTHLY_BYTES) ||
        (kind == CACHE_FILE_PROFILE && (size == 0 || size > CACHE_DETAIL_PROFILE_MAX)) ||
        ((kind == CACHE_FILE_SCAN_VIDEO || kind == CACHE_FILE_INFER_VIDEO || kind == CACHE_FILE_CLICK_SOUND || kind == CACHE_FILE_TOWER_TRANSITION) &&
         (size == 0 || size > CACHE_MEDIA_MAX)) ||
        ((kind == CACHE_FILE_PACKAGE || kind == CACHE_FILE_DETAIL || kind == CACHE_FILE_CALL_PACKAGE) &&
         (size == 0 || size > CACHE_DETAIL_MANIFEST_MAX))) return false;
    if (kind == CACHE_FILE_WORLD) {
        if (!makeWorldPath(s_partPath, sizeof(s_partPath), true) ||
            !makeWorldPath(s_finalPath, sizeof(s_finalPath), false)) return false;
    } else if (kind == CACHE_FILE_SCAN_VIDEO || kind == CACHE_FILE_INFER_VIDEO || kind == CACHE_FILE_CLICK_SOUND || kind == CACHE_FILE_TOWER_TRANSITION) {
        if (!makeMediaPath(s_partPath, sizeof(s_partPath), kind, true) ||
            !makeMediaPath(s_finalPath, sizeof(s_finalPath), kind, false)) return false;
    } else if (kind == CACHE_FILE_CALL || kind == CACHE_FILE_VISUAL || kind == CACHE_FILE_CALL_PACKAGE) {
        if (!makeCallPath(s_partPath, sizeof(s_partPath), scientificName, recipeVersion,
                          nullptr, part, true) ||
            !makeCallPath(s_finalPath, sizeof(s_finalPath), scientificName, recipeVersion,
                          nullptr, final, true)) return false;
    } else if (detail && kind != CACHE_FILE_DETAIL) {
        if (!makePackagePath(s_partPath, sizeof(s_partPath), scientificName, recipeVersion, part) ||
            !makePackagePath(s_finalPath, sizeof(s_finalPath), scientificName, recipeVersion, final)) {
            return false;
        }
    } else if (!makePath(s_partPath, sizeof(s_partPath), scientificName, part) ||
               !makePath(s_finalPath, sizeof(s_finalPath), scientificName, final)) {
        return false;
    }
    if (!s_sdfat.exists("/birds") && !s_sdfat.mkdir("/birds")) return false;
    if ((kind == CACHE_FILE_SCAN_VIDEO || kind == CACHE_FILE_INFER_VIDEO || kind == CACHE_FILE_CLICK_SOUND || kind == CACHE_FILE_TOWER_TRANSITION) &&
        !s_sdfat.exists("/media") && !s_sdfat.mkdir("/media")) return false;
    char directory[160];
    if (snprintf(directory, sizeof(directory), "/birds/%s", scientificName) >= (int)sizeof(directory)) return false;
    if (!s_sdfat.exists(directory) && !s_sdfat.mkdir(directory)) return false;
    if (detail && kind != CACHE_FILE_DETAIL && kind != CACHE_FILE_WORLD) {
        if (snprintf(directory, sizeof(directory), "/birds/%s/packages", scientificName) >= (int)sizeof(directory)) return false;
        if (!s_sdfat.exists(directory)) s_sdfat.mkdir(directory);
        if (snprintf(directory, sizeof(directory), "/birds/%s/packages/%s", scientificName, recipeVersion) >= (int)sizeof(directory)) return false;
        if (!s_sdfat.exists(directory)) s_sdfat.mkdir(directory);
    }
    if (kind == CACHE_FILE_CALL || kind == CACHE_FILE_VISUAL || kind == CACHE_FILE_CALL_PACKAGE) {
        if (snprintf(directory, sizeof(directory), "/birds/%s/packages/%s/calls", scientificName, recipeVersion) >= (int)sizeof(directory)) return false;
        if (!s_sdfat.exists(directory)) s_sdfat.mkdir(directory);
        if (snprintf(directory, sizeof(directory), "/birds/%s/packages/%s/calls/.staging", scientificName, recipeVersion) >= (int)sizeof(directory)) return false;
        if (!s_sdfat.exists(directory)) s_sdfat.mkdir(directory);
    }
    s_writer = s_sdfat.open(s_partPath, O_WRITE | O_CREAT | O_TRUNC);
    if (!s_writer) {
        s_partPath[0] = 0;
        s_finalPath[0] = 0;
        return false;
    }
    s_writerActive = true;
    s_writerKind = kind;
    copyText(s_writerName, sizeof(s_writerName), scientificName);
    snprintf(s_writerRecipe, sizeof(s_writerRecipe), "%s", detail ? recipeVersion : "");
    s_writerSize = size;
    s_writerCrc = 0;
    s_writerExpectedCrc = crc;
    s_writerReceived = 0;
    return true;
}

bool cacheWriterWrite(const uint8_t* data, size_t length) {
    SdGuard guard;
    if (!s_writerActive || !data || length == 0 || s_writerReceived + length > s_writerSize) return false;
    if (s_writer.write(data, length) != length) return false;
    s_writerReceived += length;
    s_writerCrc = crc32Update(s_writerCrc, data, length);
    return true;
}

bool cacheWriterFinish() {
    SdGuard guard;
    if (!s_writerActive || s_writerReceived != s_writerSize) {
        removePart();
        return false;
    }
    s_writer.sync();
    s_writer.close();
    uint32_t actualCrc = 0;
    bool ok = crc32File(s_partPath, s_writerSize, actualCrc) && actualCrc == s_writerExpectedCrc;
    if (ok && s_writerKind == CACHE_FILE_META) {
        char expectedStickerCrc[9];
        if (!readMetaValue(s_partPath, "stickerCrc", expectedStickerCrc, sizeof(expectedStickerCrc))) {
            ok = false;
        } else {
            char stickerPath[96];
            makePath(stickerPath, sizeof(stickerPath), s_writerName, "sticker.rgb565");
            uint32_t stickerCrc = 0;
            ok = crc32File(stickerPath, CACHE_STICKER_BYTES, stickerCrc) &&
                 stickerCrc == (uint32_t)strtoul(expectedStickerCrc, nullptr, 16);
        }
    }
    if (ok && s_writerKind == CACHE_FILE_PACKAGE) {
        char mapVersion[65];
        const bool v2 = manifestEquals(s_partPath, "formatVersion", "2");
        ok = readMetaValue(s_partPath, "mapVersion", mapVersion, sizeof(mapVersion)) &&
            (v2 ? validateV12Package(s_partPath, s_writerName, s_writerRecipe, mapVersion)
                : validatePackageManifest(s_partPath, s_writerName, s_writerRecipe, mapVersion));
    }
    if (ok && s_writerKind == CACHE_FILE_CALL_PACKAGE) {
        char recordingVersion[17];
        char mapVersion[65];
        ok = readMetaValue(s_partPath, "recordingVersion", recordingVersion, sizeof(recordingVersion)) &&
             readMetaValue(s_partPath, "mapVersion", mapVersion, sizeof(mapVersion)) &&
             validateCallManifest(s_partPath, s_writerName, s_writerRecipe,
                                  recordingVersion, mapVersion, true);
        if (ok) ok = publishCallDirectory(s_writerName, s_writerRecipe, recordingVersion, mapVersion);
        if (!ok) s_sdfat.remove(s_partPath);
        s_writerActive = false;
        return ok;
    }
    if (ok && s_writerKind == CACHE_FILE_DETAIL) {
        char mapVersion[65];
        const bool v2 = manifestEquals(s_partPath, "formatVersion", "2");
        ok = readMetaValue(s_partPath, "mapVersion", mapVersion, sizeof(mapVersion)) &&
            (v2 ? validateV12RootPointer(s_partPath, s_writerName, s_writerRecipe, mapVersion)
                : validateRootPointer(s_partPath, s_writerName, s_writerRecipe, mapVersion));
    }
    if (ok && s_writerKind == CACHE_FILE_MONTHLY) ok = validateMonthlyFile(s_partPath, 0);
    if (ok && s_writerKind == CACHE_FILE_PROFILE) ok = validateProfileFile(s_partPath);
    if (ok && (s_writerKind == CACHE_FILE_SCAN_VIDEO || s_writerKind == CACHE_FILE_INFER_VIDEO)) {
        ok = validateVideoResource(s_partPath);
    }
    if (ok && (s_writerKind == CACHE_FILE_CLICK_SOUND || s_writerKind == CACHE_FILE_TOWER_TRANSITION)) {
        ok = validateWavResource(s_partPath);
    }
    if (ok) ok = replaceWithBackup();
    if (!ok) s_sdfat.remove(s_partPath);
    s_writerActive = false;
    return ok;
}

void cacheWriterAbort() {
    SdGuard guard;
    removePart();
}

bool cacheWriterActive() {
    return s_writerActive;
}
