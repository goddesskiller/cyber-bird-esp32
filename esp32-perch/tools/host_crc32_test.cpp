#include <cstdint>
#include <cstdio>
#include <cstring>

#if __has_include("crc32.h")
#include "crc32.h"
#endif

int main() {
#if !__has_include("crc32.h")
    std::puts("FAIL: table-driven shared CRC32 implementation is missing");
    return 1;
#else
    const char* text = "123456789";
    const uint32_t whole = crc32Update(0, (const uint8_t*)text, 9);
    if (whole != 0xCBF43926u) {
        std::printf("FAIL: CRC32(123456789)=%08x expected=cbf43926\n", whole);
        return 1;
    }
    uint32_t streamed = 0;
    streamed = crc32Update(streamed, (const uint8_t*)text, 3);
    streamed = crc32Update(streamed, (const uint8_t*)text + 3, 2);
    streamed = crc32Update(streamed, (const uint8_t*)text + 5, 4);
    if (streamed != whole) {
        std::printf("FAIL: streamed CRC=%08x whole=%08x\n", streamed, whole);
        return 1;
    }
    if (crc32Update(0, nullptr, 0) != 0) {
        std::puts("FAIL: empty input must preserve the initial CRC");
        return 1;
    }
    std::puts("CRC32 table checks passed: standard vector, streaming and empty input");
    return 0;
#endif
}
