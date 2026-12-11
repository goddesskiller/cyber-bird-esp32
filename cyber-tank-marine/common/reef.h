#ifndef REEF_H
#define REEF_H

#include <stdbool.h>
#include <stdint.h>
#include "tank.h"

/* Multi-species marine coral reef, live rock scape & tank-type system (CN marine edition).
 * Stored in an independent NVS blob ("reef") so save_t remains 100% compatible. */

enum {
    TANK_TYPE_FRESH = 0,  /* 经典淡水草缸 */
    TANK_TYPE_REEF,       /* 海水珊瑚缸 (Reef / LPS) */
    TANK_TYPE_FOT,        /* 海水FOT纯鱼缸 (Fish-Only / FOWLR) */
    TANK_TYPE_BLACKWATER, /* 南美黑水缸 (亚马逊沉木落叶) */
    TANK_TYPE_STREAM,     /* 原生溪流缸 (鹅卵石河床) */
    TANK_TYPE_CICHLID,    /* 三湖慈鲷缸 (东非岩壁洞穴) */
    TANK_TYPE_JELLY,      /* 深海荧光水母缸 (深靛蓝微流) */
    TANK_TYPE_MANGROVE,   /* 汽水红树林缸 (半咸水气生根) */
    TANK_TYPE_N
};

enum {
    ROCK_NONE = 0,       /* 无礁石 */
    ROCK_ARCH,           /* 双拱门活石礁 */
    ROCK_ISLAND,         /* 阶梯岛屿礁 */
    ROCK_CLIFF,          /* 悬挑岩崖礁 */
    ROCK_STYLE_N
};

enum {
    REEF_ANEMONE = 0,    /* 奶嘴海葵 */
    REEF_TORCH,          /* 火柴头珊瑚 */
    REEF_STAGHORN,       /* 鹿角珊瑚 */
    REEF_BRAIN,          /* 荧光脑珊瑚 */
    REEF_ZOA,            /* 纽扣珊瑚丛 */
    REEF_MUSHROOM,       /* 蘑菇珊瑚 */
    REEF_HAMMER,         /* 榔头珊瑚 */
    REEF_GSP,            /* 荧光草皮 */
    REEF_MONTIPORA,      /* 瓦片珊瑚 */
    REEF_TUBEWORM,       /* 管虫千手佛 */
    REEF_KIND_N
};

enum {
    MCRIT_CLEANER_SHRIMP = 0, /* 清洁虾 */
    MCRIT_STARFISH,           /* 翻砂海星 */
    MCRIT_MINI_JELLY,         /* 发光小水母 */
    MCRIT_HERMIT_CRAB,        /* 寄居蟹 */
    MCRIT_TRIDACNA,           /* 砗磲贝 */
    MCRIT_CRYSTAL_SHRIMP,     /* 水晶虾 */
    MCRIT_NERITE_SNAIL,       /* 斑马螺 */
    MCRIT_FIRE_SHRIMP,        /* 极火虾 */
    MCRIT_FIDDLER_CRAB,       /* 招潮蟹 */
    MCRIT_MOON_JELLY,         /* 海月水母 */
    MCRIT_KIND_N
};

typedef struct {
    const char *name;
    const char *desc;
    int         price;
} mcrit_info_t;

typedef struct {
    uint8_t owned;
    uint8_t active;
} mcrit_slot_t;

#define REEF_COLOR_N 6

typedef struct {
    const char *name;
    const char *desc;
    int         price;
    uint8_t     def_color;
    uint8_t     def_x_pct;   /* default horizontal placement (10..90%) */
    uint8_t     def_y_pct;   /* default vertical placement (42..96%, 96=sand bed) */
} reef_info_t;

typedef struct {
    uint8_t owned;
    uint8_t placed;
    uint8_t color;           /* 0..REEF_COLOR_N-1 */
    uint8_t x_pct;           /* 10..90% across tank glass */
    uint8_t y_pct;           /* 42..96% down tank height (allows sitting on rock ledges!) */
} reef_slot_t;

typedef struct {
    uint32_t body;           /* primary fluorescent color */
    uint32_t tip;            /* glowing polyp/tip highlight */
    uint32_t dark;           /* shaded stalk/base */
} reef_pal_t;

enum {
    REEF_WAVE_GENTLE = 0, /* 微流 */
    REEF_WAVE_MED,        /* 中浪 */
    REEF_WAVE_STRONG,     /* 强浪 */
    REEF_WAVE_N
};

enum {
    REEF_LIGHT_DAY = 0,   /* 自然光 */
    REEF_LIGHT_ACTINIC,   /* 荧光蓝灯 */
    REEF_LIGHT_N
};

extern const char       *const TANK_TYPE_NAMES[TANK_TYPE_N];
extern const char       *const ROCK_STYLE_NAMES[ROCK_STYLE_N];
extern const char       *const REEF_WAVE_NAMES[REEF_WAVE_N];
extern const char       *const REEF_LIGHT_NAMES[REEF_LIGHT_N];
extern const reef_info_t  REEF_INFO[REEF_KIND_N];
extern const reef_pal_t   REEF_PAL[REEF_COLOR_N];
extern const mcrit_info_t MCRIT_INFO[MCRIT_KIND_N];

void               reef_reset_defaults(void);
void               reef_load(void);
void               reef_save(void);

int                reef_tank_type(void);
void               reef_set_tank_type(int type);
bool               reef_is_marine(void);
bool               reef_hide_fresh_grass(void);
bool               reef_allows_corals(void);
bool               reef_allows_rock(void);
bool               reef_allows_actinic(void);
bool               reef_allows_critter(int kind);
bool               reef_allows_species(int sp);
const char        *reef_coral_lock_reason(void);
const char        *reef_critter_lock_reason(int kind);
int                reef_rock_style(void);
void               reef_set_rock_style(int style);
int                reef_wave_mode(void);
void               reef_set_wave_mode(int mode);
float              reef_wave_strength(void);
int                reef_light_mode(void);
void               reef_set_light_mode(int mode);
bool               reef_actinic_on(void);
int                reef_cave_count(void);
void               reef_cave_pos(int idx, float *cx, float *cy);

const reef_slot_t *reef_slot(int kind);
void               reef_coral_pos(int kind, float *cx, float *cy);
int                reef_placed_count(void);
bool               reef_buy(tank_t *t, int kind);
void               reef_toggle_place(int kind);
void               reef_next_color(int kind);
void               reef_nudge_x(int kind, int delta_pct);
void               reef_set_pos_px(int kind, float x, float y);

/* Interactive live-tank coral drag-placement mode */
bool               reef_drag_active(void);
int                reef_drag_kind(void);
void               reef_drag_begin(int kind);
void               reef_drag_end(void);
bool               reef_drag_touch(float x, float y, bool down);

/* Extra marine critters (Cleaner Shrimp, Sand Starfish, Glowing Mini Jelly) */
const mcrit_slot_t *reef_crit_slot(int kind);
int                 reef_crit_active_count(void);
bool                reef_crit_buy(tank_t *t, int kind);
void                reef_crit_toggle(int kind);

/* Helper: solid rock-ledge Y (or sand bed) at pixel X */
float               reef_rock_ledge_y_px(float x_px);

/* Water quality simulation (exp/multi-tank) */
enum {
    WATER_GREAT = 0, /* 极佳 */
    WATER_FAIR,      /* 良好 */
    WATER_POOR,      /* 需换水 */
};

typedef struct {
    float temp_c;     /* 水温 °C */
    float salinity;   /* 海水比重 SG (1.020..1.032) */
    float ph;         /* 酸碱度 pH (5.5..8.8) */
    float no3;        /* 硝酸盐 NO3 ppm (0..50) */
    float bio_boost;  /* 硝化菌加速剩余秒数 */
} reef_water_t;

const reef_water_t *reef_water(void);
int                 reef_water_grade(void);
const char         *reef_water_grade_name(void);
float               reef_water_ideal_ph(void);
float               reef_water_ideal_temp(void);
void                reef_water_step(const tank_t *t, float dt);
void                reef_water_feed(void);
void                reef_water_change(void);
void                reef_water_topoff(void);
bool                reef_water_add_bio(tank_t *t);     /* costs 15 SD (free if t == NULL for legacy/debug) */

/* Tiered species fry pricing (80..260 SD instead of flat 200) */
int                 reef_species_price(int sp);

/* Consumables & Permanent Equipment Upgrades */
#define REEF_PRICE_BIO_BACT   15   /* 硝化菌: 24h 过滤翻倍 + 降 NO3 */
#define REEF_PRICE_COLOR_FOOD 15   /* 增色营养粮: 24h 卖鱼+15% */
#define REEF_PRICE_CORAL_ELEM 20   /* 珊瑚微量元素: 全体已摆珊瑚成长 +15% */
#define REEF_PRICE_EQUIP_ATO  250  /* 自动补水机 ATO: 比重永锁 1.025 */
#define REEF_PRICE_EQUIP_SKIM 320  /* 蛋白分离器: 永久 +80% 生物过滤 */

enum { REEF_EQUIP_ATO = 0, REEF_EQUIP_SKIMMER = 1, REEF_EQUIP_N = 2 };
bool                reef_equip_owned(int eq);
bool                reef_equip_buy(tank_t *t, int eq);
bool                reef_buy_color_food(tank_t *t);
bool                reef_color_food_active(void);
bool                reef_buy_coral_elem(tank_t *t);

/* Daily 3 Eco Quests (persisted in reef blob) */
#define REEF_QUEST_N 3
typedef struct {
    const char *title;
    const char *goal;
    int         target;
    int         reward;
} reef_quest_info_t;
extern const reef_quest_info_t REEF_QUESTS[REEF_QUEST_N];

int                 reef_quest_progress(int q);
bool                reef_quest_ready(int q);           /* progress >= target && !claimed */
bool                reef_quest_claimed(int q);
bool                reef_quest_claim(tank_t *t, int q);
void                reef_quest_set_day(uint32_t day_num);

/* Giant Tridacna Clam Pearl Harvesting (+30 SD) */
#define REEF_PEARL_REWARD 30
bool                reef_pearl_ready(void);
bool                reef_pearl_collect(tank_t *t);
void                reef_debug_set_pearl(bool ready);

/* Coral growth (0..100%) & fragging for Sand Dollars */
#define REEF_FRAG_MIN_GROWTH 80
int                 reef_coral_growth(int kind);       /* 0..100% */
float               reef_coral_scale(int kind);        /* visual scale 0.72..1.24 */
bool                reef_can_frag(int kind);           /* owned && placed && growth >= 80 */
int                 reef_frag_value(int kind);         /* Sand Dollars earned from fragging (~30%) */
bool                reef_frag(tank_t *t, int kind);    /* trim coral back to 30% & award Sand Dollars */
void                reef_debug_set_growth(int kind, int pct);

/* 24-hour natural sun/moon light cycle (0.0 .. 24.0 local hour) */
void                reef_set_day_hour(float hour);
float               reef_day_hour(void);
const char         *reef_day_phase_name(void);         /* 清晨 / 正午 / 黄昏 / 月夜 */

#endif /* REEF_H */
