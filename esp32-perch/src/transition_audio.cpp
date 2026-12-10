#include "transition_audio.h"

#include <Arduino.h>
#include <SdFat.h>
#include <esp_heap_caps.h>
#include <string.h>

#include "audio.h"
#include "bird_cache.h"
#include "birdnet_link.h"
#include "wav_pcm.h"

extern SdFs s_sdfat;

namespace {
uint8_t* s_pcm = nullptr;
size_t s_pcmBytes = 0;
size_t s_position = 0;
bool s_active = false;

size_t readTransition(void*, uint8_t* destination, size_t bytes) {
    if (!s_pcm || !bytes || s_position >= s_pcmBytes) return 0;
    const size_t wanted = bytes < s_pcmBytes - s_position ? bytes : s_pcmBytes - s_position;
    memcpy(destination, s_pcm + s_position, wanted);
    s_position += wanted;
    return wanted;
}
}

void transitionAudioPrepare() {
    if (s_pcm) return;
    sdLock();
    FsFile file = s_sdfat.open("/media/tower.wav", O_READ);
    WavDataInfo info;
    const bool valid = file && wavPcmReadInfo(file, 0, info);
    uint8_t* pcm = valid ? (uint8_t*)heap_caps_malloc(info.dataBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) : nullptr;
    size_t received = 0;
    if (pcm && file.seek(info.dataOffset)) {
        while (received < info.dataBytes) {
            const size_t wanted = info.dataBytes - received > 4096 ? 4096 : info.dataBytes - received;
            const int actual = file.read(pcm + received, wanted);
            if (actual <= 0) break;
            received += (size_t)actual;
        }
    }
    file.close();
    sdUnlock();
    if (!pcm || received != info.dataBytes) {
        if (pcm) free(pcm);
        linkLog("transition: tower WAV unavailable");
        return;
    }
    s_pcm = pcm;
    s_pcmBytes = info.dataBytes;
    s_position = 0;
}

bool transitionAudioPlay() {
    if (s_active && audioStreamBusy()) return true;
    if (!s_pcm) transitionAudioPrepare();
    if (!s_pcm) return false;
    s_active = false;
    s_position = 0;
    if (!audioStreamBusy() && !audioStreamStop()) return false;
    audioSetVolume(0.85f);
    if (!audioStreamStart(readTransition, nullptr, AudioStreamEffect::RADIO)) {
        linkLog("transition: stream start failed");
        return false;
    }
    s_active = true;
    return true;
}

bool transitionAudioStop() {
    if (!audioStreamStop()) return false;
    s_position = 0;
    s_active = false;
    return true;
}

bool transitionAudioActive() {
    return s_active && audioStreamBusy();
}
