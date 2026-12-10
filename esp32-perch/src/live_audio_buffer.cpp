#include "live_audio_buffer.h"

#include <esp_heap_caps.h>
#include <stdio.h>
#include <string.h>

#include "crc32.h"

namespace {
uint8_t* s_audio = nullptr;
char s_session[17] = {0};
volatile size_t s_writeOffset = 0;
volatile size_t s_readOffset = 0;
uint16_t s_expectedSequence = 0;
uint32_t s_crc = 0;
uint32_t s_frames = 0;
bool s_complete = false;
bool s_failed = false;
bool s_underrun = false;

bool validSession(const char* session) {
    if (!session) return false;
    for (size_t index = 0; index < 16; index++) {
        const char value = session[index];
        if (!((value >= '0' && value <= '9') || (value >= 'a' && value <= 'f'))) return false;
    }
    return session[16] == 0;
}
}

bool liveAudioBegin(const char* session) {
    liveAudioReset();
    if (!validSession(session)) return false;
    if (!s_audio) s_audio = (uint8_t*)heap_caps_malloc(LIVE_AUDIO_MAX_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_audio) {
        s_failed = true;
        return false;
    }
    snprintf(s_session, sizeof(s_session), "%s", session);
    return true;
}

bool liveAudioWrite(uint16_t sequence, const uint8_t* data, size_t length) {
    if (s_failed || s_complete || !data || !length || (length & 1) ||
        sequence != s_expectedSequence || s_writeOffset + length > LIVE_AUDIO_MAX_BYTES) {
        s_failed = true;
        return false;
    }
    memcpy(s_audio + s_writeOffset, data, length);
    s_crc = crc32Update(s_crc, data, length);
    __sync_synchronize();
    s_writeOffset += length;
    s_expectedSequence++;
    return true;
}

bool liveAudioEnd(uint16_t sequence, uint32_t size, uint32_t frames, uint32_t crc) {
    if (s_failed || sequence != s_expectedSequence || !size || (size & 1) ||
        size != s_writeOffset || frames != size / 2 || crc != s_crc) {
        s_failed = true;
        return false;
    }
    s_frames = frames;
    __sync_synchronize();
    s_complete = true;
    return true;
}

void liveAudioAbort() {
    s_failed = true;
    s_complete = false;
}

void liveAudioReset() {
    memset(s_session, 0, sizeof(s_session));
    s_writeOffset = 0;
    s_readOffset = 0;
    s_expectedSequence = 0;
    s_crc = 0;
    s_frames = 0;
    s_complete = false;
    s_failed = false;
    s_underrun = false;
}

bool liveAudioReady() {
    return !s_failed && (s_complete || s_writeOffset >= LIVE_AUDIO_PREBUFFER_BYTES);
}

bool liveAudioComplete() {
    return s_complete && !s_failed;
}

bool liveAudioFailed() {
    return s_failed;
}

bool liveAudioUnderrun() {
    return s_underrun && !s_complete && !s_failed;
}

size_t liveAudioRead(uint8_t* destination, size_t bytes) {
    if (s_failed || !destination || !bytes || (bytes & 3)) return 0;
    __sync_synchronize();
    const size_t writeOffset = s_writeOffset;
    const size_t available = writeOffset - s_readOffset;
    const size_t monoWanted = bytes / 2;
    const size_t monoRead = available < monoWanted ? available : monoWanted;
    int16_t* output = (int16_t*)destination;
    for (size_t index = 0; index < monoRead / 2; index++) {
        const int16_t sample = (int16_t)((uint16_t)s_audio[s_readOffset + index * 2] |
                                        ((uint16_t)s_audio[s_readOffset + index * 2 + 1] << 8));
        output[index * 2] = sample;
        output[index * 2 + 1] = sample;
    }
    s_readOffset += monoRead;
    size_t result = monoRead * 2;
    if (result < bytes && !s_complete) {
        memset(destination + result, 0, bytes - result);
        result = bytes;
        s_underrun = true;
    }
    return result;
}

bool liveAudioRewind() {
    if (!liveAudioComplete()) return false;
    __sync_synchronize();
    s_readOffset = 0;
    s_underrun = false;
    return true;
}

uint32_t liveAudioFrames() {
    return s_complete ? s_frames : s_writeOffset / 2;
}

uint32_t liveAudioWrittenBytes() {
    return s_writeOffset;
}

uint16_t liveAudioExpectedSequence() {
    return s_expectedSequence;
}

const char* liveAudioSession() {
    return s_session;
}
