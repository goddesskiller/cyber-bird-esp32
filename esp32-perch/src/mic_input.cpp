#include "mic_input.h"

#include <Arduino.h>
#include <Wire.h>
#include <esp_heap_caps.h>
#include <string.h>

#include "audio.h"
#include "board_config.h"

#define ES7210_ADDR 0x40
#define GAIN_33DB 10
#define WARMUP_MS 100

static uint8_t* s_window = nullptr;
static int16_t s_raw[2048];

static bool regWrite(uint8_t reg, uint8_t value) {
    Wire.beginTransmission(ES7210_ADDR);
    Wire.write(reg);
    Wire.write(value);
    return Wire.endTransmission() == 0;
}

static bool regRead(uint8_t reg, uint8_t& value) {
    Wire.beginTransmission(ES7210_ADDR);
    Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return false;
    if (Wire.requestFrom(ES7210_ADDR, (size_t)1) != 1 || !Wire.available()) return false;
    value = Wire.read();
    return true;
}

static bool es7210Start() {
    bool ok = true;
    ok &= regWrite(0x00, 0xff);
    ok &= regWrite(0x00, 0x32);
    ok &= regWrite(0x09, 0x30);
    ok &= regWrite(0x0a, 0x30);
    ok &= regWrite(0x23, 0x2a);
    ok &= regWrite(0x22, 0x0a);
    ok &= regWrite(0x21, 0x2a);
    ok &= regWrite(0x20, 0x0a);
    ok &= regWrite(0x11, 0x60);
    ok &= regWrite(0x12, 0x00);
    ok &= regWrite(0x40, 0xc3);
    ok &= regWrite(0x41, 0x70);
    ok &= regWrite(0x42, 0x70);
    ok &= regWrite(0x43, GAIN_33DB | 0x10);
    ok &= regWrite(0x44, GAIN_33DB | 0x10);
    ok &= regWrite(0x45, GAIN_33DB | 0x10);
    ok &= regWrite(0x46, GAIN_33DB | 0x10);
    ok &= regWrite(0x47, 0x08);
    ok &= regWrite(0x48, 0x08);
    ok &= regWrite(0x49, 0x08);
    ok &= regWrite(0x4a, 0x08);
    ok &= regWrite(0x07, 0x20);
    ok &= regWrite(0x02, 0x81);
    ok &= regWrite(0x04, 0x01);
    ok &= regWrite(0x05, 0x00);
    ok &= regWrite(0x06, 0x04);
    ok &= regWrite(0x4b, 0x0f);
    ok &= regWrite(0x4c, 0x0f);
    ok &= regWrite(0x00, 0x71);
    ok &= regWrite(0x00, 0x41);
#if LYREBIRD_MIC_TEST
    const uint8_t registers[] = {0x00, 0x01, 0x02, 0x04, 0x05, 0x06,
                                 0x07, 0x11, 0x12, 0x40, 0x47, 0x4b, 0x4c};
    for (uint8_t reg : registers) {
        uint8_t value;
        if (regRead(reg, value)) Serial.printf("mic: reg %02x=%02x\n", reg, value);
    }
#endif
    return ok;
}

static void es7210Stop() {
    regWrite(0x47, 0xff);
    regWrite(0x48, 0xff);
    regWrite(0x49, 0xff);
    regWrite(0x4a, 0xff);
    regWrite(0x4b, 0xff);
    regWrite(0x4c, 0xff);
    regWrite(0x01, 0x7f);
    regWrite(0x06, 0x07);
}

uint8_t* micWindowBuffer() {
    if (s_window == nullptr) {
        s_window = (uint8_t*)heap_caps_malloc(MIC_WINDOW_BYTES,
                                              MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    return s_window;
}

size_t micRecordWindow(uint32_t sampleRate, uint32_t ms, uint8_t* out, size_t capacity,
                       void (*onProgress)()) {
    if (sampleRate != MIC_SAMPLE_RATE || out == nullptr || ms == 0) return 0;
    const size_t expected = (size_t)(((uint64_t)sampleRate * ms * sizeof(int16_t)) / 1000);
    if (expected == 0 || expected > MIC_WINDOW_BYTES || capacity < expected) return 0;
    uint8_t* window = micWindowBuffer();
    if (window == nullptr) return 0;

    size_t produced = 0;
    audioEnterSafeSilence();
    if (!audioConfigureMicrophone(sampleRate)) {
        Serial.println("mic: shared I2S configuration failed");
        goto finish;
    }
    if (!es7210Start()) {
        Serial.println("mic: ES7210 init failed");
        goto finish;
    }

    {
        const size_t totalFrames = expected / sizeof(int16_t);
        const size_t warmupFrames = sampleRate * WARMUP_MS / 1000;
        const uint32_t deadline = millis() + 5000;
        size_t capturedFrames = 0;
        size_t discardedFrames = 0;
        while (capturedFrames < totalFrames) {
            if (onProgress) onProgress();
            if ((int32_t)(millis() - deadline) >= 0) {
                Serial.println("mic: capture timeout");
                goto finish;
            }
            const size_t bytes = audioMicrophoneRead((uint8_t*)s_raw, sizeof(s_raw));
            if (bytes == 0 || bytes % 2 != 0) {
                Serial.printf("mic: RX read failed, bytes=%u error=%d\n",
                              (unsigned)bytes, audioMicrophoneLastError());
                goto finish;
            }
            const size_t frames = bytes / sizeof(int16_t);
            for (size_t i = 0; i < frames && capturedFrames < totalFrames; i++) {
                const int16_t sample = s_raw[i];
                if (discardedFrames < warmupFrames) {
                    discardedFrames++;
                    continue;
                }
                memcpy(window + capturedFrames * sizeof(int16_t), &sample, sizeof(sample));
                capturedFrames++;
            }
        }
        produced = expected;
    }

finish:
    es7210Stop();
    if (!audioRestorePlayback()) {
        Serial.println("mic: playback restore failed");
        return 0;
    }
    if (produced != 0) {
        if (out != window) memcpy(out, window, produced);
        Serial.printf("mic: captured %u bytes at %lu Hz\n",
                      (unsigned)produced, (unsigned long)sampleRate);
    }
    return produced;
}
