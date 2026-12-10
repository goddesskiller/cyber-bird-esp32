#!/usr/bin/env python3
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

ARDUINO_STUB = r'''
#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdio>
static uint32_t fakeMillis = 0;
static uint32_t millis() { return fakeMillis; }
static uint32_t esp_random() {
    static uint32_t state = 1;
    state = state * 1664525u + 1013904223u;
    return state;
}
'''

TEST_SOURCE = r'''
#include "src/chorus.cpp"
#include <cstring>
#include <iostream>

static int fakeVoices = 0;
static int noteCalls = 0;
static const SpeciesData* lastSpecies = nullptr;

bool syrinxNote(const SpeciesData* species, uint8_t, const SyrinxVoicing&) {
    noteCalls++;
    lastSpecies = species;
    fakeVoices = 1;
    return true;
}
void syrinxPanic() { fakeVoices = 0; }
int syrinxActiveVoices() { return fakeVoices; }

static int fail(const char* message) {
    std::cerr << "FAIL: " << message << "\n";
    return 1;
}

int main() {
    int speciesIndex = -1;
    for (int i = 0; i < SPECIES_COUNT; i++) {
        if (!strcmp(SPECIES[i].common, "Swinhoe's White-eye")) {
            speciesIndex = i;
            break;
        }
    }
    if (speciesIndex < 0) return fail("Swinhoe's White-eye is missing from the corpus");

    chorusSetSlot(speciesIndex + 1);
    chorusSetMode(MODE_CHORUS);
    chorusSetEnabled(true);
    if (chorusSpecies() != speciesIndex) return fail("result slot does not preserve the selected species");
    if (chorusMode() != MODE_CHORUS) return fail("result does not reuse the V1.0 single-species mode");

    for (fakeMillis = 0; fakeMillis <= 30000; fakeMillis += 5) {
        fakeVoices = 0;
        chorusTick();
    }
    if (noteCalls < 2) return fail("V1.0 timing stopped after one synthesized note");
    if (lastSpecies != &SPECIES[speciesIndex]) return fail("V1.0 timing changed species");

    std::cout << "result checks passed: V1.0 MODE_CHORUS reuses Poisson timing and keeps the correct species\n";
    return 0;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix="chorus-solo-test-") as tmp:
        tmp_path = pathlib.Path(tmp)
        (tmp_path / "Arduino.h").write_text(ARDUINO_STUB, encoding="utf-8")
        source = tmp_path / "test.cpp"
        source.write_text(TEST_SOURCE, encoding="utf-8")
        binary = tmp_path / "test"
        subprocess.run([
            "c++", "-std=c++17", "-I", str(tmp_path), "-I", str(ROOT / "include"),
            "-I", str(ROOT), str(source), "-o", str(binary)
        ], check=True)
        subprocess.run([str(binary)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
