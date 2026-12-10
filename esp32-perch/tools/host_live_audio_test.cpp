#include "live_audio_buffer.h"

#include <stdio.h>
#include <string.h>

#include "crc32.h"

namespace {
int failures = 0;

void require(bool condition, const char* message) {
    if (!condition) {
        printf("FAIL: %s\n", message);
        failures++;
    }
}

uint32_t crc = 0;
uint8_t block[8192];

void fillBlock(uint8_t seed) {
    for (size_t index = 0; index < sizeof(block); index++) {
        block[index] = (uint8_t)(seed + index * 17);
    }
    crc = crc32Update(crc, block, sizeof(block));
}

void testPrebufferUnderrunEndAndReplay() {
    const char* session = "0123456789abcdef";
    liveAudioReset();
    crc = 0;
    require(liveAudioBegin(session), "valid session must begin");
    require(!liveAudioReady(), "empty stream must not be ready");
    for (uint16_t sequence = 0; sequence < 5; sequence++) {
        fillBlock(sequence);
        require(liveAudioWrite(sequence, block, sizeof(block)), "sequential write must succeed");
    }
    require(liveAudioWrittenBytes() == 40960, "five chunks must publish exact byte count");
    require(!liveAudioReady(), "40960 bytes must remain below the 44100-byte prebuffer");
    fillBlock(5);
    require(liveAudioWrite(5, block, sizeof(block)), "sixth chunk must succeed");
    require(liveAudioReady(), "49152 bytes must satisfy prebuffer");
    require(liveAudioExpectedSequence() == 6, "next expected sequence must be six");

    int16_t output[1024];
    const size_t first = liveAudioRead((uint8_t*)output, sizeof(output));
    require(first == sizeof(output), "first stereo read must be full");
    require(output[0] == output[1], "mono samples must be duplicated to stereo");
    require(output[0] == (int16_t)0x1100, "first sample must preserve the mono stream");
    for (size_t blocks = 0; blocks < 64 && !liveAudioUnderrun(); blocks++) {
        const size_t actual = liveAudioRead((uint8_t*)output, sizeof(output));
        require(actual == sizeof(output), "underrun must return a full silent block instead of EOF");
        if (actual != sizeof(output)) break;
        if (liveAudioUnderrun()) {
            for (size_t index = 0; index < 1024; index++) require(output[index] == 0, "underrun must be silent");
        }
    }
    require(liveAudioUnderrun(), "catching the writer before END must report underrun");
    require(!liveAudioComplete(), "underrun must not mark stream complete");

    const uint16_t endSequence = liveAudioExpectedSequence();
    require(liveAudioEnd(endSequence, 49152, 24576, crc), "valid END must complete stream");
    require(liveAudioComplete() && !liveAudioFailed(), "valid END must not be failed");
    while (liveAudioRead((uint8_t*)output, sizeof(output)) != 0) {}
    require(liveAudioRewind(), "completed stream must allow replay");
    const size_t replay = liveAudioRead((uint8_t*)output, sizeof(output));
    require(replay == sizeof(output), "replay must start with a full block");
    require(output[0] == output[1], "replay must preserve stereo duplication");
}

void testSequenceCrcAndAbortFailures() {
    liveAudioReset();
    require(liveAudioBegin("0123456789abcdef"), "second valid session must begin");
    require(!liveAudioWrite(1, block, 4), "out-of-order first chunk must be rejected");
    require(liveAudioFailed(), "sequence failure must be latched");
    require(!liveAudioComplete() && !liveAudioRewind(), "failed stream must not replay");

    liveAudioReset();
    require(liveAudioBegin("0123456789abcdef"), "reset must allow a fresh session");
    fillBlock(99);
    require(liveAudioWrite(0, block, sizeof(block)), "fresh write must succeed");
    require(!liveAudioEnd(1, sizeof(block), sizeof(block) / 2, crc ^ 1), "wrong CRC must fail");
    require(liveAudioFailed() && !liveAudioComplete(), "wrong CRC must not complete");
    require(!liveAudioRewind(), "wrong CRC must not replay");
    liveAudioAbort();
    require(liveAudioFailed(), "ABORT must latch failure");
}

void testCapacityAndSessionValidation() {
    liveAudioReset();
    require(!liveAudioBegin("not-a-session"), "invalid session must be rejected");
    require(liveAudioBegin("0123456789abcdef"), "valid session must begin after invalid attempt");
    uint16_t sequence = 0;
    while (liveAudioWrittenBytes() < LIVE_AUDIO_MAX_BYTES) {
        const size_t remaining = LIVE_AUDIO_MAX_BYTES - liveAudioWrittenBytes();
        const size_t wanted = remaining > sizeof(block) ? sizeof(block) : remaining;
        require(liveAudioWrite(sequence++, block, wanted), "capacity write must succeed");
        if (failures) return;
    }
    require(!liveAudioWrite(sequence, block, 1), "one byte above 45 seconds must be rejected");
    require(liveAudioFailed(), "capacity overflow must be latched");
}
}

int main() {
    testPrebufferUnderrunEndAndReplay();
    testSequenceCrcAndAbortFailures();
    testCapacityAndSessionValidation();
    if (failures) return 1;
    printf("live audio checks passed: prebuffer, underrun, END CRC, replay, sequence and capacity\n");
    return 0;
}
