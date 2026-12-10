#include "crc32.h"

namespace {
uint32_t s_table[256];
bool s_ready = false;

void prepareTable() {
    for (uint32_t value = 0; value < 256; value++) {
        uint32_t crc = value;
        for (uint8_t bit = 0; bit < 8; bit++) {
            crc = (crc >> 1) ^ (0xEDB88320 & (-(int32_t)(crc & 1)));
        }
        s_table[value] = crc;
    }
    s_ready = true;
}
}

uint32_t crc32Update(uint32_t crc, const uint8_t* data, size_t length) {
    if (!s_ready) prepareTable();
    crc = ~crc;
    while (length--) {
        crc = (crc >> 8) ^ s_table[(crc ^ *data++) & 0xff];
    }
    return ~crc;
}
