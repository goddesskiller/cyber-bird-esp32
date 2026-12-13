#include "audio.h"
#include "syrinx.h"

#include <Arduino.h>
#include <driver/i2s_std.h>
#include <esp_heap_caps.h>
#include <string.h>

#include "board_config.h"
#include "birdnet_link.h"
#include "es8311.h"
#include "radio_effect.h"

#define BLOCK_LEN 256
#define AUDIO_TASK_PRIO 3
#define AUDIO_TASK_CORE 1
#define CODEC_VOLUME 85

static i2s_chan_handle_t s_tx = nullptr;
static i2s_chan_handle_t s_rx = nullptr;
static bool s_playbackNeedsRestore = false;
static int s_micLastError = ESP_OK;
static es8311_handle_t s_codec = nullptr;
static bool s_ready = false;
static volatile bool s_running = false;
static volatile bool s_idleAck = true;
static volatile float s_volume = 0.0f;
static volatile float s_load = 0.0f;
static AudioStreamReader s_streamReader = nullptr;
static void* s_streamContext = nullptr;
static volatile bool s_streamActive = false;
static volatile bool s_streamFinished = false;
static volatile uint32_t s_streamPosition = 0;
static volatile uint32_t s_streamError = 0;
static volatile bool s_streamFirstWritePending = false;
static uint32_t s_streamStartedUs = 0;
static AudioStreamEffect s_streamEffect = AudioStreamEffect::NONE;
static RadioEffectState s_radioState;
static esp_err_t s_lastWriteStatus = ESP_OK;

static float s_floatBuf[BLOCK_LEN];
static int16_t s_pcm[2][BLOCK_LEN * 2];
static int16_t s_silence[BLOCK_LEN * 2];
static uint8_t s_which = 0;

static void audioFault(const char* reason) {
    s_ready = false;
    s_running = false;
    s_streamActive = false;
    s_streamFinished = true;
    s_idleAck = true;
    s_load = 1.0f;
    digitalWrite(board::PA_CTRL, LOW);
    Serial.printf("audio fault: %s\n", reason);
    linkLog(reason);
}

static void audioLogTiming(const char* stage, uint32_t started) {
    const uint32_t elapsed = millis() - started;
    if (elapsed < 20) return;
    char message[80];
    snprintf(message, sizeof(message), "audio timing: %s %lu ms", stage, (unsigned long)elapsed);
    linkLog(message);
}

static bool waitAudioIdle() {
    for (int i = 0; i < 60 && !s_idleAck; i++) delay(5);
    return s_idleAck;
}

static size_t writePcm(const uint8_t* data, size_t bytes) {
    if (!s_tx) return 0;
    const uint32_t writeStarted = micros();
    size_t written = 0;
    const esp_err_t status = i2s_channel_write(s_tx, data, bytes, &written, pdMS_TO_TICKS(250));
    s_lastWriteStatus = status;
    const uint32_t elapsed = micros() - writeStarted;
    if (elapsed >= 50000) {
        char message[96];
        snprintf(message, sizeof(message), "audio: slow write %lu us status=%d bytes=%u written=%u",
                 (unsigned long)elapsed, (int)status, (unsigned)bytes, (unsigned)written);
        Serial.println(message);
        linkLog(message);
    }
    if (status != ESP_OK) {
        Serial.printf("audio: I2S write err=%d bytes=%u written=%u\n",
                      (int)status, (unsigned)bytes, (unsigned)written);
        return 0;
    }
    return written;
}

static bool writeSilence() {
    const size_t written = writePcm((const uint8_t*)s_silence, sizeof(s_silence));
    if (written != sizeof(s_silence)) {
        Serial.printf("audio: silence write=%u/%u free=%u largest=%u\n",
                      (unsigned)written, (unsigned)sizeof(s_silence),
                      (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    }
    return written == sizeof(s_silence);
}

static void clearStreamState() {
    s_streamReader = nullptr;
    s_streamContext = nullptr;
    s_streamActive = false;
    s_streamFinished = false;
    s_streamPosition = 0;
    s_streamError = 0;
    s_streamEffect = AudioStreamEffect::NONE;
}

static void finishStream(uint32_t error) {
    s_streamError = error;
    s_streamFinished = true;
    s_streamActive = false;
    if (!error && s_streamEffect == AudioStreamEffect::RADIO) {
        int16_t* out = s_pcm[s_which];
        s_which ^= 1;
        const size_t blockBytes = BLOCK_LEN * 2 * sizeof(int16_t);
        radioEffectEnd(s_radioState, out, BLOCK_LEN);
        const float vol = s_volume;
        for (size_t i = 0; i < BLOCK_LEN * 2; i++) {
            const int32_t scaled = (int32_t)lroundf(out[i] * vol);
            out[i] = (int16_t)constrain(scaled, -32768, 32767);
        }
        if (writePcm((const uint8_t*)out, blockBytes) != blockBytes) {
            s_streamError = 2;
            audioFault("stream I2S radio tail failed");
            return;
        }
    }
    s_running = false;
    if (!writeSilence()) {
        s_streamError = 2;
        audioFault("stream I2S silence failed");
        return;
    }
    digitalWrite(board::PA_CTRL, LOW);
}

static i2s_std_config_t standardConfig(uint32_t sampleRate, i2s_slot_mode_t slotMode,
                                       i2s_std_slot_mask_t slotMask) {
    i2s_std_config_t config = {};
    config.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(sampleRate);
    config.slot_cfg = I2S_STD_PHILIP_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, slotMode);
    config.slot_cfg.slot_mask = slotMask;
    config.gpio_cfg.mclk = (gpio_num_t)board::I2S_MCLK;
    config.gpio_cfg.bclk = (gpio_num_t)board::I2S_BCLK;
    config.gpio_cfg.ws = (gpio_num_t)board::I2S_LRCK;
    config.gpio_cfg.dout = (gpio_num_t)board::I2S_DOUT;
    config.gpio_cfg.din = (gpio_num_t)board::I2S_DIN;
    return config;
}

static bool startPlaybackBus() {
    if (!s_tx) {
        i2s_chan_config_t channelConfig = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
        const esp_err_t status = i2s_new_channel(&channelConfig, &s_tx, nullptr);
        if (status != ESP_OK) {
            s_tx = nullptr;
            Serial.printf("audio: TX channel allocation err=%d\n", (int)status);
            return false;
        }
    }
    i2s_std_config_t config = standardConfig(AUDIO_SAMPLE_RATE, I2S_SLOT_MODE_STEREO,
                                             I2S_STD_SLOT_BOTH);
    esp_err_t status = i2s_channel_init_std_mode(s_tx, &config);
    if (status == ESP_OK) status = i2s_channel_enable(s_tx);
    if (status != ESP_OK && status != ESP_ERR_INVALID_STATE) {
        Serial.printf("audio: bus init err=%d free=%u largest=%u\n", (int)status,
                      (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
        return false;
    }
    s_playbackNeedsRestore = false;
    return true;
}

static bool audioReleaseMicrophone() {
    if (!s_rx) return true;
    esp_err_t status = i2s_channel_disable(s_rx);
    if (status != ESP_OK && status != ESP_ERR_INVALID_STATE) {
        Serial.printf("audio: RX disable err=%d\n", (int)status);
        return false;
    }
    status = i2s_del_channel(s_rx);
    if (status != ESP_OK) {
        Serial.printf("audio: RX delete err=%d\n", (int)status);
        return false;
    }
    s_rx = nullptr;
    return true;
}

static bool reconfigurePlaybackBus() {
    if (!audioReleaseMicrophone()) return false;
    Serial.printf("audio: playback restore %s\n", s_playbackNeedsRestore ? "reconfigure" : "ready");
    if (!s_playbackNeedsRestore && s_tx) return true;
    if (!s_tx) return startPlaybackBus();
    esp_err_t status = i2s_channel_disable(s_tx);
    if (status != ESP_OK && status != ESP_ERR_INVALID_STATE) {
        Serial.printf("audio: TX disable err=%d\n", (int)status);
        return false;
    }
    i2s_std_config_t config = standardConfig(AUDIO_SAMPLE_RATE, I2S_SLOT_MODE_STEREO,
                                             I2S_STD_SLOT_BOTH);
    status = i2s_channel_reconfig_std_clock(s_tx, &config.clk_cfg);
    if (status != ESP_OK) {
        Serial.printf("audio: TX clock restore err=%d\n", (int)status);
        return false;
    }
    status = i2s_channel_reconfig_std_gpio(s_tx, &config.gpio_cfg);
    if (status != ESP_OK) {
        Serial.printf("audio: TX GPIO restore err=%d\n", (int)status);
        return false;
    }
    status = i2s_channel_enable(s_tx);
    if (status != ESP_OK && status != ESP_ERR_INVALID_STATE) {
        Serial.printf("audio: TX enable err=%d\n", (int)status);
        return false;
    }
    s_playbackNeedsRestore = false;
    return true;
}

static bool codecInit() {
    s_codec = es8311_create(0, ES8311_ADDRRES_0);
    if (!s_codec) return false;

    const es8311_clock_config_t clock = {
        .mclk_inverted = false,
        .sclk_inverted = false,
        .mclk_from_mclk_pin = true,
        .mclk_frequency = AUDIO_SAMPLE_RATE * 256,
        .sample_frequency = AUDIO_SAMPLE_RATE,
    };
    if (es8311_init(s_codec, &clock, ES8311_RESOLUTION_16, ES8311_RESOLUTION_16) != ESP_OK) {
        return false;
    }
    if (es8311_microphone_config(s_codec, false) != ESP_OK) return false;
    if (es8311_voice_volume_set(s_codec, CODEC_VOLUME, nullptr) != ESP_OK) return false;
    return es8311_voice_mute(s_codec, false) == ESP_OK;
}

static void audioTask(void*) {
    const float blockUs = (float)BLOCK_LEN * 1e6f / (float)AUDIO_SAMPLE_RATE;
    const size_t blockBytes = BLOCK_LEN * 2 * sizeof(int16_t);
    while (true) {
        if (!s_running) {
            s_idleAck = true;
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        s_idleAck = false;

        const uint32_t t0 = micros();
        int16_t* out = s_pcm[s_which];
        s_which ^= 1;
        if (s_streamActive) {
            const size_t received = s_streamReader
                ? s_streamReader(s_streamContext, (uint8_t*)out, blockBytes) : 0;
            if (received == 0) {
                finishStream(0);
                continue;
            }
            if (received > blockBytes || received % 4) {
                finishStream(1);
                continue;
            }
            if (received < blockBytes) {
                memset((uint8_t*)out + received, 0, blockBytes - received);
            }
            if (s_streamEffect == AudioStreamEffect::RADIO) radioEffectApply(s_radioState, out, BLOCK_LEN);
            const float vol = s_volume;
            for (size_t i = 0; i < BLOCK_LEN * 2; i++) {
                const int32_t scaled = (int32_t)lroundf(out[i] * vol);
                out[i] = (int16_t)constrain(scaled, -32768, 32767);
            }
            if (writePcm((const uint8_t*)out, blockBytes) != blockBytes) {
                s_streamError = 2;
                audioFault("stream I2S write failed");
                continue;
            }
            if (s_streamFirstWritePending) {
                s_streamFirstWritePending = false;
                Serial.printf("timing: first PCM us=%lu stream latency=%lu us\n",
                              (unsigned long)micros(),
                              (unsigned long)(micros() - s_streamStartedUs));
            }
            const size_t frames = received / 4;
            s_streamPosition += frames;
        } else {
            syrinxRender(s_floatBuf, BLOCK_LEN);
            const float vol = s_volume;
            for (int i = 0; i < BLOCK_LEN; i++) {
                float sample = s_floatBuf[i] * vol;
                if (sample > 1.0f) sample = 1.0f;
                else if (sample < -1.0f) sample = -1.0f;
                const int16_t pcm = (int16_t)lroundf(sample * 32767.0f);
                out[i * 2] = pcm;
                out[i * 2 + 1] = pcm;
            }
            if (writePcm((const uint8_t*)out, blockBytes) != blockBytes) {
                audioFault("I2S write failed");
            }
        }
        const float used = (float)(micros() - t0) / blockUs;
        s_load = s_load * 0.9f + used * 0.1f;
    }
}

void audioInit() {
    syrinxInit(AUDIO_SAMPLE_RATE);
    memset(s_silence, 0, sizeof(s_silence));

    pinMode(board::PA_CTRL, OUTPUT);
    digitalWrite(board::PA_CTRL, LOW);

    const bool i2sOk = startPlaybackBus();
    if (!i2sOk) {
        Serial.println("audio: I2S init failed");
        return;
    }
    if (!codecInit()) {
        Serial.println("audio: ES8311 init failed");
        return;
    }

    const BaseType_t created = xTaskCreatePinnedToCore(
        audioTask, "audioTask", 6144, nullptr, AUDIO_TASK_PRIO, nullptr, AUDIO_TASK_CORE);
    if (created != pdPASS) {
        audioFault("cannot create render task");
        return;
    }

    s_ready = true;
    Serial.println("audio: ES8311 22050 Hz stereo ready");
}

void audioSetRunning(bool on) {
    if (!s_ready || on == s_running) return;
    if (on) {
        if (!waitAudioIdle()) {
            audioFault("resume idle timeout");
            return;
        }
        if (!writeSilence()) {
            audioFault("resume I2S prime failed");
            return;
        }
        digitalWrite(board::PA_CTRL, HIGH);
        s_running = true;
        return;
    }

    s_running = false;
    if (!waitAudioIdle()) {
        audioFault("pause idle timeout");
        return;
    }
    syrinxPanic();
    if (!writeSilence()) {
        audioFault("pause I2S silence failed");
        return;
    }
    digitalWrite(board::PA_CTRL, LOW);
}

void audioEnterSafeSilence() {
    if (!s_streamReader && !s_streamActive && !s_running) {
        s_streamPosition = 0;
        s_streamError = 0;
        s_streamFinished = false;
        return;
    }
    s_streamActive = false;
    s_streamEffect = AudioStreamEffect::NONE;
    s_running = false;
    if (!waitAudioIdle()) return;
    s_streamReader = nullptr;
    s_streamContext = nullptr;
    s_streamPosition = 0;
    s_streamError = 0;
    s_streamFinished = false;
    syrinxPanic();
    if (s_ready && !writeSilence()) Serial.println("audio: safe silence prime failed");
    digitalWrite(board::PA_CTRL, LOW);
}

bool audioRestorePlayback() {
    // 播放总线已就绪且未被麦克风占用时，直接复用，避免切鸟时重建 I2S 引发静音/杂音！
    if (s_ready && !s_playbackNeedsRestore && s_tx) {
        return true;
    }
    Serial.println("audio: restore begin");
    if (!s_codec && !codecInit()) {
        audioFault("restore ES8311 init failed");
        return false;
    }
    Serial.println("audio: codec ready");
    if (!reconfigurePlaybackBus()) {
        audioFault("restore I2S init failed");
        return false;
    }
    Serial.println("audio: bus ready");
    s_ready = true;
    if (!writeSilence()) {
        audioFault("restore I2S silence failed");
        return false;
    }
    Serial.println("audio: silence ready");
    digitalWrite(board::PA_CTRL, LOW);
    s_running = false;
    s_idleAck = true;
    Serial.println("audio: restore done");
    return true;
}

bool audioConfigureMicrophone(uint32_t sampleRate) {
    if (!s_tx || !audioReleaseMicrophone()) return false;
    s_playbackNeedsRestore = true;
    esp_err_t status = i2s_channel_disable(s_tx);
    if (status != ESP_OK && status != ESP_ERR_INVALID_STATE) {
        Serial.printf("audio: TX disable for RX err=%d\n", (int)status);
        return false;
    }
    i2s_chan_config_t channelConfig = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    status = i2s_new_channel(&channelConfig, nullptr, &s_rx);
    if (status != ESP_OK) {
        s_rx = nullptr;
        Serial.printf("audio: RX channel allocation err=%d\n", (int)status);
        return false;
    }
    i2s_std_config_t config = standardConfig(sampleRate, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT);
    status = i2s_channel_init_std_mode(s_rx, &config);
    if (status == ESP_OK) status = i2s_channel_enable(s_rx);
    if (status != ESP_OK) {
        Serial.printf("audio: RX init err=%d rate=%lu\n", (int)status, (unsigned long)sampleRate);
        audioReleaseMicrophone();
        return false;
    }
    s_micLastError = ESP_OK;
    return true;
}

size_t audioMicrophoneRead(uint8_t* destination, size_t bytes) {
    if (!s_rx || !destination) {
        s_micLastError = ESP_ERR_INVALID_STATE;
        return 0;
    }
    size_t received = 0;
    s_micLastError = i2s_channel_read(s_rx, destination, bytes, &received, 1000);
    return s_micLastError == ESP_OK ? received : 0;
}

int audioMicrophoneLastError() {
    return s_micLastError;
}

bool audioStreamStart(AudioStreamReader reader, void* context, AudioStreamEffect effect) {
    const uint32_t started = millis();
    const uint32_t startedUs = micros();
    Serial.printf("timing: stream start entry us=%lu\n", (unsigned long)startedUs);
    if (!reader || s_streamReader || s_streamActive) {
        linkLog("audio: stream start rejected as busy");
        return false;
    }
    if (!audioRestorePlayback()) {
        linkLog("audio: playback restore failed");
        return false;
    }
    Serial.printf("timing: stream restored elapsed=%lu us\n",
                  (unsigned long)(micros() - startedUs));
    s_streamReader = reader;
    s_streamContext = context;
    s_streamPosition = 0;
    s_streamError = 0;
    s_streamFinished = false;
    s_streamStartedUs = startedUs;
    s_streamFirstWritePending = true;
    s_streamEffect = effect;
    radioEffectReset(s_radioState);
    s_streamActive = true;
    audioSetRunning(true);
    Serial.printf("timing: stream running=%d elapsed=%lu us\n", (int)s_running,
                  (unsigned long)(micros() - startedUs));
    if (s_running) {
        audioLogTiming("stream start", started);
        return true;
    }
    audioLogTiming("stream start failed", started);
    char message[144];
    snprintf(message, sizeof(message),
             "audio: output enable failed ready=%d idle=%d tx=%d restore=%d write=%d",
             (int)s_ready, (int)s_idleAck, (int)(s_tx != nullptr),
             (int)s_playbackNeedsRestore, (int)s_lastWriteStatus);
    linkLog(message);
    clearStreamState();
    return false;
}

void audioStreamPause(bool paused) {
    if (!s_streamActive) return;
    if (paused) audioSetRunning(false);
    else audioSetRunning(true);
}

bool audioStreamStop() {
    if (!s_streamReader && !s_streamActive && !s_running) {
        s_streamError = 0;
        s_streamFinished = false;
        return true;
    }
    const uint32_t started = millis();
    s_streamActive = false;
    s_streamEffect = AudioStreamEffect::NONE;
    s_running = false;
    if (!waitAudioIdle()) {
        audioLogTiming("stream stop idle timeout", started);
        return false;
    }
    s_streamReader = nullptr;
    s_streamContext = nullptr;
    s_streamPosition = 0;
    s_streamError = 0;
    s_streamFinished = false;
    syrinxPanic();
    if (s_ready && !writeSilence()) {
        s_streamError = 2;
        audioFault("stream stop silence failed");
        return false;
    }
    digitalWrite(board::PA_CTRL, LOW);
    audioLogTiming("stream stop", started);
    return true;
}

bool audioStreamBusy() {
    return s_streamActive;
}

uint32_t audioStreamPositionFrames() {
    return s_streamPosition;
}

uint32_t audioStreamError() {
    return s_streamError;
}

bool audioStreamFinished() {
    return s_streamFinished;
}

bool audioStreamOwnedBy(const void* context) {
    return s_streamReader && s_streamContext == context;
}

void audioSetVolume(float v) {
    if (v < 0.0f) v = 0.0f;
    if (v > 1.0f) v = 1.0f;
    s_volume = v;
}

float audioGetVolume() { return s_volume; }
float audioGetLoad() { return s_load; }
