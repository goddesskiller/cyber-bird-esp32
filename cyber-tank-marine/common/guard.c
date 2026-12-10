/* guard.c — Anti-addiction & eye-care protection for Pocket Tank (赛博鱼缸) */
#include "guard.h"
#include "progression.h"
#include "render.h"
#include "tank_events.h"
#include <stdio.h>
#include <string.h>
#include <time.h>

#define GUARD_MAGIC       0x47524432u /* "GRD2" */
#define GUARD_BLOB_KEY    "guard"
#define GUARD_VALID_UNIX  1700000000LL

typedef struct {
    uint32_t magic;
    uint8_t  configured;           /* 0 = never set up (show first-boot prompt), 1 = configured/skipped */
    uint8_t  enabled;              /* 1 = 10-min anti-addiction active */
    uint8_t  night_on;             /* 1 = 22:00-07:00 nighttime curfew active */
    uint8_t  reason;               /* GUARD_REASON_* */
    uint8_t  has_pin;              /* 1 = parent PIN has been set */
    uint8_t  pad0[3];
    char     pin[4];
    int64_t  rest_until_unix;      /* unix timestamp when 1 h rest expires */
    int64_t  night_override_until; /* temporary parent unlock during curfew */
    int64_t  last_active_unix;     /* last active timestamp (anti-sleep/reboot bypass) */
    uint32_t play_used_s;          /* persisted continuous play seconds */
    uint32_t rest_left_s;          /* fallback rest seconds when RTC unset */
} guard_blob_t;

enum {
    PIN_ACT_UNLOCK        = 0, /* verify PIN to unlock lock screen */
    PIN_ACT_SETTINGS      = 1, /* verify old PIN to enter guard settings */
    PIN_ACT_SETUP_NEW     = 2, /* first-boot: enter new 4-digit PIN */
    PIN_ACT_SETUP_CONFIRM = 3, /* first-boot: confirm new 4-digit PIN */
    PIN_ACT_CHANGE_NEW    = 4, /* settings: enter new 4-digit PIN */
    PIN_ACT_CHANGE_CONFIRM= 5, /* settings: confirm new 4-digit PIN */
};

static guard_blob_t g_cfg;
static bool    g_booted;
static bool    g_locked;
static bool    g_sleep_req;
static int     g_ui = GUARD_UI_NONE;
static int     g_pin_act = PIN_ACT_UNLOCK;
static char    g_pin_buf[5];
static char    g_pin_first[5];
static int     g_pin_len;
static bool    g_pin_err;
static bool    g_pin_mismatch;
static int     g_pin_fails;
static float   g_cooldown_s;
static bool    g_pin_saved_msg;
static float   g_play_s;
static float   g_save_accum_s;
static float   g_rest_left_f;
static int64_t g_last_unix;
static bool    g_down;
static float   g_px, g_py;

static void guard_defaults(void) {
    memset(&g_cfg, 0, sizeof g_cfg);
    g_cfg.magic = GUARD_MAGIC;
    g_cfg.configured = 0;
    g_cfg.enabled = 0;
    g_cfg.night_on = 1;
    g_cfg.reason = GUARD_REASON_NONE;
    g_cfg.has_pin = 0;
    memcpy(g_cfg.pin, "1234", 4);
}

static void guard_save(void) {
    g_cfg.magic = GUARD_MAGIC;
    g_cfg.play_used_s = g_play_s > 0 ? (uint32_t)g_play_s : 0;
    g_cfg.rest_left_s = g_rest_left_f > 0 ? (uint32_t)g_rest_left_f : 0;
    if (g_last_unix >= GUARD_VALID_UNIX) g_cfg.last_active_unix = g_last_unix;
    persist_port_blob_save(GUARD_BLOB_KEY, &g_cfg, sizeof g_cfg);
}

static bool is_night_hour(int64_t now_unix) {
    if (now_unix < GUARD_VALID_UNIX) return false;
    time_t tt = (time_t)now_unix;
    struct tm lt;
#ifdef _WIN32
    if (localtime_s(&lt, &tt) != 0) return false;
#else
    if (!localtime_r(&tt, &lt)) return false;
#endif
    return lt.tm_hour >= GUARD_NIGHT_START_H || lt.tm_hour < GUARD_NIGHT_END_H;
}

static int calc_rest_left(int64_t now_unix) {
    if (!g_locked || g_cfg.reason != GUARD_REASON_TIME) return 0;
    if (now_unix >= GUARD_VALID_UNIX && g_cfg.rest_until_unix >= GUARD_VALID_UNIX) {
        int64_t d = g_cfg.rest_until_unix - now_unix;
        return d > 0 ? (int)d : 0;
    }
    return g_rest_left_f > 0 ? (int)(g_rest_left_f + 0.5f) : 0;
}

static void guard_set_light(tank_t *t, bool on) {
    if (!t) return;
    t->light_override = true;
    t->light_on = on;
    t->night = on ? 0 : 1;
}

static void enter_lock(tank_t *t, int reason, int64_t now_unix, bool request_sleep) {
    g_locked = true;
    g_cfg.reason = (uint8_t)reason;
    g_play_s = 0;
    g_save_accum_s = 0;
    if (reason == GUARD_REASON_TIME) {
        g_rest_left_f = (float)GUARD_REST_S;
        g_cfg.rest_until_unix = now_unix >= GUARD_VALID_UNIX ? now_unix + GUARD_REST_S : 0;
    } else {
        g_rest_left_f = 0;
        g_cfg.rest_until_unix = 0;
    }
    g_ui = GUARD_UI_LOCK;
    g_pin_len = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
    if (t) guard_set_light(t, false);
    if (request_sleep) g_sleep_req = true;
    guard_save();
}

static void unlock_now(tank_t *t, int64_t now_unix) {
    g_locked = false;
    g_cfg.reason = GUARD_REASON_NONE;
    g_cfg.rest_until_unix = 0;
    g_rest_left_f = 0;
    g_play_s = 0;
    g_save_accum_s = 0;
    g_pin_fails = 0;
    g_cooldown_s = 0;
    if (now_unix >= GUARD_VALID_UNIX && is_night_hour(now_unix)) {
        g_cfg.night_override_until = now_unix + GUARD_LIMIT_S;
    }
    g_ui = GUARD_UI_NONE;
    g_pin_len = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
    if (t) guard_set_light(t, true);
    tank_emit(TEV_CONFIRM, -1);
    guard_save();
}

void guard_boot(int64_t now_unix) {
    guard_defaults();
    g_locked = false;
    g_sleep_req = false;
    g_ui = GUARD_UI_NONE;
    g_play_s = 0;
    g_save_accum_s = 0;
    g_rest_left_f = 0;
    g_pin_len = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
    g_pin_fails = 0;
    g_cooldown_s = 0;
    g_pin_saved_msg = false;
    g_last_unix = now_unix;

    guard_blob_t b;
    size_t got = 0;
    if (persist_port_blob_load(GUARD_BLOB_KEY, &b, sizeof b, &got) && got == sizeof b && b.magic == GUARD_MAGIC) {
        g_cfg = b;
        bool ok = true;
        for (int i = 0; i < 4; i++) if (g_cfg.pin[i] < '0' || g_cfg.pin[i] > '9') ok = false;
        if (!ok) memcpy(g_cfg.pin, "1234", 4);
    }

    /* First boot: prompt parent to set PIN or skip */
    if (!g_cfg.configured) {
        g_ui = GUARD_UI_SETUP;
        g_booted = true;
        return;
    }

    if (g_cfg.enabled) {
        /* Anti-bypass: only reset play_used_s if device slept/off for >= 60 minutes */
        if (now_unix >= GUARD_VALID_UNIX && g_cfg.last_active_unix >= GUARD_VALID_UNIX) {
            int64_t away = now_unix - g_cfg.last_active_unix;
            if (away >= GUARD_REST_S) g_play_s = 0;
            else g_play_s = (float)g_cfg.play_used_s;
        } else {
            g_play_s = (float)g_cfg.play_used_s;
        }
        if (g_play_s > (float)GUARD_LIMIT_S) g_play_s = (float)GUARD_LIMIT_S;

        if (g_cfg.reason == GUARD_REASON_TIME) {
            int left = 0;
            if (now_unix >= GUARD_VALID_UNIX && g_cfg.rest_until_unix >= GUARD_VALID_UNIX) {
                int64_t d = g_cfg.rest_until_unix - now_unix;
                left = d > 0 ? (int)d : 0;
            } else {
                left = (int)g_cfg.rest_left_s;
            }
            if (left > 0) {
                g_locked = true;
                g_rest_left_f = (float)left;
                g_ui = GUARD_UI_LOCK;
            } else {
                g_cfg.reason = GUARD_REASON_NONE;
                g_cfg.rest_until_unix = 0;
                g_play_s = 0;
                guard_save();
            }
        }
        if (!g_locked && g_cfg.night_on && is_night_hour(now_unix) && now_unix >= g_cfg.night_override_until) {
            g_locked = true;
            g_cfg.reason = GUARD_REASON_NIGHT;
            g_ui = GUARD_UI_LOCK;
        }
    }
    g_booted = true;
}

void guard_on_sleep(int64_t now_unix) {
    if (!g_booted) return;
    if (now_unix >= GUARD_VALID_UNIX) g_last_unix = now_unix;
    if (g_cfg.configured && g_cfg.enabled) guard_save();
}

void guard_tick(tank_t *t, float dt, int64_t now_unix, bool awake) {
    if (!g_booted) guard_boot(now_unix);
    if (dt < 0 || dt > 10.0f) dt = 0;
    g_last_unix = now_unix;

    if (g_cooldown_s > 0) {
        g_cooldown_s -= dt;
        if (g_cooldown_s < 0) g_cooldown_s = 0;
    }

    if (!g_cfg.configured || !g_cfg.enabled) {
        if (g_locked) {
            g_locked = false;
            g_cfg.reason = GUARD_REASON_NONE;
            if (g_ui == GUARD_UI_LOCK) g_ui = GUARD_UI_NONE;
        }
        return;
    }

    if (g_locked) {
        if (g_cfg.reason == GUARD_REASON_TIME) {
            if (g_rest_left_f > 0) g_rest_left_f -= dt;
            if (g_rest_left_f < 0) g_rest_left_f = 0;
            if (calc_rest_left(now_unix) <= 0) {
                if (g_cfg.night_on && is_night_hour(now_unix) && now_unix >= g_cfg.night_override_until) {
                    g_cfg.reason = GUARD_REASON_NIGHT;
                    guard_save();
                } else {
                    unlock_now(t, now_unix);
                }
            }
        } else if (g_cfg.reason == GUARD_REASON_NIGHT) {
            if (!g_cfg.night_on || !is_night_hour(now_unix)) {
                unlock_now(t, now_unix);
            }
        }
        return;
    }

    if (g_cfg.night_on && is_night_hour(now_unix) && now_unix >= g_cfg.night_override_until) {
        enter_lock(t, GUARD_REASON_NIGHT, now_unix, true);
        return;
    }

    if (awake && g_ui == GUARD_UI_NONE) {
        g_play_s += dt;
        g_save_accum_s += dt;
        if (g_play_s >= (float)GUARD_LIMIT_S) {
            enter_lock(t, GUARD_REASON_TIME, now_unix, true);
        } else if (g_save_accum_s >= (float)GUARD_SAVE_EVERY_S) {
            g_save_accum_s = 0;
            guard_save();
        }
    }
}

bool guard_active(void) { return g_ui != GUARD_UI_NONE; }
bool guard_locked(void) { return g_locked; }
bool guard_take_sleep_req(void) { bool r = g_sleep_req; g_sleep_req = false; return r; }

void guard_open_settings(void) {
    if (!g_booted) guard_boot(0);
    g_pin_len = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
    g_pin_saved_msg = false;
    if (g_cfg.enabled && g_cfg.has_pin) {
        /* Require verifying old PIN before modifying or disabling */
        g_pin_act = PIN_ACT_SETTINGS;
        g_ui = GUARD_UI_PIN;
    } else if (!g_cfg.has_pin) {
        /* Never set a PIN yet: prompt to set a 4-digit PIN */
        g_pin_act = PIN_ACT_CHANGE_NEW;
        g_ui = GUARD_UI_PIN;
    } else {
        g_ui = GUARD_UI_SETTINGS;
    }
}

void guard_close_ui(void) {
    g_ui = g_locked ? GUARD_UI_LOCK : GUARD_UI_NONE;
    g_pin_len = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
}

void guard_skip_setup(void) {
    g_cfg.configured = 1;
    g_cfg.enabled = 0;
    g_cfg.reason = GUARD_REASON_NONE;
    g_locked = false;
    g_ui = GUARD_UI_NONE;
    guard_save();
}

/* ---- Geometry helpers (page coordinates) ---- */
static bool in_box(float x, float y, int bx, int by, int bw, int bh) {
    float px = x - PAGE_X, py = y - PAGE_Y;
    return px >= bx && px < bx + bw && py >= by && py < by + bh;
}

#define GCX          (PAGE_W / 2)
#define GLOCK_BTN_W  176
#define GLOCK_BTN_H  40
#define GLOCK_Y_BTN1 214
#define GLOCK_Y_BTN2 268

#define GPIN_KW      78
#define GPIN_KH      40
#define GPIN_GX      12
#define GPIN_GY      10
#define GPIN_X0      (GCX - (3 * GPIN_KW + 2 * GPIN_GX) / 2)
#define GPIN_Y0      126

#define GSET_X       42
#define GSET_SEG_W   68
#define GSET_SEG_H   32

static void pin_push(tank_t *t, char digit, int64_t now_unix) {
    if (g_cooldown_s > 0 || g_pin_len >= 4) return;
    g_pin_buf[g_pin_len++] = digit;
    g_pin_buf[g_pin_len] = 0;
    g_pin_err = false;
    g_pin_mismatch = false;
    tank_emit(TEV_WHEEL_TICK, -1);
    if (g_pin_len < 4) return;

    if (g_pin_act == PIN_ACT_SETUP_NEW || g_pin_act == PIN_ACT_CHANGE_NEW) {
        memcpy(g_pin_first, g_pin_buf, 5);
        g_pin_len = 0;
        g_pin_act = (g_pin_act == PIN_ACT_SETUP_NEW) ? PIN_ACT_SETUP_CONFIRM : PIN_ACT_CHANGE_CONFIRM;
        tank_emit(TEV_CONFIRM, -1);
        return;
    }

    if (g_pin_act == PIN_ACT_SETUP_CONFIRM || g_pin_act == PIN_ACT_CHANGE_CONFIRM) {
        if (memcmp(g_pin_buf, g_pin_first, 4) == 0) {
            memcpy(g_cfg.pin, g_pin_buf, 4);
            g_cfg.has_pin = 1;
            g_cfg.configured = 1;
            g_cfg.enabled = 1;
            g_play_s = 0;
            g_pin_len = 0;
            guard_save();
            tank_emit(TEV_CONFIRM, -1);
            if (g_pin_act == PIN_ACT_SETUP_CONFIRM) {
                g_ui = GUARD_UI_NONE;
            } else {
                g_pin_saved_msg = true;
                g_ui = GUARD_UI_SETTINGS;
            }
        } else {
            g_pin_len = 0;
            g_pin_mismatch = true;
            g_pin_act = (g_pin_act == PIN_ACT_SETUP_CONFIRM) ? PIN_ACT_SETUP_NEW : PIN_ACT_CHANGE_NEW;
            tank_emit(TEV_SPOOK, -1);
        }
        return;
    }

    /* Verification: PIN_ACT_UNLOCK or PIN_ACT_SETTINGS */
    if (memcmp(g_pin_buf, g_cfg.pin, 4) == 0) {
        g_pin_len = 0;
        g_pin_fails = 0;
        g_cooldown_s = 0;
        if (g_pin_act == PIN_ACT_UNLOCK) {
            unlock_now(t, now_unix);
        } else {
            g_ui = GUARD_UI_SETTINGS;
            g_pin_saved_msg = false;
            tank_emit(TEV_CONFIRM, -1);
        }
    } else {
        g_pin_len = 0;
        g_pin_err = true;
        g_pin_fails++;
        g_cooldown_s = g_pin_fails >= 3 ? 10.0f : 3.0f;
        tank_emit(TEV_SPOOK, -1);
    }
}

static void handle_tap(tank_t *t, float x, float y, int64_t now_unix) {
    if (g_ui == GUARD_UI_SETUP) {
        if (in_box(x, y, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN1, GLOCK_BTN_W, GLOCK_BTN_H)) {
            g_pin_act = PIN_ACT_SETUP_NEW;
            g_pin_len = 0;
            g_pin_err = false;
            g_pin_mismatch = false;
            g_ui = GUARD_UI_PIN;
            tank_emit(TEV_WHEEL_TICK, -1);
        } else if (in_box(x, y, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN2, GLOCK_BTN_W, GLOCK_BTN_H)) {
            guard_skip_setup();
            tank_emit(TEV_CONFIRM, -1);
        }
        return;
    }

    if (g_ui == GUARD_UI_LOCK) {
        if (in_box(x, y, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN1, GLOCK_BTN_W, GLOCK_BTN_H)) {
            g_pin_act = PIN_ACT_UNLOCK;
            g_pin_len = 0;
            g_pin_err = false;
            g_ui = GUARD_UI_PIN;
            tank_emit(TEV_WHEEL_TICK, -1);
        } else if (in_box(x, y, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN2, GLOCK_BTN_W, GLOCK_BTN_H)) {
            g_sleep_req = true;
            if (t) guard_set_light(t, false);
        }
        return;
    }

    if (g_ui == GUARD_UI_PIN) {
        static const char KEYS[4][3] = {
            { '1', '2', '3' },
            { '4', '5', '6' },
            { '7', '8', '9' },
            { 'C', '0', 'B' },
        };
        for (int r = 0; r < 4; r++) {
            for (int c = 0; c < 3; c++) {
                int bx = GPIN_X0 + c * (GPIN_KW + GPIN_GX);
                int by = GPIN_Y0 + r * (GPIN_KH + GPIN_GY);
                if (in_box(x, y, bx, by, GPIN_KW, GPIN_KH)) {
                    char k = KEYS[r][c];
                    if (k == 'B') {
                        g_pin_len = 0; g_pin_err = false; g_pin_mismatch = false;
                        if (g_pin_act == PIN_ACT_SETUP_NEW || g_pin_act == PIN_ACT_SETUP_CONFIRM) g_ui = GUARD_UI_SETUP;
                        else if (g_pin_act == PIN_ACT_CHANGE_NEW || g_pin_act == PIN_ACT_CHANGE_CONFIRM) g_ui = g_cfg.has_pin ? GUARD_UI_SETTINGS : GUARD_UI_NONE;
                        else g_ui = g_locked ? GUARD_UI_LOCK : GUARD_UI_NONE;
                        tank_emit(TEV_WHEEL_TICK, -1);
                    } else if (g_cooldown_s > 0) {
                        tank_emit(TEV_SPOOK, -1);
                    } else if (k == 'C') {
                        g_pin_len = 0; g_pin_err = false; g_pin_mismatch = false;
                        tank_emit(TEV_WHEEL_TICK, -1);
                    } else {
                        pin_push(t, k, now_unix);
                    }
                    return;
                }
            }
        }
        return;
    }

    if (g_ui == GUARD_UI_SETTINGS) {
        int rx = PAGE_W - 42 - 2 * GSET_SEG_W - 8;
        if (in_box(x, y, rx, 84, GSET_SEG_W, GSET_SEG_H)) {
            g_cfg.enabled = 1; g_cfg.configured = 1; g_pin_saved_msg = false; guard_save(); tank_emit(TEV_CONFIRM, -1); return;
        }
        if (in_box(x, y, rx + GSET_SEG_W + 8, 84, GSET_SEG_W, GSET_SEG_H)) {
            g_cfg.enabled = 0; g_cfg.configured = 1; g_locked = false; g_cfg.reason = GUARD_REASON_NONE; g_play_s = 0;
            g_pin_saved_msg = false; guard_save(); tank_emit(TEV_WHEEL_TICK, -1); return;
        }
        if (in_box(x, y, rx, 152, GSET_SEG_W, GSET_SEG_H)) {
            g_cfg.night_on = 1; g_pin_saved_msg = false; guard_save(); tank_emit(TEV_CONFIRM, -1); return;
        }
        if (in_box(x, y, rx + GSET_SEG_W + 8, 152, GSET_SEG_W, GSET_SEG_H)) {
            g_cfg.night_on = 0; g_pin_saved_msg = false; guard_save(); tank_emit(TEV_WHEEL_TICK, -1); return;
        }
        if (in_box(x, y, GCX - 84, 224, 168, 36)) {
            g_pin_act = PIN_ACT_CHANGE_NEW;
            g_pin_len = 0; g_pin_err = false; g_pin_mismatch = false;
            g_ui = GUARD_UI_PIN;
            tank_emit(TEV_WHEEL_TICK, -1);
            return;
        }
        if (in_box(x, y, GCX - 64, 286, 128, 38)) {
            g_ui = GUARD_UI_NONE;
            tank_emit(TEV_CONFIRM, -1);
            return;
        }
    }
}

bool guard_touch(tank_t *t, float x, float y, bool down, int64_t now_unix) {
    if (g_ui == GUARD_UI_NONE) { g_down = false; return false; }
    if (down && !g_down) {
        g_px = x; g_py = y;
    } else if (!down && g_down) {
        float dx = x - g_px, dy = y - g_py;
        if (dx * dx + dy * dy < 32 * 32) handle_tap(t, x, y, now_unix);
    }
    g_down = down;
    return true;
}

static void g_text_c(uint16_t *fb, int stride, int cx, int y, int sc, uint32_t rgb, const char *s) {
    render_text(fb, stride, cx - render_text_w(s, sc) / 2, y, sc, rgb, s);
}

void render_guard(uint16_t *fb, int stride) {
    if (g_ui == GUARD_UI_NONE) return;
    render_rect(fb, stride, -PAGE_X, -PAGE_Y, TANK_W, TANK_H, 0x041218);
    render_rect_edge(fb, stride, 14, 14, PAGE_W - 28, PAGE_H - 28, 0x264854);

    if (g_ui == GUARD_UI_SETUP) {
        g_text_c(fb, stride, GCX, 42, 3, 0x9fd8e2, "家长防沉迷设置");
        g_text_c(fb, stride, GCX, 94, 2, 0xffffff, "连续游玩 10 分钟后自动关灯休眠");
        g_text_c(fb, stride, GCX, 122, 2, 0x9fd8e2, "需休息 1 小时或输入家长密码解锁");
        g_text_c(fb, stride, GCX, 152, 2, 0x7eaab5, "含夜间护眼时段（22:00 - 07:00）");
        g_text_c(fb, stride, GCX, 178, 2, 0x5c828e, "后续可在高级设置中随时修改");
        render_button(fb, stride, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN1, GLOCK_BTN_W, GLOCK_BTN_H, 0x163844, 0x9fd8e2, "设置 4 位家长密码", 2);
        render_button(fb, stride, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN2, GLOCK_BTN_W, GLOCK_BTN_H, 0x0d2129, 0x4c6e78, "暂不设置（跳过）", 2);
        return;
    }

    if (g_ui == GUARD_UI_LOCK) {
        bool night = g_cfg.reason == GUARD_REASON_NIGHT;
        g_text_c(fb, stride, GCX, 44, 3, 0x9fd8e2, night ? "小鱼睡觉啦" : "休息一下");
        g_text_c(fb, stride, GCX, 90, 2, 0xffffff, night ? "夜间护眼时段 22:00 - 07:00" : "已连续游玩 10 分钟，护眼休息中");
        if (night) {
            g_text_c(fb, stride, GCX, 124, 2, 0x7eaab5, "鱼缸已自动关灯进入休眠");
            g_text_c(fb, stride, GCX, 152, 2, 0x7eaab5, "明早 7 点自动唤醒小鱼");
        } else {
            int left = calc_rest_left(g_last_unix);
            int mm = left / 60, ss = left % 60;
            char line[48];
            snprintf(line, sizeof line, "剩余休息 %02d 分 %02d 秒", mm, ss);
            g_text_c(fb, stride, GCX, 128, 3, 0xffd166, line);
            g_text_c(fb, stride, GCX, 166, 2, 0x7eaab5, "满 1 小时自动解锁，或输入家长密码");
        }
        render_button(fb, stride, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN1, GLOCK_BTN_W, GLOCK_BTN_H, 0x163844, 0x9fd8e2, "输入家长密码解锁", 2);
        render_button(fb, stride, GCX - GLOCK_BTN_W / 2, GLOCK_Y_BTN2, GLOCK_BTN_W, GLOCK_BTN_H, 0x0d2129, 0x4c6e78, "继续休眠", 2);
        return;
    }

    if (g_ui == GUARD_UI_PIN) {
        const char *title =
            (g_pin_act == PIN_ACT_SETUP_NEW || g_pin_act == PIN_ACT_CHANGE_NEW) ? "设置 4 位家长密码" :
            (g_pin_act == PIN_ACT_SETUP_CONFIRM || g_pin_act == PIN_ACT_CHANGE_CONFIRM) ? "请再次输入确认" :
            (g_pin_act == PIN_ACT_SETTINGS) ? "验证旧密码" : "输入家长密码解锁";
        g_text_c(fb, stride, GCX, 26, 3, 0xffffff, title);
        const int bw = 42, bh = 38, bg = 14;
        const int bx0 = GCX - (4 * bw + 3 * bg) / 2;
        for (int i = 0; i < 4; i++) {
            int bx = bx0 + i * (bw + bg);
            render_rect(fb, stride, bx, 60, bw, bh, 0x0b222b);
            render_rect_edge(fb, stride, bx, 60, bw, bh, i == g_pin_len ? 0x9fd8e2 : 0x355966);
            if (i < g_pin_len) g_text_c(fb, stride, bx + bw / 2, 70, 3, 0xffffff, "*");
        }
        if (g_cooldown_s > 0) {
            char msg[48];
            snprintf(msg, sizeof msg, "密码错误，请 %d 秒后重试", (int)(g_cooldown_s + 0.99f));
            g_text_c(fb, stride, GCX, 104, 2, 0xff6b6b, msg);
        } else if (g_pin_mismatch) {
            g_text_c(fb, stride, GCX, 104, 2, 0xff6b6b, "两次输入不一致，请重设");
        } else if (g_pin_err) {
            g_text_c(fb, stride, GCX, 104, 2, 0xff6b6b, "密码错误，请重试");
        } else {
            g_text_c(fb, stride, GCX, 104, 2, 0x6f98a3, "请输入 4 位数字密码");
        }
        static const char *const LABELS[4][3] = {
            { "1", "2", "3" },
            { "4", "5", "6" },
            { "7", "8", "9" },
            { "清除", "0", "返回" },
        };
        for (int r = 0; r < 4; r++) {
            for (int c = 0; c < 3; c++) {
                int bx = GPIN_X0 + c * (GPIN_KW + GPIN_GX);
                int by = GPIN_Y0 + r * (GPIN_KH + GPIN_GY);
                bool fn = (r == 3 && c != 1);
                bool dis = g_cooldown_s > 0 && !(r == 3 && c == 2);
                uint32_t bgc = dis ? 0x0a171c : fn ? 0x102730 : 0x183945;
                uint32_t edc = dis ? 0x263b42 : fn ? 0x5c828e : 0x9fd8e2;
                render_button(fb, stride, bx, by, GPIN_KW, GPIN_KH, bgc, edc, LABELS[r][c], fn ? 2 : 3);
            }
        }
        return;
    }

    if (g_ui == GUARD_UI_SETTINGS) {
        g_text_c(fb, stride, GCX, 30, 3, 0xffffff, "防沉迷护眼设置");
        int rx = PAGE_W - 42 - 2 * GSET_SEG_W - 8;
        render_text(fb, stride, GSET_X, 92, 2, 0xffffff, "防沉迷保护");
        render_button(fb, stride, rx, 84, GSET_SEG_W, GSET_SEG_H, g_cfg.enabled ? 0x9fd8e2 : 0x102730, 0x9fd8e2, "开", 2);
        render_button(fb, stride, rx + GSET_SEG_W + 8, 84, GSET_SEG_W, GSET_SEG_H, !g_cfg.enabled ? 0x9fd8e2 : 0x102730, 0x5c828e, "关", 2);
        render_text(fb, stride, GSET_X, 122, 2, 0x7eaab5, "连续玩 10 分钟后自动关灯休息 1 小时");

        render_text(fb, stride, GSET_X, 160, 2, 0xffffff, "夜间护眼");
        render_button(fb, stride, rx, 152, GSET_SEG_W, GSET_SEG_H, g_cfg.night_on ? 0x9fd8e2 : 0x102730, 0x9fd8e2, "开", 2);
        render_button(fb, stride, rx + GSET_SEG_W + 8, 152, GSET_SEG_W, GSET_SEG_H, !g_cfg.night_on ? 0x9fd8e2 : 0x102730, 0x5c828e, "关", 2);
        render_text(fb, stride, GSET_X, 190, 2, 0x7eaab5, "22:00 - 07:00 小鱼睡觉模式");

        render_button(fb, stride, GCX - 84, 224, 168, 36, 0x163844, 0x9fd8e2, "修改家长密码", 2);
        if (g_pin_saved_msg) {
            g_text_c(fb, stride, GCX, 266, 2, 0x8be28b, "新密码已保存");
        }
        render_button(fb, stride, GCX - 64, 286, 128, 38, 0x183945, 0x9fd8e2, "完成", 2);
    }
}

bool guard_is_configured(void) { return g_cfg.configured != 0; }
bool guard_is_enabled(void) { return g_cfg.enabled != 0; }
bool guard_is_night_on(void) { return g_cfg.night_on != 0; }
int  guard_reason(void) { return g_cfg.reason; }
int  guard_ui_mode(void) { return g_ui; }
int  guard_rest_left_s(int64_t now_unix) { return calc_rest_left(now_unix); }
int  guard_play_used_s(void) { return g_play_s > 0 ? (int)g_play_s : 0; }
int  guard_play_left_s(void) {
    int left = (int)((float)GUARD_LIMIT_S - g_play_s);
    return left > 0 ? left : 0;
}
float guard_cooldown_s(void) { return g_cooldown_s; }
const char *guard_pin(void) {
    static char out[5];
    memcpy(out, g_cfg.pin, 4);
    out[4] = 0;
    return out;
}
void guard_set_enabled(bool on) {
    g_cfg.configured = 1;
    g_cfg.enabled = on ? 1 : 0;
    if (!on) { g_locked = false; g_cfg.reason = GUARD_REASON_NONE; g_play_s = 0; if (g_ui == GUARD_UI_LOCK) g_ui = GUARD_UI_NONE; }
    guard_save();
}
void guard_set_night(bool on) { g_cfg.night_on = on ? 1 : 0; guard_save(); }
void guard_set_pin(const char pin[4]) { memcpy(g_cfg.pin, pin, 4); g_cfg.has_pin = 1; g_cfg.configured = 1; guard_save(); }
