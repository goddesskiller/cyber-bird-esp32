#pragma once

#include <cstddef>
#include <cstdlib>

#define MALLOC_CAP_SPIRAM 1u
#define MALLOC_CAP_8BIT 4u

inline void* heap_caps_malloc(size_t size, uint32_t) {
    return std::malloc(size);
}
