#pragma once

#include <stddef.h>
#include <stdint.h>

#define AUDIO_SAMPLE_RATE 22050
#define BIRDNET_RESULT_VOLUME 0.5f

void audioInit();
void audioSetRunning(bool on);
void audioEnterSafeSilence();
bool audioRestorePlayback();
bool audioConfigureMicrophone(uint32_t sampleRate);
size_t audioMicrophoneRead(uint8_t* destination, size_t bytes);
int audioMicrophoneLastError();
void audioSetVolume(float v);
float audioGetVolume();

using AudioStreamReader = size_t (*)(void* context, uint8_t* destination, size_t bytes);
enum class AudioStreamEffect : uint8_t { NONE, RADIO };
bool audioStreamStart(AudioStreamReader reader, void* context,
                      AudioStreamEffect effect = AudioStreamEffect::NONE);
void audioStreamPause(bool paused);
bool audioStreamStop();
bool audioStreamBusy();
uint32_t audioStreamPositionFrames();
uint32_t audioStreamError();
bool audioStreamFinished();
bool audioStreamOwnedBy(const void* context);

// Fraction of one stereo DMA block's wall time spent rendering it, smoothed.
float audioGetLoad();
