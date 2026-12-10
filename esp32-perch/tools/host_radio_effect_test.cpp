#include "radio_effect.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

namespace {
constexpr int kRate = 22050;
constexpr int kFrames = 4096;

std::vector<int16_t> tone(double frequency) {
    RadioEffectState state;
    radioEffectReset(state);
    std::vector<int16_t> samples(kFrames * 2);
    for (int i = 0; i < kFrames; ++i) {
        const int16_t sample = static_cast<int16_t>(12000.0 * std::sin(2.0 * 3.141592653589793 * frequency * i / kRate));
        samples[i * 2] = sample;
        samples[i * 2 + 1] = sample;
    }
    radioEffectApply(state, samples.data(), kFrames);
    return samples;
}

double rmsAfterSettling(const std::vector<int16_t>& samples) {
    double sum = 0.0;
    int count = 0;
    for (size_t i = 2048; i < samples.size(); ++i) {
        sum += static_cast<double>(samples[i]) * samples[i];
        ++count;
    }
    return std::sqrt(sum / count);
}

bool near(int16_t value, int16_t expected, int tolerance) {
    return std::abs(static_cast<int>(value) - expected) <= tolerance;
}
}

int main() {
    const double low = rmsAfterSettling(tone(50.0));
    const double middle = rmsAfterSettling(tone(1000.0));
    const double high = rmsAfterSettling(tone(8000.0));
    if (!(middle > 3000.0 && low < middle * 0.5 && high < middle * 0.5)) {
        std::printf("FAIL: radio band limits low=%f middle=%f high=%f\n", low, middle, high);
        return 1;
    }

    RadioEffectState first;
    RadioEffectState second;
    radioEffectReset(first);
    radioEffectReset(second);
    std::vector<int16_t> a(512, 0);
    std::vector<int16_t> b(512, 0);
    radioEffectApply(first, a.data(), a.size() / 2);
    radioEffectApply(second, b.data(), b.size() / 2);
    if (a != b || std::all_of(a.begin(), a.end(), [](int16_t sample) { return sample == 0; })) {
        std::puts("FAIL: silence must produce deterministic nonzero receiver noise after reset");
        return 1;
    }

    std::vector<int16_t> extremes = {32767, 32767, -32768, -32768};
    radioEffectApply(first, extremes.data(), 2);
    if (extremes[0] < 0 || extremes[1] < 0 || extremes[2] > 0 || extremes[3] > 0) {
        std::puts("FAIL: limiter wrapped an extreme sample's sign");
        return 1;
    }

    std::vector<int16_t> ending(256, 0);
    radioEffectEnd(first, ending.data(), ending.size() / 2);
    if (std::all_of(ending.begin(), ending.end(), [](int16_t sample) { return sample == 0; })) {
        std::puts("FAIL: natural EOF must emit a short receiver click");
        return 1;
    }
    if (!near(a[0], b[0], 0)) {
        std::puts("FAIL: effect reset is not deterministic");
        return 1;
    }
    std::printf("radio effect checks passed: low=%.2f middle=%.2f high=%.2f, noise, limiting and reset\n",
                low, middle, high);
    return 0;
}
