#pragma once

#include <SdFat.h>
#include <stdint.h>

struct WavDataInfo {
    uint32_t dataOffset = 0;
    uint32_t dataBytes = 0;
    uint16_t channels = 2;
};

bool wavPcmReadInfo(FsFile& file, uint32_t expectedFrames, WavDataInfo& info);
