#include "board_power.h"

#include <Wire.h>
#include <XPowersLib.h>

#include "board_config.h"

static XPowersPMU s_power;
static bool s_ready = false;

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
        delay(30);
    }
    return s_ready;
}

void boardPowerShutdown() {
    if (s_ready) s_power.shutdown();
}
