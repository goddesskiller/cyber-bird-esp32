#include "board_power.h"

#include <Wire.h>
#include <XPowersLib.h>

#include "board_config.h"

static XPowersPMU s_power;
static bool s_ready = false;

static int axpReadReg(uint8_t reg) {
    Wire.beginTransmission(AXP2101_SLAVE_ADDRESS);
    Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return -1;
    if (Wire.requestFrom((uint8_t)AXP2101_SLAVE_ADDRESS, (uint8_t)1) != 1) return -1;
    return Wire.read();
}

static bool axpWriteReg(uint8_t reg, uint8_t val) {
    Wire.beginTransmission(AXP2101_SLAVE_ADDRESS);
    Wire.write(reg);
    Wire.write(val);
    return Wire.endTransmission() == 0;
}

bool boardPowerBegin() {
    Wire.begin(board::IIC_SDA, board::IIC_SCL);
    s_ready = s_power.begin(Wire, AXP2101_SLAVE_ADDRESS, board::IIC_SDA, board::IIC_SCL);
    if (s_ready) {
        // Restore AXP2101 LDO rails (e.g. if another firmware such as Cyber Fish Tank
        // trimmed ALDO1/ALDO2/ALDO3/ALDO4/BLDO1/BLDO2 while the battery kept PMIC state).
        s_power.setALDO1Voltage(3300);
        s_power.enableALDO1();
        s_power.setALDO2Voltage(3300);
        s_power.enableALDO2();
        s_power.setALDO3Voltage(3300);
        s_power.enableALDO3();
        s_power.setALDO4Voltage(3300);
        s_power.enableALDO4();
        s_power.setBLDO1Voltage(1800);
        s_power.enableBLDO1();
        s_power.setBLDO2Voltage(3300);
        s_power.enableBLDO2();
        s_power.enableBattDetection();
        s_power.enableBattVoltageMeasure();
        s_power.enableVbusVoltageMeasure();
        // 启用 AXP2101 PWR 键短按中断（REG 0x41 bit3），并清除开机按键残留标志
        const int en41 = axpReadReg(0x41);
        if (en41 >= 0) axpWriteReg(0x41, (uint8_t)(en41 | 0x08));
        axpWriteReg(0x48, 0xFF);
        axpWriteReg(0x49, 0xFF);
        axpWriteReg(0x4A, 0xFF);
        delay(30);
    }
    return s_ready;
}

void boardPowerShutdown() {
    if (s_ready) s_power.shutdown();
}

bool boardPowerTakeShortPress() {
    if (!s_ready) return false;
    static uint32_t s_lastPollMs = 0;
    const uint32_t now = millis();
    if (now - s_lastPollMs < 80) return false;  // 80ms 节流轮询，不占 I2C
    s_lastPollMs = now;
    const int st = axpReadReg(0x49);
    if (st < 0) return false;
    if (st & 0x08) {
        axpWriteReg(0x49, 0xFF);
        return true;
    }
    return false;
}

int boardPowerBatteryPercent() {
    if (!s_ready) return -1;
    static uint32_t s_lastReadMs = 0;
    static int s_cachedPct = -1;
    const uint32_t now = millis();
    if (s_lastReadMs != 0 && (now - s_lastReadMs < 5000)) {
        return s_cachedPct;
    }
    s_lastReadMs = now;
    if (!s_power.isBatteryConnect()) {
        s_cachedPct = -1;
        return -1;
    }
    int pct = s_power.getBatteryPercent();
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    s_cachedPct = pct;
    return s_cachedPct;
}

bool boardPowerIsCharging() {
    if (!s_ready) return false;
    static uint32_t s_lastChgMs = 0;
    static bool s_cachedChg = false;
    const uint32_t now = millis();
    if (s_lastChgMs != 0 && (now - s_lastChgMs < 5000)) {
        return s_cachedChg;
    }
    s_lastChgMs = now;
    s_cachedChg = s_power.isCharging();
    return s_cachedChg;
}
