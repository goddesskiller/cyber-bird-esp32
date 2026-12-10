#include "board_power.h"

#include <Wire.h>
#include <XPowersLib.h>

#include "board_config.h"

static XPowersPMU s_power;
static bool s_ready = false;

bool boardPowerBegin() {
    s_ready = s_power.begin(Wire, AXP2101_SLAVE_ADDRESS, board::IIC_SDA, board::IIC_SCL);
    return s_ready;
}

void boardPowerShutdown() {
    if (s_ready) s_power.shutdown();
}
