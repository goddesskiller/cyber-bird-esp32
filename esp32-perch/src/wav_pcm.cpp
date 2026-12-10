#include "wav_pcm.h"

#include <string.h>

namespace {
uint16_t little16(const uint8_t* data) {
    return (uint16_t)data[0] | ((uint16_t)data[1] << 8);
}

uint32_t little32(const uint8_t* data) {
    return (uint32_t)data[0] | ((uint32_t)data[1] << 8) |
           ((uint32_t)data[2] << 16) | ((uint32_t)data[3] << 24);
}

bool readExact(FsFile& file, void* destination, size_t bytes) {
    uint8_t* output = (uint8_t*)destination;
    while (bytes) {
        const int actual = file.read(output, bytes);
        if (actual <= 0 || (size_t)actual != bytes) return false;
        output += actual;
        bytes -= actual;
    }
    return true;
}
}

bool wavPcmReadInfo(FsFile& file, uint32_t expectedFrames, WavDataInfo& info) {
    info = WavDataInfo{};
    if (!file || !file.seek(0)) return false;
    uint8_t riff[12];
    if (!readExact(file, riff, sizeof(riff)) || memcmp(riff, "RIFF", 4) ||
        memcmp(riff + 8, "WAVE", 4)) return false;

    const uint32_t fileSize = file.fileSize();
    uint32_t offset = sizeof(riff);
    bool formatValid = false;
    while ((uint64_t)offset + 8 <= fileSize) {
        uint8_t chunk[8];
        if (!file.seek(offset) || !readExact(file, chunk, sizeof(chunk))) return false;
        const uint32_t chunkBytes = little32(chunk + 4);
        offset += sizeof(chunk);
        if ((uint64_t)offset + chunkBytes > fileSize) return false;
        if (!memcmp(chunk, "fmt ", 4)) {
            if (chunkBytes < 16) return false;
            uint8_t format[16];
            if (!readExact(file, format, sizeof(format))) return false;
            const uint16_t channels = little16(format + 2);
            formatValid = little16(format) == 1 && (channels == 1 || channels == 2) &&
                little32(format + 4) == 22050 && little16(format + 14) == 16;
            if (!formatValid) return false;
            info.channels = channels;
        } else if (!memcmp(chunk, "data", 4)) {
            const uint16_t frameBytes = info.channels * 2;
            if (!formatValid || !chunkBytes || chunkBytes % frameBytes) return false;
            const uint32_t frames = chunkBytes / frameBytes;
            if (expectedFrames && frames != expectedFrames) return false;
            info.dataOffset = offset;
            info.dataBytes = chunkBytes;
            return file.seek(offset);
        }
        const uint64_t next = (uint64_t)offset + chunkBytes + (chunkBytes & 1);
        if (next > fileSize || next > UINT32_MAX) return false;
        offset = (uint32_t)next;
    }
    return false;
}
