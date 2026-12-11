#include "reef.h"
#include "progression.h"
#include "tank_events.h"
#include <string.h>

#define REEF_BLOB_KEY   "reef"
#define REEF_BLOB_MAGIC 0x52454546u /* "REEF" */
#define REEF_BLOB_VER   8

typedef struct {
    uint32_t     magic;
    uint16_t     ver;
    uint16_t     count;
    uint8_t      tank_type;
    uint8_t      rock_style;
    uint8_t      wave_mode;
    uint8_t      light_mode;
    reef_slot_t  slot[REEF_KIND_N];
    mcrit_slot_t crit[3];
    /* ver >= 4: compact water quality state */
    uint16_t     temp_x10;
    uint16_t     sg_x1000;
    uint16_t     ph_x10;
    uint16_t     no3_x10;
    uint16_t     bio_min;
    /* ver >= 5: per-coral growth percentage (0..100) */
    uint8_t      growth[REEF_KIND_N];
    /* ver >= 6: 3 extra critters (Hermit Crab, Tridacna Clam, Crystal Shrimp) */
    mcrit_slot_t crit2[3];
    /* ver >= 7: economy upgrades (ATO/Skimmer, color food, daily quests, Tridacna pearl) */
    uint8_t      equip_bits;
    uint8_t      quest_claimed;
    uint8_t      pearl_ready;
    uint8_t      pad7;
    uint16_t     color_food_min;
    uint16_t     quest_prog[REEF_QUEST_N];
    uint32_t     quest_day;
    /* ver >= 8: 4 extra critters (Nerite Snail, Fire Shrimp, Fiddler Crab, Moon Jelly) */
    mcrit_slot_t crit3[4];
} reef_blob_t;

const reef_quest_info_t REEF_QUESTS[REEF_QUEST_N] = {
    { "细心投喂", "投喂小鱼 3 次",     3,   25 },
    { "清澈水质", "保持极佳水质 3 分钟", 180, 35 },
    { "生态养护", "换水/补水/加菌/剪枝", 1,   30 },
};

const char *const TANK_TYPE_NAMES[TANK_TYPE_N] = {
    "淡水草缸",
    "海水珊瑚缸",
    "海水FOT缸",
    "南美黑水缸",
    "原生溪流缸",
    "三湖慈鲷缸",
    "深海水母缸",
    "汽水红树林",
};

const char *const ROCK_STYLE_NAMES[ROCK_STYLE_N] = {
    "无礁石",
    "双拱门活石",
    "阶梯岛屿礁",
    "悬挑岩崖礁",
};

const char *const REEF_WAVE_NAMES[REEF_WAVE_N] = {
    "微流",
    "中浪",
    "强浪",
};

const char *const REEF_LIGHT_NAMES[REEF_LIGHT_N] = {
    "自然光",
    "荧光蓝灯",
};

const reef_info_t REEF_INFO[REEF_KIND_N] = {
    { "奶嘴海葵",   "摇曳气泡触手，小丑鱼最爱",  80, 0, 18, 60 },
    { "火柴头珊瑚", "飘逸荧光触手，随波轻摆",   100, 1, 31, 60 },
    { "鹿角珊瑚",   "多分支硬骨珊瑚，枝尖发光", 110, 4, 50, 55 },
    { "荧光脑珊瑚", "贴底荧光迷宫纹理半球",      90, 1, 63, 96 },
    { "纽扣珊瑚丛", "高低错落彩色荧光小花盘",    70, 2, 72, 60 },
    { "蘑菇珊瑚",   "波浪伞盖软体荧光蘑菇",      60, 3, 86, 96 },
    { "榔头珊瑚",   "T形荧光榔头触手，海浪摇曳", 95, 1, 24, 60 },
    { "荧光草皮",   "铺石荧光翠绿星花毯，超治愈", 65, 1, 44, 56 },
    { "瓦片珊瑚",   "螺旋层叠硬骨层片，边缘发光",105, 0, 57, 56 },
    { "管虫千手佛", "钙质软管绽放双层羽毛花冠",  85, 3, 79, 60 },
};

const mcrit_info_t MCRIT_INFO[MCRIT_KIND_N] = {
    { "清洁虾",   "红白条纹+雪白长须，活石巡逻除垢",  90 },
    { "翻砂海星", "珊瑚橙五角星，沙底慢行翻砂净水",   75 },
    { "小水母",   "半透明荧光伞盖，上层脉动漂浮",    120 },
    { "寄居蟹",   "背螺旋海螺壳横行沙底，翻砂除残饵", 85 },
    { "砗磲贝",   "电光蓝紫荧光巨蛤，强力过滤净水",  140 },
    { "水晶虾",   "淡水红白极品观赏虾，草缸除藻净水", 80 },
    { "斑马螺",   "金黑条纹工具螺，淡/慈鲷/汽水除藻", 45 },
    { "极火虾",   "通体绯红樱花虾，草缸/黑水除藻",    55 },
    { "招潮蟹",   "挥舞大螯红树林沙蟹，汽水缸翻砂",   70 },
    { "海月水母", "半透明四叶荧光伞盖，水母缸主角",   85 },
};

const reef_pal_t REEF_PAL[REEF_COLOR_N] = {
    { 0xff5a36, 0xffd166, 0x8f2414 }, /* 珊瑚红橙 */
    { 0x2de072, 0xc8ff68, 0x106834 }, /* 荧光绿 */
    { 0xa855f7, 0x5eead4, 0x4c1d7a }, /* 梦幻紫 */
    { 0xf472b6, 0xfef08a, 0x832354 }, /* 樱花粉 */
    { 0x38bdf8, 0xe0f2fe, 0x15527a }, /* 霓虹蓝 */
    { 0xf59e0b, 0xfef9c3, 0x7c4506 }, /* 烈焰金 */
};

static reef_slot_t  s_slots[REEF_KIND_N];
static float        s_growth[REEF_KIND_N];
static mcrit_slot_t s_crits[MCRIT_KIND_N];
static reef_water_t s_water;
static float        s_water_save_acc = 0.0f;
static float        s_day_hour       = 12.0f; /* 0.0..24.0 local solar hour */
static uint8_t      s_equip_bits     = 0;
static float        s_color_food_s   = 0.0f;
static float        s_quest_prog[REEF_QUEST_N];
static uint8_t      s_quest_claimed  = 0;
static uint32_t     s_quest_day      = 0;
static float        s_pearl_acc      = 0.0f;
static bool         s_pearl_ready    = false;
static uint8_t      s_tank_type  = TANK_TYPE_FRESH;
static uint8_t      s_rock_style = ROCK_NONE;
static uint8_t      s_wave_mode  = REEF_WAVE_GENTLE;
static uint8_t      s_light_mode = REEF_LIGHT_DAY;
static bool         s_loaded     = false;

static int          s_drag_kind  = -1;
static bool         s_drag_down  = false;

void reef_reset_defaults(void) {
    s_tank_type  = TANK_TYPE_FRESH;
    s_rock_style = ROCK_NONE;
    s_wave_mode  = REEF_WAVE_GENTLE;
    s_light_mode = REEF_LIGHT_DAY;
    s_drag_kind  = -1;
    s_drag_down  = false;
    for (int i = 0; i < REEF_KIND_N; i++) {
        s_slots[i].owned  = 0;
        s_slots[i].placed = 0;
        s_slots[i].color  = REEF_INFO[i].def_color;
        s_slots[i].x_pct  = REEF_INFO[i].def_x_pct;
        s_slots[i].y_pct  = REEF_INFO[i].def_y_pct;
        s_growth[i]       = 30.0f;
    }
    for (int i = 0; i < MCRIT_KIND_N; i++) {
        s_crits[i].owned  = 0;
        s_crits[i].active = 0;
    }
    s_water.temp_c    = 25.0f;
    s_water.salinity  = 1.025f;
    s_water.ph        = 6.8f;
    s_water.no3       = 3.2f;
    s_water.bio_boost = 0.0f;
    s_water_save_acc  = 0.0f;
    s_equip_bits      = 0;
    s_color_food_s    = 0.0f;
    s_quest_claimed   = 0;
    s_quest_day       = 0;
    s_pearl_acc       = 0.0f;
    s_pearl_ready     = false;
    for (int i = 0; i < REEF_QUEST_N; i++) s_quest_prog[i] = 0.0f;
    s_loaded = true;
}

void reef_load(void) {
    reef_reset_defaults();
    reef_blob_t b;
    size_t got = 0;
    if (!persist_port_blob_load(REEF_BLOB_KEY, &b, sizeof b, &got) || got < 8 || b.magic != REEF_BLOB_MAGIC) return;
    if (b.ver >= 2 && got >= 12) {
        s_tank_type  = b.tank_type < TANK_TYPE_N ? b.tank_type : TANK_TYPE_FRESH;
        s_rock_style = b.rock_style < ROCK_STYLE_N ? b.rock_style : ROCK_NONE;
        s_wave_mode  = b.wave_mode < REEF_WAVE_N ? b.wave_mode : REEF_WAVE_GENTLE;
        s_light_mode = b.light_mode < REEF_LIGHT_N ? b.light_mode : REEF_LIGHT_DAY;
        int n = b.count < REEF_KIND_N ? b.count : REEF_KIND_N;
        for (int i = 0; i < n; i++) {
            s_slots[i].owned  = b.slot[i].owned ? 1 : 0;
            s_slots[i].placed = (s_slots[i].owned && b.slot[i].placed) ? 1 : 0;
            s_slots[i].color  = b.slot[i].color < REEF_COLOR_N ? b.slot[i].color : REEF_INFO[i].def_color;
            s_slots[i].x_pct  = (b.slot[i].x_pct >= 10 && b.slot[i].x_pct <= 90) ? b.slot[i].x_pct : REEF_INFO[i].def_x_pct;
            s_slots[i].y_pct  = (b.slot[i].y_pct >= 42 && b.slot[i].y_pct <= 96) ? b.slot[i].y_pct : REEF_INFO[i].def_y_pct;
        }
        if (b.ver >= 3 && got >= (size_t)((uint8_t *)&b.temp_x10 - (uint8_t *)&b)) {
            for (int i = 0; i < 3; i++) {
                s_crits[i].owned  = b.crit[i].owned ? 1 : 0;
                s_crits[i].active = (s_crits[i].owned && b.crit[i].active) ? 1 : 0;
            }
        }
        if (b.ver >= 4 && got >= (size_t)((uint8_t *)&b.growth[0] - (uint8_t *)&b)) {
            if (b.temp_x10 >= 160 && b.temp_x10 <= 340) s_water.temp_c   = b.temp_x10 * 0.1f;
            if (b.sg_x1000 >= 1015 && b.sg_x1000 <= 1035) s_water.salinity = b.sg_x1000 * 0.001f;
            if (b.ph_x10   >= 50  && b.ph_x10   <= 90)  s_water.ph       = b.ph_x10 * 0.1f;
            if (b.no3_x10  <= 500)                      s_water.no3      = b.no3_x10 * 0.1f;
            s_water.bio_boost = (float)b.bio_min * 60.0f;
        }
        if (b.ver >= 5 && got >= (size_t)((uint8_t *)&b.crit2[0] - (uint8_t *)&b)) {
            for (int i = 0; i < REEF_KIND_N; i++)
                s_growth[i] = (float)(b.growth[i] <= 100 ? b.growth[i] : 100);
        }
        if (b.ver >= 6 && got >= (size_t)((uint8_t *)&b.equip_bits - (uint8_t *)&b)) {
            for (int i = 0; i < 3; i++) {
                s_crits[3 + i].owned  = b.crit2[i].owned ? 1 : 0;
                s_crits[3 + i].active = (s_crits[3 + i].owned && b.crit2[i].active) ? 1 : 0;
            }
        }
        if (b.ver >= 7 && got >= (size_t)((uint8_t *)&b.crit3[0] - (uint8_t *)&b)) {
            s_equip_bits    = b.equip_bits;
            s_quest_claimed = b.quest_claimed;
            s_pearl_ready   = b.pearl_ready != 0;
            s_color_food_s  = (float)b.color_food_min * 60.0f;
            s_quest_day     = b.quest_day;
            for (int i = 0; i < REEF_QUEST_N; i++) s_quest_prog[i] = (float)b.quest_prog[i];
        }
        if (b.ver >= 8 && got >= sizeof(reef_blob_t)) {
            for (int i = 0; i < 4; i++) {
                s_crits[6 + i].owned  = b.crit3[i].owned ? 1 : 0;
                s_crits[6 + i].active = (s_crits[6 + i].owned && b.crit3[i].active) ? 1 : 0;
            }
        }
    }
}

void reef_save(void) {
    if (!s_loaded) reef_load();
    reef_blob_t b;
    memset(&b, 0, sizeof b);
    b.magic      = REEF_BLOB_MAGIC;
    b.ver        = REEF_BLOB_VER;
    b.count      = REEF_KIND_N;
    b.tank_type  = s_tank_type;
    b.rock_style = s_rock_style;
    b.wave_mode  = s_wave_mode;
    b.light_mode = s_light_mode;
    memcpy(b.slot, s_slots, sizeof s_slots);
    memcpy(b.crit, s_crits, sizeof(mcrit_slot_t) * 3);
    memcpy(b.crit2, s_crits + 3, sizeof(mcrit_slot_t) * 3);
    memcpy(b.crit3, s_crits + 6, sizeof(mcrit_slot_t) * 4);
    b.temp_x10   = (uint16_t)(s_water.temp_c * 10.0f + 0.5f);
    b.sg_x1000   = (uint16_t)(s_water.salinity * 1000.0f + 0.5f);
    b.ph_x10     = (uint16_t)(s_water.ph * 10.0f + 0.5f);
    b.no3_x10    = (uint16_t)(s_water.no3 * 10.0f + 0.5f);
    b.bio_min    = (uint16_t)(s_water.bio_boost > 0.0f ? (s_water.bio_boost / 60.0f + 0.5f) : 0.0f);
    for (int i = 0; i < REEF_KIND_N; i++) {
        int g = (int)(s_growth[i] + 0.5f);
        b.growth[i] = (uint8_t)(g < 0 ? 0 : g > 100 ? 100 : g);
    }
    b.equip_bits     = s_equip_bits;
    b.quest_claimed  = s_quest_claimed;
    b.pearl_ready    = s_pearl_ready ? 1 : 0;
    b.color_food_min = (uint16_t)(s_color_food_s > 0.0f ? (s_color_food_s / 60.0f + 0.5f) : 0.0f);
    b.quest_day      = s_quest_day;
    for (int i = 0; i < REEF_QUEST_N; i++) {
        int p = (int)s_quest_prog[i];
        b.quest_prog[i] = (uint16_t)(p < 0 ? 0 : p > 60000 ? 60000 : p);
    }
    persist_port_blob_save(REEF_BLOB_KEY, &b, sizeof b);
}

int reef_tank_type(void) {
    if (!s_loaded) reef_load();
    return s_tank_type;
}

bool reef_is_marine(void) {
    int tt = reef_tank_type();
    return tt == TANK_TYPE_REEF || tt == TANK_TYPE_FOT || tt == TANK_TYPE_JELLY;
}

bool reef_hide_fresh_grass(void) {
    int tt = reef_tank_type();
    return tt == TANK_TYPE_REEF || tt == TANK_TYPE_FOT || tt == TANK_TYPE_CICHLID || tt == TANK_TYPE_JELLY;
}

bool reef_allows_corals(void) {
    return reef_tank_type() == TANK_TYPE_REEF;
}

bool reef_allows_rock(void) {
    int tt = reef_tank_type();
    return tt == TANK_TYPE_REEF || tt == TANK_TYPE_FOT || tt == TANK_TYPE_CICHLID;
}

bool reef_allows_actinic(void) {
    return reef_is_marine();
}

bool reef_allows_critter(int kind) {
    if (kind < 0 || kind >= MCRIT_KIND_N) return false;
    int tt = reef_tank_type();
    if (kind == MCRIT_CRYSTAL_SHRIMP || kind == MCRIT_FIRE_SHRIMP)
        return tt == TANK_TYPE_FRESH || tt == TANK_TYPE_BLACKWATER || tt == TANK_TYPE_STREAM;
    if (kind == MCRIT_NERITE_SNAIL)
        return tt == TANK_TYPE_FRESH || tt == TANK_TYPE_BLACKWATER || tt == TANK_TYPE_STREAM ||
               tt == TANK_TYPE_CICHLID || tt == TANK_TYPE_MANGROVE;
    if (kind == MCRIT_FIDDLER_CRAB)
        return tt == TANK_TYPE_MANGROVE;
    if (kind == MCRIT_MOON_JELLY)
        return tt == TANK_TYPE_JELLY || tt == TANK_TYPE_REEF;
    if (tt == TANK_TYPE_JELLY)
        return kind == MCRIT_MINI_JELLY || kind == MCRIT_MOON_JELLY;
    if (tt == TANK_TYPE_REEF) return true;
    if (tt == TANK_TYPE_FOT)  return kind == MCRIT_CLEANER_SHRIMP || kind == MCRIT_STARFISH || kind == MCRIT_HERMIT_CRAB;
    return false;
}

bool reef_allows_species(int sp) {
    if (sp == FISH_SP_NONE) return true;
    int tt = reef_tank_type();
    bool is_reef_safe = (sp == FISH_SP_CLOWN || sp == FISH_SP_BLACKCLOWN || sp == FISH_SP_BLUETANG ||
                         sp == FISH_SP_YELLOWTANG || sp == FISH_SP_POWDERBLUE || sp == FISH_SP_PURPLETANG ||
                         sp == FISH_SP_FLAME || sp == FISH_SP_DAMSEL || sp == FISH_SP_FIRE_GOBY);
    bool is_fot_only  = (sp == FISH_SP_BUTTERFLY || sp == FISH_SP_EMPEROR || sp == FISH_SP_COPPERBAND);
    if (tt == TANK_TYPE_REEF)       return is_reef_safe;
    if (tt == TANK_TYPE_FOT)        return is_reef_safe || is_fot_only;
    if (tt == TANK_TYPE_JELLY)      return sp == FISH_SP_FIRE_GOBY || sp == FISH_SP_CARDINAL;
    if (tt == TANK_TYPE_MANGROVE)   return sp == FISH_SP_ARCHER || sp == FISH_SP_PUFFER;
    if (tt == TANK_TYPE_CICHLID)    return sp == FISH_SP_FRONTOZA || sp == FISH_SP_YELLOWLAB || sp == FISH_SP_ELECTRIC_BLUE;
    if (tt == TANK_TYPE_BLACKWATER) return sp == FISH_SP_CARDINAL || sp == FISH_SP_DISCUS || sp == FISH_SP_BETTA || sp == FISH_SP_ANGELFISH;
    if (tt == TANK_TYPE_STREAM)     return sp == FISH_SP_CARDINAL || sp == FISH_SP_PARADISE || sp == FISH_SP_MINNOW;
    return sp == FISH_SP_CARDINAL || sp == FISH_SP_DISCUS || sp == FISH_SP_GUPPY ||
           sp == FISH_SP_BETTA || sp == FISH_SP_ANGELFISH || sp == FISH_SP_PARADISE; /* freshwater planted */
}

const char *reef_coral_lock_reason(void) {
    int tt = reef_tank_type();
    if (tt == TANK_TYPE_FOT)      return "FOT纯鱼缸不养珊瑚(神仙/蝶鱼会啃食)";
    if (tt == TANK_TYPE_JELLY)    return "水母缸需无障碍环流，不可放珊瑚";
    if (tt == TANK_TYPE_MANGROVE) return "汽水红树林盐度偏低，不可养珊瑚";
    if (tt == TANK_TYPE_CICHLID)  return "三湖慈鲷缸为淡水岩礁，不可养珊瑚";
    return "当前为淡水缸，仅海水珊瑚缸可养珊瑚";
}

const char *reef_critter_lock_reason(int kind) {
    int tt = reef_tank_type();
    if (kind == MCRIT_CRYSTAL_SHRIMP || kind == MCRIT_FIRE_SHRIMP)
        return "淡水观赏虾仅限草缸/黑水/溪流缸";
    if (kind == MCRIT_NERITE_SNAIL) return "斑马螺适用于淡水/慈鲷/汽水缸";
    if (kind == MCRIT_FIDDLER_CRAB) return "招潮蟹为汽水红树林专属生物";
    if (kind == MCRIT_MOON_JELLY)   return "海月水母仅限深海水母缸/珊瑚缸";
    if (tt == TANK_TYPE_JELLY)      return "深海水母缸仅限水母类生物";
    if (tt == TANK_TYPE_FOT && kind == MCRIT_MINI_JELLY) return "FOT缸大型海鱼会咬伤脆弱小水母";
    if (tt == TANK_TYPE_FOT && kind == MCRIT_TRIDACNA)   return "FOT缸神仙/蝶鱼会啄食砗磲贝外套膜";
    return "当前缸型不适配该小生物";
}

int reef_wave_mode(void) {
    if (!s_loaded) reef_load();
    return s_wave_mode;
}

void reef_set_wave_mode(int mode) {
    if (!s_loaded) reef_load();
    if (mode < 0 || mode >= REEF_WAVE_N) return;
    s_wave_mode = (uint8_t)mode;
    tank_emit(TEV_WHEEL_TICK, -1);
    reef_save();
}

float reef_wave_strength(void) {
    int m = reef_wave_mode();
    return m == REEF_WAVE_STRONG ? 2.6f : m == REEF_WAVE_MED ? 1.7f : 1.0f;
}

int reef_light_mode(void) {
    if (!s_loaded) reef_load();
    return s_light_mode;
}

void reef_set_light_mode(int mode) {
    if (!s_loaded) reef_load();
    if (mode < 0 || mode >= REEF_LIGHT_N) return;
    if (!reef_allows_actinic() && mode == REEF_LIGHT_ACTINIC) return;
    s_light_mode = (uint8_t)mode;
    tank_emit(mode == REEF_LIGHT_ACTINIC ? TEV_LIGHT_ON : TEV_LIGHT_OFF, -1);
    reef_save();
}

bool reef_actinic_on(void) {
    return reef_allows_actinic() && reef_light_mode() == REEF_LIGHT_ACTINIC;
}

void reef_set_tank_type(int type) {
    if (!s_loaded) reef_load();
    if (type < 0 || type >= TANK_TYPE_N) return;
    s_tank_type = (uint8_t)type;
    if (type == TANK_TYPE_REEF || type == TANK_TYPE_FOT) {
        if (s_rock_style == ROCK_NONE) s_rock_style = ROCK_ARCH;
    } else if (type == TANK_TYPE_CICHLID) {
        s_rock_style = ROCK_ARCH;
    } else {
        s_rock_style = ROCK_NONE;
    }
    /* Match baseline water chemistry & compatible lighting/scape to the newly selected biotope */
    if (!reef_allows_actinic()) s_light_mode = REEF_LIGHT_DAY;
    else if (type == TANK_TYPE_JELLY) s_light_mode = REEF_LIGHT_ACTINIC;
    if (!reef_allows_corals())  s_drag_kind = -1;
    s_water.ph     = reef_water_ideal_ph();
    s_water.temp_c = reef_water_ideal_temp();
    if (reef_is_marine()) s_water.salinity = 1.025f;
    tank_emit(TEV_WHEEL_TICK, -1);
    reef_save();
}

int reef_rock_style(void) {
    if (!s_loaded) reef_load();
    return s_rock_style;
}

void reef_set_rock_style(int style) {
    if (!s_loaded) reef_load();
    if (style < 0 || style >= ROCK_STYLE_N) return;
    if (!reef_allows_rock() && style != ROCK_NONE) return;
    s_rock_style = (uint8_t)style;
    tank_emit(TEV_WHEEL_TICK, -1);
    reef_save();
}

int reef_cave_count(void) {
    int st = reef_rock_style();
    if (st == ROCK_ARCH) return 2;
    if (st == ROCK_ISLAND || st == ROCK_CLIFF) return 1;
    return 0;
}

void reef_cave_pos(int idx, float *cx, float *cy) {
    int st = reef_rock_style();
    float w = (float)TANK_W, bot = (float)TANK_BOT;
    float x = w * 0.5f, y = bot - 48.0f;
    if (st == ROCK_ARCH) {
        x = (idx == 0) ? w * 0.30f : w * 0.70f;
        y = bot - 50.0f;
    } else if (st == ROCK_ISLAND) {
        x = w * 0.50f;
        y = bot - 46.0f;
    } else if (st == ROCK_CLIFF) {
        x = w * 0.28f;
        y = bot - 54.0f;
    }
    if (cx) *cx = x;
    if (cy) *cy = y;
}

const reef_slot_t *reef_slot(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N) return &s_slots[0];
    return &s_slots[kind];
}

/* Compute solid rock-ledge Y at horizontal x_pct (returns sand_y if no rock ledge exists there).
 * Guarantees corals NEVER float in mid-water — every coral is firmly anchored to live rock or sand! */
static float reef_rock_ledge_y(float x_pct) {
    float bot = (float)TANK_BOT;
    float sand_y = bot - 12.0f;
    int st = reef_rock_style();
    if (st == ROCK_ARCH) {
        if (x_pct >= 38.0f && x_pct <= 62.0f) return bot - 102.0f; /* central highest coral shelf */
        if (x_pct >= 18.0f && x_pct <  38.0f) return bot - 76.0f;  /* left arch crown */
        if (x_pct >  62.0f && x_pct <= 82.0f) return bot - 76.0f;  /* right arch crown */
        if (x_pct >= 10.0f && x_pct <  18.0f) return bot - 54.0f;  /* left outer shoulder */
        if (x_pct >  82.0f && x_pct <= 90.0f) return bot - 54.0f;  /* right outer shoulder */
    } else if (st == ROCK_ISLAND) {
        if (x_pct >= 41.0f && x_pct <= 63.0f) return bot - 106.0f; /* top island plateau */
        if (x_pct >= 27.0f && x_pct <  41.0f) return bot - 78.0f;  /* left terrace */
        if (x_pct >  63.0f && x_pct <= 75.0f) return bot - 78.0f;  /* right terrace */
    } else if (st == ROCK_CLIFF) {
        if (x_pct >= 14.0f && x_pct <= 44.0f) return bot - 118.0f; /* upper cliff overhang */
        if (x_pct >  44.0f && x_pct <= 52.0f) return bot - 86.0f;  /* mid cliff step */
    }
    return sand_y;
}

static float reef_snap_y(float x_pct, float want_y) {
    float sand_y  = (float)(TANK_BOT - 12);
    float ledge_y = reef_rock_ledge_y(x_pct);
    if (ledge_y >= sand_y - 2.0f) return sand_y; /* no rock here: anchor to sand bed */
    /* Snap to whichever solid support (rock ledge vs sand bed) is closer to the user's finger */
    float mid = 0.5f * (ledge_y + sand_y);
    return (want_y <= mid + 14.0f) ? ledge_y : sand_y;
}

void reef_coral_pos(int kind, float *cx, float *cy) {
    const reef_slot_t *sl = reef_slot(kind);
    float x = 28.0f + (float)(TANK_W - 56) * ((float)sl->x_pct / 100.0f);
    float y_top = (float)TANK_BOT * 0.40f;
    float y_bot = (float)(TANK_BOT - 12);
    float u = ((float)sl->y_pct - 42.0f) / (96.0f - 42.0f);
    if (u < 0.0f) u = 0.0f;
    if (u > 1.0f) u = 1.0f;
    float want_y = y_top + (y_bot - y_top) * u;
    float y = reef_snap_y((float)sl->x_pct, want_y);
    if (cx) *cx = x;
    if (cy) *cy = y;
}

int reef_placed_count(void) {
    if (!s_loaded) reef_load();
    int n = 0;
    for (int i = 0; i < REEF_KIND_N; i++) if (s_slots[i].owned && s_slots[i].placed) n++;
    return n;
}

bool reef_buy(tank_t *t, int kind) {
    if (!s_loaded) reef_load();
    if (!t || kind < 0 || kind >= REEF_KIND_N) return false;
    if (!reef_allows_corals()) return false;
    if (s_slots[kind].owned) return false;
    int price = REEF_INFO[kind].price;
    if (t->sd_balance < price) return false;
    t->sd_balance -= price;
    s_slots[kind].owned  = 1;
    s_slots[kind].placed = 1;
    s_growth[kind]       = 25.0f; /* starts as a fresh 25% coral frag */
    reef_save();
    progression_save(t);
    return true;
}

void reef_toggle_place(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N || !s_slots[kind].owned) return;
    s_slots[kind].placed = !s_slots[kind].placed;
    tank_emit(s_slots[kind].placed ? TEV_PLOP : TEV_WHEEL_TICK, -1);
    reef_save();
}

void reef_next_color(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N || !s_slots[kind].owned) return;
    s_slots[kind].color = (uint8_t)((s_slots[kind].color + 1) % REEF_COLOR_N);
    tank_emit(TEV_WHEEL_TICK, -1);
    reef_save();
}

void reef_nudge_x(int kind, int delta_pct) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N || !s_slots[kind].owned) return;
    int nx = (int)s_slots[kind].x_pct + delta_pct;
    if (nx < 10) nx = 10;
    if (nx > 90) nx = 90;
    s_slots[kind].x_pct = (uint8_t)nx;
    reef_save();
}

void reef_set_pos_px(int kind, float x, float y) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N || !s_slots[kind].owned) return;
    float xp = (x - 28.0f) / (float)(TANK_W - 56) * 100.0f;
    if (xp < 10.0f) xp = 10.0f;
    if (xp > 90.0f) xp = 90.0f;
    /* Snap Y onto solid live-rock ledge or sand bed so coral never floats in mid-water */
    float snapped_y = reef_snap_y(xp, y);
    float y_top = (float)TANK_BOT * 0.40f;
    float y_bot = (float)(TANK_BOT - 12);
    float u = (snapped_y - y_top) / (y_bot - y_top);
    if (u < 0.0f) u = 0.0f;
    if (u > 1.0f) u = 1.0f;
    float yp = 42.0f + u * (96.0f - 42.0f);
    s_slots[kind].x_pct = (uint8_t)(xp + 0.5f);
    s_slots[kind].y_pct = (uint8_t)(yp + 0.5f);
}

bool reef_drag_active(void) { return s_drag_kind >= 0 && s_drag_kind < REEF_KIND_N; }
int  reef_drag_kind(void)   { return s_drag_kind; }

void reef_drag_begin(int kind) {
    if (!s_loaded) reef_load();
    if (!reef_allows_corals()) return;
    if (kind < 0 || kind >= REEF_KIND_N || !s_slots[kind].owned) return;
    s_slots[kind].placed = 1;
    s_drag_kind = kind;
    s_drag_down = false;
}

void reef_drag_end(void) {
    if (s_drag_kind >= 0) {
        s_drag_kind = -1;
        s_drag_down = false;
        tank_emit(TEV_PLOP, -1);
        reef_save();
    }
}

bool reef_drag_touch(float x, float y, bool down) {
    if (!reef_drag_active()) return false;
    /* Top-right "完成" button in top overlay bar (y < 44, x > TANK_W - 96) */
    if (down && !s_drag_down && y < 48.0f && x >= (float)(TANK_W - 96)) {
        reef_drag_end();
        return true;
    }
    if (down) {
        s_drag_down = true;
        if (y >= 46.0f) reef_set_pos_px(s_drag_kind, x, y + 14.0f);
    } else if (s_drag_down) {
        s_drag_down = false;
        reef_save();
    }
    return true;
}

const mcrit_slot_t *reef_crit_slot(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= MCRIT_KIND_N) return &s_crits[0];
    return &s_crits[kind];
}

int reef_crit_active_count(void) {
    if (!s_loaded) reef_load();
    int n = 0;
    for (int i = 0; i < MCRIT_KIND_N; i++) if (s_crits[i].owned && s_crits[i].active) n++;
    return n;
}

bool reef_crit_buy(tank_t *t, int kind) {
    if (!s_loaded) reef_load();
    if (!t || kind < 0 || kind >= MCRIT_KIND_N) return false;
    if (!reef_allows_critter(kind)) return false;
    if (s_crits[kind].owned) return false;
    int price = MCRIT_INFO[kind].price;
    if (t->sd_balance < price) return false;
    t->sd_balance -= price;
    s_crits[kind].owned  = 1;
    s_crits[kind].active = 1;
    reef_save();
    progression_save(t);
    return true;
}

void reef_crit_toggle(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= MCRIT_KIND_N || !s_crits[kind].owned) return;
    s_crits[kind].active = !s_crits[kind].active;
    tank_emit(s_crits[kind].active ? TEV_PLOP : TEV_WHEEL_TICK, -1);
    reef_save();
}

float reef_rock_ledge_y_px(float x_px) {
    float x_pct = (x_px / (float)TANK_W) * 100.0f;
    if (x_pct < 10.0f) x_pct = 10.0f;
    if (x_pct > 90.0f) x_pct = 90.0f;
    return reef_rock_ledge_y(x_pct);
}

/* ---- Water Quality System (exp/multi-tank) ---- */

float reef_water_ideal_ph(void) {
    int tt = reef_tank_type();
    if (tt == TANK_TYPE_REEF || tt == TANK_TYPE_FOT || tt == TANK_TYPE_CICHLID || tt == TANK_TYPE_JELLY) return 8.2f;
    if (tt == TANK_TYPE_MANGROVE)   return 7.8f;
    if (tt == TANK_TYPE_BLACKWATER) return 6.2f;
    if (tt == TANK_TYPE_STREAM)     return 7.2f;
    return 6.8f; /* freshwater planted */
}

float reef_water_ideal_temp(void) {
    int tt = reef_tank_type();
    if (tt == TANK_TYPE_JELLY)  return 18.0f;
    if (tt == TANK_TYPE_STREAM) return 21.5f;
    return 25.0f;
}

const reef_water_t *reef_water(void) {
    if (!s_loaded) reef_load();
    return &s_water;
}

int reef_water_grade(void) {
    if (!s_loaded) reef_load();
    float ph_err = s_water.ph - reef_water_ideal_ph();
    if (ph_err < 0.0f) ph_err = -ph_err;
    bool sg_bad = reef_is_marine() && (s_water.salinity > 1.0285f || s_water.salinity < 1.0215f);
    if (s_water.no3 >= 25.0f || ph_err >= 0.7f || sg_bad) return WATER_POOR;
    if (s_water.no3 >= 10.0f || ph_err >= 0.35f || (reef_is_marine() && s_water.salinity > 1.027f)) return WATER_FAIR;
    return WATER_GREAT;
}

const char *reef_water_grade_name(void) {
    int g = reef_water_grade();
    return g == WATER_GREAT ? "极佳" : g == WATER_FAIR ? "良好" : "需换水";
}

void reef_water_step(const tank_t *t, float dt) {
    if (!s_loaded) reef_load();
    if (dt <= 0.0f) return;
    if (dt > 5.0f) dt = 5.0f;
    if (s_water.bio_boost > 0.0f) {
        s_water.bio_boost -= dt;
        if (s_water.bio_boost < 0.0f) s_water.bio_boost = 0.0f;
    }
    if (s_color_food_s > 0.0f) {
        s_color_food_s -= dt;
        if (s_color_food_s < 0.0f) s_color_food_s = 0.0f;
    }
    /* Gentle day/night temperature drift around biotope ideal */
    float target_t = reef_water_ideal_temp() + (t && t->night ? -0.4f : 0.3f);
    s_water.temp_c += (target_t - s_water.temp_c) * (dt * 0.002f);
    /* Nutrient (NO3) accumulation from fish bioload, offset by live rock, critters, Skimmer & bio-bacteria */
    int nf = t ? t->n_fish : 2;
    float load = 0.00025f * (float)(nf > 0 ? nf : 1);
    float filter = 1.0f;
    if (s_rock_style != ROCK_NONE && reef_allows_rock()) filter += 0.35f;
    if (reef_allows_critter(MCRIT_CLEANER_SHRIMP) && s_crits[MCRIT_CLEANER_SHRIMP].owned && s_crits[MCRIT_CLEANER_SHRIMP].active) filter += 0.35f;
    if (reef_allows_critter(MCRIT_STARFISH) && s_crits[MCRIT_STARFISH].owned && s_crits[MCRIT_STARFISH].active) filter += 0.30f;
    if (reef_allows_critter(MCRIT_HERMIT_CRAB) && s_crits[MCRIT_HERMIT_CRAB].owned && s_crits[MCRIT_HERMIT_CRAB].active) filter += 0.25f;
    if (reef_allows_critter(MCRIT_TRIDACNA) && s_crits[MCRIT_TRIDACNA].owned && s_crits[MCRIT_TRIDACNA].active) filter += 0.45f;
    if (reef_allows_critter(MCRIT_CRYSTAL_SHRIMP) && s_crits[MCRIT_CRYSTAL_SHRIMP].owned && s_crits[MCRIT_CRYSTAL_SHRIMP].active) filter += 0.35f;
    if (reef_allows_critter(MCRIT_NERITE_SNAIL)   && s_crits[MCRIT_NERITE_SNAIL].owned   && s_crits[MCRIT_NERITE_SNAIL].active)   filter += 0.30f;
    if (reef_allows_critter(MCRIT_FIRE_SHRIMP)    && s_crits[MCRIT_FIRE_SHRIMP].owned    && s_crits[MCRIT_FIRE_SHRIMP].active)    filter += 0.30f;
    if (reef_allows_critter(MCRIT_FIDDLER_CRAB)   && s_crits[MCRIT_FIDDLER_CRAB].owned   && s_crits[MCRIT_FIDDLER_CRAB].active)   filter += 0.35f;
    if (reef_allows_critter(MCRIT_MOON_JELLY)     && s_crits[MCRIT_MOON_JELLY].owned     && s_crits[MCRIT_MOON_JELLY].active)     filter += 0.25f;
    if (s_equip_bits & (1u << REEF_EQUIP_SKIMMER)) filter += 0.80f;
    if (s_water.bio_boost > 0.0f) filter *= 2.0f;
    s_water.no3 += (load / filter) * dt;
    if (s_water.no3 > 50.0f) s_water.no3 = 50.0f;
    /* Marine evaporation gently raises salinity SG (unless ATO Auto Top-Off is owned!) */
    if (reef_is_marine()) {
        if (s_equip_bits & (1u << REEF_EQUIP_ATO)) {
            s_water.salinity = 1.025f;
        } else {
            s_water.salinity += 0.00000045f * dt;
            if (s_water.salinity > 1.0315f) s_water.salinity = 1.0315f;
        }
    }
    /* High NO3 gently pulls pH slightly acidic over time */
    if (s_water.no3 > 15.0f) {
        s_water.ph -= 0.000025f * dt;
        if (s_water.ph < 5.6f) s_water.ph = 5.6f;
    }
    /* Daily Quest 1: keep Great water quality for 3 minutes */
    if (reef_water_grade() == WATER_GREAT && s_quest_prog[1] < (float)REEF_QUESTS[1].target) {
        s_quest_prog[1] += dt;
    }
    /* Giant Tridacna Clam periodically grows a luminous pearl (~20 min awake) */
    if (reef_allows_critter(MCRIT_TRIDACNA) && s_crits[MCRIT_TRIDACNA].owned && s_crits[MCRIT_TRIDACNA].active && !s_pearl_ready) {
        s_pearl_acc += dt;
        if (s_pearl_acc >= 1200.0f) { s_pearl_acc = 0.0f; s_pearl_ready = true; }
    }
    /* Balanced coral photosynthesis growth (~5-6h from 30%->80% in great water, ~3.2h with actinic+wave) */
    if (reef_allows_corals() && (!t || !t->night)) {
        int wg = reef_water_grade();
        float rate = (wg == WATER_GREAT ? 0.0028f : wg == WATER_FAIR ? 0.0016f : 0.0004f);
        if (reef_actinic_on()) rate *= 1.35f;
        if (s_wave_mode >= REEF_WAVE_MED) rate *= 1.20f;
        for (int i = 0; i < REEF_KIND_N; i++) {
            if (s_slots[i].owned && s_slots[i].placed && s_growth[i] < 100.0f) {
                s_growth[i] += rate * dt;
                if (s_growth[i] > 100.0f) s_growth[i] = 100.0f;
            }
        }
    }
    s_water_save_acc += dt;
    if (s_water_save_acc >= 180.0f) {
        s_water_save_acc = 0.0f;
        reef_save();
    }
}

void reef_water_feed(void) {
    if (!s_loaded) reef_load();
    s_water.no3 += (s_water.bio_boost > 0.0f ? 0.35f : 0.70f);
    if (s_water.no3 > 50.0f) s_water.no3 = 50.0f;
    if (s_quest_prog[0] < (float)REEF_QUESTS[0].target) s_quest_prog[0] += 1.0f;
}

void reef_water_change(void) {
    if (!s_loaded) reef_load();
    s_water.no3 *= 0.45f;
    if (s_water.no3 < 1.5f) s_water.no3 = 1.5f;
    float iph = reef_water_ideal_ph();
    s_water.ph += (iph - s_water.ph) * 0.65f;
    if (reef_is_marine()) s_water.salinity += (1.025f - s_water.salinity) * 0.65f;
    s_water.temp_c += (reef_water_ideal_temp() - s_water.temp_c) * 0.50f;
    if (s_quest_prog[2] < (float)REEF_QUESTS[2].target) s_quest_prog[2] += 1.0f;
    tank_emit(TEV_PLOP, -1);
    reef_save();
}

void reef_water_topoff(void) {
    if (!s_loaded) reef_load();
    if (reef_is_marine()) s_water.salinity = 1.025f;
    s_water.ph = reef_water_ideal_ph();
    s_water.temp_c = reef_water_ideal_temp();
    if (s_quest_prog[2] < (float)REEF_QUESTS[2].target) s_quest_prog[2] += 1.0f;
    tank_emit(TEV_PLOP, -1);
    reef_save();
}

bool reef_water_add_bio(tank_t *t) {
    if (!s_loaded) reef_load();
    if (t) {
        if (t->sd_balance < REEF_PRICE_BIO_BACT) return false;
        t->sd_balance -= REEF_PRICE_BIO_BACT;
    }
    s_water.bio_boost = 86400.0f; /* 24h biological filtration boost */
    s_water.no3 -= 4.0f;
    if (s_water.no3 < 1.0f) s_water.no3 = 1.0f;
    if (s_quest_prog[2] < (float)REEF_QUESTS[2].target) s_quest_prog[2] += 1.0f;
    reef_save();
    if (t) progression_save(t);
    return true;
}

int reef_species_price(int sp) {
    static const int PRICES[FISH_SP_N] = {
        200, /* NONE */
        90,  /* CLOWN 小丑鱼 */
        120, /* BLUETANG 蓝吊 */
        120, /* YELLOWTANG 黄金吊 */
        150, /* FLAME 火焰神仙 */
        150, /* BUTTERFLY 人字蝶 */
        80,  /* DAMSEL 蓝魔鬼 */
        260, /* EMPEROR 皇后神仙 */
        160, /* COPPERBAND 三间火箭 */
        180, /* BLACKCLOWN 黑冰小丑 */
        220, /* POWDERBLUE 粉蓝吊 */
        180, /* PURPLETANG 紫吊 */
        100, /* FIRE_GOBY 雷达虾虎 */
        80,  /* CARDINAL 宝莲灯 */
        240, /* DISCUS 七彩神仙 */
        220, /* FRONTOZA 蓝六间 */
        95,  /* YELLOWLAB 黄王子 */
        85,  /* GUPPY 孔雀鱼 */
        130, /* BETTA 半月斗鱼 */
        170, /* ANGELFISH 埃及神仙 */
        110, /* PARADISE 中国斗鱼 */
        75,  /* MINNOW 白云金丝 */
        160, /* ELECTRIC_BLUE 蓝阿里 */
        150, /* ARCHER 射水鱼 */
        180, /* PUFFER 潜水艇河豚 */
    };
    return (sp >= 0 && sp < FISH_SP_N) ? PRICES[sp] : SD_PRICE_FRY;
}

bool reef_equip_owned(int eq) {
    if (!s_loaded) reef_load();
    if (eq < 0 || eq >= REEF_EQUIP_N) return false;
    return (s_equip_bits & (1u << eq)) != 0;
}

bool reef_equip_buy(tank_t *t, int eq) {
    if (!s_loaded) reef_load();
    if (!t || eq < 0 || eq >= REEF_EQUIP_N || reef_equip_owned(eq)) return false;
    int price = (eq == REEF_EQUIP_ATO) ? REEF_PRICE_EQUIP_ATO : REEF_PRICE_EQUIP_SKIM;
    if (t->sd_balance < price) return false;
    t->sd_balance -= price;
    s_equip_bits |= (uint8_t)(1u << eq);
    if (eq == REEF_EQUIP_ATO && reef_is_marine()) s_water.salinity = 1.025f;
    reef_save();
    progression_save(t);
    return true;
}

bool reef_buy_color_food(tank_t *t) {
    if (!s_loaded) reef_load();
    if (!t || t->sd_balance < REEF_PRICE_COLOR_FOOD) return false;
    t->sd_balance -= REEF_PRICE_COLOR_FOOD;
    s_color_food_s = 86400.0f;
    reef_save();
    progression_save(t);
    return true;
}

bool reef_color_food_active(void) {
    if (!s_loaded) reef_load();
    return s_color_food_s > 0.0f;
}

bool reef_buy_coral_elem(tank_t *t) {
    if (!s_loaded) reef_load();
    if (!t || !reef_allows_corals() || t->sd_balance < REEF_PRICE_CORAL_ELEM) return false;
    t->sd_balance -= REEF_PRICE_CORAL_ELEM;
    for (int i = 0; i < REEF_KIND_N; i++) {
        if (s_slots[i].owned && s_slots[i].placed) {
            s_growth[i] += 15.0f;
            if (s_growth[i] > 100.0f) s_growth[i] = 100.0f;
        }
    }
    reef_save();
    progression_save(t);
    return true;
}

int reef_quest_progress(int q) {
    if (!s_loaded) reef_load();
    if (q < 0 || q >= REEF_QUEST_N) return 0;
    int p = (int)s_quest_prog[q];
    return p > REEF_QUESTS[q].target ? REEF_QUESTS[q].target : p;
}

bool reef_quest_claimed(int q) {
    if (!s_loaded) reef_load();
    if (q < 0 || q >= REEF_QUEST_N) return false;
    return (s_quest_claimed & (1u << q)) != 0;
}

bool reef_quest_ready(int q) {
    if (!s_loaded) reef_load();
    if (q < 0 || q >= REEF_QUEST_N) return false;
    return !reef_quest_claimed(q) && (int)s_quest_prog[q] >= REEF_QUESTS[q].target;
}

bool reef_quest_claim(tank_t *t, int q) {
    if (!t || !reef_quest_ready(q)) return false;
    s_quest_claimed |= (uint8_t)(1u << q);
    t->sd_balance += REEF_QUESTS[q].reward;
    reef_save();
    progression_save(t);
    return true;
}

void reef_quest_set_day(uint32_t day_num) {
    if (!s_loaded) reef_load();
    if (day_num == 0 || day_num == s_quest_day) return;
    s_quest_day = day_num;
    s_quest_claimed = 0;
    for (int i = 0; i < REEF_QUEST_N; i++) s_quest_prog[i] = 0.0f;
    reef_save();
}

bool reef_pearl_ready(void) {
    if (!s_loaded) reef_load();
    return s_pearl_ready && reef_allows_critter(MCRIT_TRIDACNA) &&
           s_crits[MCRIT_TRIDACNA].owned && s_crits[MCRIT_TRIDACNA].active;
}

bool reef_pearl_collect(tank_t *t) {
    if (!t || !reef_pearl_ready()) return false;
    s_pearl_ready = false;
    s_pearl_acc = 0.0f;
    t->sd_balance += REEF_PEARL_REWARD;
    reef_save();
    progression_save(t);
    return true;
}

void reef_debug_set_pearl(bool ready) {
    if (!s_loaded) reef_load();
    s_pearl_ready = ready;
    reef_save();
}

/* ---- Coral Growth & Fragging for Sand Dollars ---- */

int reef_coral_growth(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N) return 0;
    int g = (int)(s_growth[kind] + 0.5f);
    return g < 0 ? 0 : g > 100 ? 100 : g;
}

float reef_coral_scale(int kind) {
    int g = reef_coral_growth(kind);
    return 0.72f + 0.52f * ((float)g / 100.0f); /* 25% frag -> 0.85x, 100% lush colony -> 1.24x */
}

bool reef_can_frag(int kind) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N) return false;
    return reef_allows_corals() && s_slots[kind].owned && s_slots[kind].placed && s_growth[kind] >= (float)REEF_FRAG_MIN_GROWTH;
}

int reef_frag_value(int kind) {
    if (kind < 0 || kind >= REEF_KIND_N) return 0;
    return (REEF_INFO[kind].price * 30 + 50) / 100; /* ~30% of coral price per frag (balanced daily income) */
}

bool reef_frag(tank_t *t, int kind) {
    if (!t || !reef_can_frag(kind)) return false;
    int reward = reef_frag_value(kind);
    s_growth[kind] = 30.0f; /* trim back to 30% healthy colony ready to regrow */
    t->sd_balance += reward;
    if (s_quest_prog[2] < (float)REEF_QUESTS[2].target) s_quest_prog[2] += 1.0f;
    reef_save();
    progression_save(t);
    return true;
}

void reef_debug_set_growth(int kind, int pct) {
    if (!s_loaded) reef_load();
    if (kind < 0 || kind >= REEF_KIND_N) return;
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    s_growth[kind] = (float)pct;
    reef_save();
}

/* ---- 24-Hour Natural Sun/Moon Light Cycle ---- */

void reef_set_day_hour(float hour) {
    while (hour < 0.0f) hour += 24.0f;
    while (hour >= 24.0f) hour -= 24.0f;
    s_day_hour = hour;
}

float reef_day_hour(void) {
    return s_day_hour;
}

const char *reef_day_phase_name(void) {
    float h = s_day_hour;
    if (h >= 5.5f && h < 8.5f)   return "清晨";
    if (h >= 8.5f && h < 16.5f)  return "正午";
    if (h >= 16.5f && h < 19.5f) return "黄昏";
    return "月夜";
}
