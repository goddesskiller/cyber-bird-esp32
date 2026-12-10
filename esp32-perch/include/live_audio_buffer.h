#pragma once

#include <stddef.h>
#include <stdint.h>

constexpr size_t LIVE_AUDIO_MAX_BYTES = 45 * 22050 * 2;
constexpr size_t LIVE_AUDIO_PREBUFFER_BYTES = 44100;

bool liveAudioBegin(const char* session);
bool liveAudioWrite(uint16_t sequence, const uint8_t* data, size_t length);
bool liveAudioEnd(uint16_t sequence, uint32_t size, uint32_t frames, uint32_t crc);
void liveAudioAbort();
void liveAudioReset();
bool liveAudioReady();
bool liveAudioComplete();
bool liveAudioFailed();
bool liveAudioUnderrun();
size_t liveAudioRead(uint8_t* destination, size_t bytes);
bool liveAudioRewind();
uint32_t liveAudioFrames();
uint32_t liveAudioWrittenBytes();
uint16_t liveAudioExpectedSequence();
const char* liveAudioSession();
