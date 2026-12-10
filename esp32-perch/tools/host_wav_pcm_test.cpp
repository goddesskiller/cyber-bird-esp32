#include "wav_pcm.h"

#include <fstream>
#include <iostream>
#include <iterator>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 3) return 64;
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    FsFile file(bytes);
    WavDataInfo info;
    const uint32_t expected = static_cast<uint32_t>(std::stoul(argv[2]));
    if (!wavPcmReadInfo(file, expected, info)) return 2;
    std::cout << "offset=" << info.dataOffset << " bytes=" << info.dataBytes
              << " channels=" << info.channels
              << " frames=" << info.dataBytes / (info.channels * 2) << "\n";
    return 0;
}
