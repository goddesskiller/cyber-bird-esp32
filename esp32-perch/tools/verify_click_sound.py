#!/usr/bin/env python3
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

ARDUINO_STUB = r'''
#pragma once
#include <cstdint>
#include <cstdio>
class FakeSerial {
public:
    template <typename... Args> void printf(Args...) {}
    template <typename... Args> void println(Args...) {}
};
static FakeSerial Serial;
static uint32_t micros() { static uint32_t now = 0; return now += 1000; }
'''

TEST_SOURCE = r'''
#include "src/click_sound.cpp"
#include <iostream>

static bool stopOkay = true;
static bool streamBusy = false;
static bool streamFinished = false;
static bool streamOwned = true;
static int stopCalls = 0;
static int startCalls = 0;

bool audioStreamStop() {
    stopCalls++;
    streamBusy = false;
    return stopOkay;
}
bool audioStreamStart(AudioStreamReader, void*, AudioStreamEffect) {
    startCalls++;
    streamBusy = true;
    streamFinished = false;
    streamOwned = true;
    return true;
}
bool audioStreamBusy() { return streamBusy; }
uint32_t audioStreamError() { return 0; }
bool audioStreamFinished() { return streamFinished; }
bool audioStreamOwnedBy(const void*) { return streamOwned; }
void linkLog(const char*) {}

const uint8_t click_pcm_start[16] = {};
const uint8_t click_pcm_end[16] = {};

int main() {
    if (!clickSoundPlay() || !clickSoundBusy() || startCalls != 1) {
        std::cerr << "initial click did not start\n";
        return 1;
    }

    stopOkay = false;
    streamBusy = false;
    if (clickSoundPlay() || startCalls != 1 || !s_stopFault) {
        std::cerr << "stop failure must abort the new click and latch the failure\n";
        return 1;
    }
    clickSoundTick();
    if (clickSoundBusy() || s_stopFault) {
        std::cerr << "stop failure leaves clickSoundBusy stuck forever\n";
        return 1;
    }

    stopOkay = true;
    if (!clickSoundPlay() || !clickSoundBusy() || startCalls != 2) {
        std::cerr << "a later click must be able to restart after cleanup\n";
        return 1;
    }
    streamFinished = true;
    clickSoundTick();
    if (clickSoundBusy()) {
        std::cerr << "natural EOF must still clear the click state\n";
        return 1;
    }
    std::cout << "click stop-failure cleanup and restart checks passed\n";
    return 0;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix="perch-click-test-") as directory:
        tmp = pathlib.Path(directory)
        (tmp / "Arduino.h").write_text(ARDUINO_STUB, encoding="utf-8")
        source = tmp / "test.cpp"
        source.write_text(TEST_SOURCE, encoding="utf-8")
        binary = tmp / "test"
        subprocess.run([
            "c++", "-std=c++17", "-I", str(tmp), "-I", str(ROOT / "include"),
            "-I", str(ROOT), str(source), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
