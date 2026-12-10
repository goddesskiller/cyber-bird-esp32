#include "radio_effect.h"

#include <math.h>

namespace {
int32_t nextNoise(RadioEffectState& state) {
    state.noise ^= state.noise << 13;
    state.noise ^= state.noise >> 17;
    state.noise ^= state.noise << 5;
    return (int32_t)(state.noise & 0xFFFF) - 32768;
}

int16_t clampSample(float sample) {
    if (sample > 32767.0f) return 32767;
    if (sample < -32768.0f) return -32768;
    return (int16_t)lroundf(sample);
}
}

void radioEffectReset(RadioEffectState& state) {
    state.previousInput[0] = state.previousInput[1] = 0.0f;
    state.highPass[0] = state.highPass[1] = 0.0f;
    state.lowPass[0] = state.lowPass[1] = 0.0f;
    state.lowPassSecond[0] = state.lowPassSecond[1] = 0.0f;
    state.noise = 0x6D2B79F5u;
    state.frame = 0;
}

void radioEffectApply(RadioEffectState& state, int16_t* stereo, size_t frames) {
    for (size_t i = 0; i < frames; i++) {
        float noise = nextNoise(state) * (100.0f / 32768.0f);
        if (state.frame < 88) {
            noise += nextNoise(state) * (1800.0f / 32768.0f) * (88 - state.frame) / 88.0f;
        }
        for (uint8_t channel = 0; channel < 2; channel++) {
            const float input = stereo[i * 2 + channel];
            const float high = 0.92f * (state.highPass[channel] + input - state.previousInput[channel]);
            state.previousInput[channel] = input;
            state.highPass[channel] = high;
            const float low = state.lowPass[channel] + 0.62f * (high - state.lowPass[channel]);
            state.lowPass[channel] = low;
            const float lowSecond = state.lowPassSecond[channel] + 0.62f * (low - state.lowPassSecond[channel]);
            state.lowPassSecond[channel] = lowSecond;
            const float compressed = lowSecond * 1.12f / (1.0f + 0.35f * fabsf(lowSecond) / 12000.0f);
            stereo[i * 2 + channel] = clampSample(compressed + noise);
        }
        state.frame++;
    }
}

void radioEffectEnd(RadioEffectState& state, int16_t* stereo, size_t frames) {
    for (size_t i = 0; i < frames; i++) {
        const float click = nextNoise(state) * (1600.0f / 32768.0f) * (frames - i) / frames;
        const int16_t sample = clampSample(click);
        stereo[i * 2] = sample;
        stereo[i * 2 + 1] = sample;
    }
}
