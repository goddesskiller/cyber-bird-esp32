#pragma once

#include <stddef.h>
#include <stdint.h>

uint32_t crc32Update(uint32_t crc, const uint8_t* data, size_t length);
