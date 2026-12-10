#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

class FsFile {
public:
    FsFile() : valid_(true), position_(0) {}
    explicit FsFile(const std::vector<uint8_t>& bytes) : valid_(true), bytes_(bytes), position_(0) {}

    int read(void* destination, size_t length) {
        if (position_ >= bytes_.size()) return 0;
        const size_t available = bytes_.size() - position_;
        const size_t actual = length < available ? length : available;
        std::memcpy(destination, bytes_.data() + position_, actual);
        position_ += actual;
        return static_cast<int>(actual);
    }

    bool seek(uint32_t position) {
        if (position > bytes_.size()) return false;
        position_ = position;
        return true;
    }

    uint32_t fileSize() const { return static_cast<uint32_t>(bytes_.size()); }
    explicit operator bool() const { return valid_; }

private:
    bool valid_;
    std::vector<uint8_t> bytes_;
    size_t position_;
};
