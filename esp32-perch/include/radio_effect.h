#pragma once

#include <stddef.h>
#include <stdint.h>

struct RadioEffectState {
    float previousInput[2];
    float highPass[2];
    float lowPass[2];
    float lowPassSecond[2];
    uint32_t noise;
    uint32_t frame;
};

void radioEffectReset(RadioEffectState& state);
void radioEffectApply(RadioEffectState& state, int16_t* stereo, size_t frames);
void radioEffectEnd(RadioEffectState& state, int16_t* stereo, size_t frames);
