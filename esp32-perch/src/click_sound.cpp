#include "click_sound.h"

#include <Arduino.h>
#include <string.h>

#include "audio.h"
#include "birdnet_link.h"

extern const uint8_t click_pcm_start[];
extern const uint8_t click_pcm_end[];

namespace {
const uint8_t* s_clickPosition = nullptr;
size_t s_clickRemaining = 0;
bool s_stopFault = false;

size_t clickAudioRead(void*, uint8_t* destination, size_t bytes) {
    if (!s_clickPosition || !s_clickRemaining || !bytes) return 0;
    const size_t wanted = bytes < s_clickRemaining ? bytes : s_clickRemaining;
    memcpy(destination, s_clickPosition, wanted);
    s_clickPosition += wanted;
    s_clickRemaining -= wanted;
    return wanted;
}
}

bool clickSoundPlay() {
    const uint32_t started = micros();
    Serial.printf("timing: click entry us=%lu\n", (unsigned long)started);
    s_stopFault = false;
    if (!audioStreamStop()) {
        s_stopFault = true;
        Serial.println("click: stop failed");
        return false;
    }
    Serial.printf("timing: click stopped elapsed=%lu us\n", (unsigned long)(micros() - started));
    s_clickPosition = click_pcm_start;
    s_clickRemaining = click_pcm_end - click_pcm_start;
    if (!s_clickRemaining || s_clickRemaining % 4) return false;
    const bool startedStream = audioStreamStart(clickAudioRead, (void*)click_pcm_start);
    Serial.printf("timing: click stream=%d elapsed=%lu us\n", (int)startedStream,
                  (unsigned long)(micros() - started));
    if (!startedStream) return false;
    char message[64];
    const int written = snprintf(message, sizeof(message), "click: stop+start %lu ms",
                                 (unsigned long)((micros() - started) / 1000));
    if (written > 0) linkLog(message);
    return true;
}

bool clickSoundBusy() {
    return s_clickPosition != nullptr;
}

void clickSoundTick() {
    if (!s_clickPosition) {
        s_stopFault = false;
        return;
    }
    if (s_stopFault && !audioStreamBusy()) {
        s_clickPosition = nullptr;
        s_clickRemaining = 0;
        s_stopFault = false;
        Serial.println("click: stop failure cleared");
        return;
    }
    if (audioStreamError() || audioStreamFinished() || !audioStreamOwnedBy(click_pcm_start)) {
        s_clickPosition = nullptr;
        s_clickRemaining = 0;
        s_stopFault = false;
    }
}
