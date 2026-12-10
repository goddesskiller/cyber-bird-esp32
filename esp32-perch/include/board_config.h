#pragma once

#include <stdint.h>

namespace board {
constexpr int8_t LCD_SDIO0 = 4;
constexpr int8_t LCD_SDIO1 = 5;
constexpr int8_t LCD_SDIO2 = 6;
constexpr int8_t LCD_SDIO3 = 7;
constexpr int8_t LCD_SCLK = 38;
constexpr int8_t LCD_RESET = 39;
constexpr int8_t LCD_CS = 12;
constexpr int16_t LCD_WIDTH = 480;
constexpr int16_t LCD_HEIGHT = 480;

constexpr int8_t IIC_SDA = 15;
constexpr int8_t IIC_SCL = 14;
constexpr int8_t TP_INT = 11;
constexpr int8_t TP_RST = 40;

constexpr int8_t I2S_MCLK = 42;
constexpr int8_t I2S_BCLK = 9;
constexpr int8_t I2S_LRCK = 45;
constexpr int8_t I2S_DOUT = 8;
constexpr int8_t I2S_DIN = 10;
constexpr int8_t PA_CTRL = 46;

constexpr int8_t SD_SCK = 2;
constexpr int8_t SD_MISO = 3;
constexpr int8_t SD_MOSI = 1;
constexpr int8_t SD_CS = 41;
}
