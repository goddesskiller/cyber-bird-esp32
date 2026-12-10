// Lyrebird + BirdNET on Waveshare ESP32-S3-Touch-AMOLED-2.16.
#include <Arduino.h>

#include "app_birdnet.h"
#if PERCH_DUAL_MODE
#include "app_dual_mode.h"
#endif
#include "audio.h"
#include "board_power.h"
#include "buttons.h"
#include "chorus.h"
#include "display.h"
#include "chinese_text.h"
#if LYREBIRD_FONT_UPLOAD
#include "font_receiver.h"
#endif
#include "ui.h"

void setup() {
    Serial.setRxBufferSize(4096);
#if LYREBIRD_RADAR_PREVIEW
    Serial.begin(460800);
#else
    Serial.begin(115200);
#endif
    Serial.println("Lyrebird + BirdNET starting on Waveshare ESP32-S3-Touch-AMOLED-2.16");

    if (!boardDisplayBegin()) Serial.println("display: CO5300 init failed");
    if (!boardPowerBegin()) Serial.println("power: AXP2101 not found; shutdown disabled");

    chineseTextBegin();
#if LYREBIRD_FONT_UPLOAD
    fontReceiverRun();
#endif
    uiInit();
    audioInit();
    chorusInit();
#if PERCH_DUAL_MODE
    appDualModeSetup();
#else
    appBirdnetSetup();
#endif
}

void loop() {
#if PERCH_DUAL_MODE
    appDualModeLoop();
#else
    appBirdnetLoop();
#endif
}
