/* cn_font.h — Auto-generated 12x12 + 16x16 pixel Chinese bitmap font (tools/gen_cn_font.py) */
#ifndef POCKET_TANK_CN_FONT_H
#define POCKET_TANK_CN_FONT_H
#include <stdint.h>
#include <stddef.h>

typedef struct {
    uint32_t cp;
    uint16_t rows12[12];
    uint16_t rows16[16];
} cn_glyph_t;

/* Decode one UTF-8 codepoint from *p and advance *p. Returns 0 at NUL. */
uint32_t cn_utf8_next(const char **p);
/* Binary search lookup for a non-ASCII Unicode codepoint; NULL if not in table. */
const cn_glyph_t *cn_font_lookup(uint32_t cp);
/* Total number of glyphs compiled into this build. */
size_t cn_font_count(void);

#endif
