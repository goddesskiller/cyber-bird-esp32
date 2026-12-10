/* guard.h — Anti-addiction & eye-care protection for Pocket Tank (赛博鱼缸)
 *
 * Shared across PC simulator and all ESP32-S3 boards (common/), persisted via
 * an independent NVS/file blob ("guard") so SAVE LAYOUT LOCK is untouched.
 *
 * Rules:
 *  - First boot (unconfigured): shows parent setup screen — set a 4-digit PIN
 *    (with confirm) to enable 10-min limit, OR tap "暂不设置（跳过）" to disable.
 *  - Continuous play limit: 10 minutes (600 s) -> automatic lights-out + sleep,
 *    requiring 1 hour (3600 s) rest OR 4-digit parent PIN to unlock.
 *  - Anti-bypass: play_s is persisted periodically and on sleep; only resting
 *    >= 60 minutes (3600 s) resets play_s (short PWR off/on or reboot won't reset).
 *  - Wrong PIN cooldown: 3 s on wrong PIN (10 s after 3+ consecutive failures).
 *  - Nighttime curfew (toggleable): 22:00 - 07:00 -> automatic lights-out + sleep.
 *  - Parent management: inside the hidden ADVANCED page (BOOT 5s + tap in Settings);
 *    disabling or changing PIN requires verifying the existing PIN first.
 */
#ifndef POCKET_TANK_GUARD_H
#define POCKET_TANK_GUARD_H

#include "tank.h"
#include <stdbool.h>
#include <stdint.h>

#define GUARD_LIMIT_S       600   /* 10 minutes continuous play */
#define GUARD_REST_S        3600  /* 1 hour mandatory rest / sleep-reset threshold */
#define GUARD_SAVE_EVERY_S  30    /* persist play_s every 30 s to prevent reboot bypass */
#define GUARD_NIGHT_START_H 22
#define GUARD_NIGHT_END_H   7

enum {
    GUARD_REASON_NONE  = 0,
    GUARD_REASON_TIME  = 1,   /* 10-minute session limit reached */
    GUARD_REASON_NIGHT = 2,   /* 22:00 - 07:00 nighttime curfew */
};

enum {
    GUARD_UI_NONE     = 0,
    GUARD_UI_SETUP    = 1,    /* First-boot parent setup (set PIN or skip) */
    GUARD_UI_LOCK     = 2,    /* Full-screen eye-care rest / night lock */
    GUARD_UI_PIN      = 3,    /* 3x4 parent PIN keypad (verify / set / confirm) */
    GUARD_UI_SETTINGS = 4,    /* Parent settings (inside Advanced) */
};

void guard_boot(int64_t now_unix);
void guard_tick(tank_t *t, float dt, int64_t now_unix, bool awake);
/* Call right before entering hardware sleep so play_s & timestamp are persisted. */
void guard_on_sleep(int64_t now_unix);

bool guard_active(void);
bool guard_locked(void);
bool guard_take_sleep_req(void);

/* Entry from hidden ADVANCED page (verifies old PIN if enabled, else sets new PIN). */
void guard_open_settings(void);
void guard_close_ui(void);

/* Touch handler (tank coordinates). Returns true when guard owns the screen. */
bool guard_touch(tank_t *t, float x, float y, bool down, int64_t now_unix);
/* Draws active guard screen (setup / lock / PIN keypad / settings). */
void render_guard(uint16_t *fb, int stride);

/* Inspection & configuration helpers (also used by automated tests) */
bool guard_is_configured(void);
bool guard_is_enabled(void);
bool guard_is_night_on(void);
int  guard_reason(void);
int  guard_ui_mode(void);
int  guard_rest_left_s(int64_t now_unix);
int  guard_play_used_s(void);
int  guard_play_left_s(void);
float guard_cooldown_s(void);
const char *guard_pin(void);
void guard_skip_setup(void);
void guard_set_enabled(bool on);
void guard_set_night(bool on);
void guard_set_pin(const char pin[4]);

#endif
