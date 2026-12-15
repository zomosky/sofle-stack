/*
 * Copyright (c) 2026 Sofle RGB v2.1 Improved
 * SPDX-License-Identifier: MIT
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Shared RGB telemetry for OLED Dashboard & Toast popups (13 effects -> 4 bits) */
enum sofle_rgb_effect {
    SOFLE_RGB_EFF_RIPPLE = 0,     /* Per-key reactive ripple glow */
    SOFLE_RGB_EFF_CROSS = 1,      /* Per-key reactive crosshair laser (row + col) */
    SOFLE_RGB_EFF_SPLASH = 2,     /* QMK Multisplash: full-board rainbow shockwave on keypress */
    SOFLE_RGB_EFF_RAINBOW = 3,    /* QMK Cycle Left-Right: horizontal rainbow wave */
    SOFLE_RGB_EFF_PINWHEEL = 4,   /* QMK Pinwheel: rotating 360-deg rainbow vortex */
    SOFLE_RGB_EFF_BEACON = 5,     /* QMK Cycle Out-In: expanding concentric rainbow rings */
    SOFLE_RGB_EFF_AURORA = 6,     /* Dual-tone aurora wave along columns */
    SOFLE_RGB_EFF_SWIRL = 7,      /* Strip-order rainbow ribbon */
    SOFLE_RGB_EFF_RAIN = 8,       /* QMK Digital Rain: falling glowing columns */
    SOFLE_RGB_EFF_STAR = 9,       /* Starlight firefly twinkle (naturally low-density) */
    SOFLE_RGB_EFF_BREATHE = 10,   /* Smooth breathing */
    SOFLE_RGB_EFF_SOLID = 11,     /* Solid color (SAT=0 for pure white!) */
    SOFLE_RGB_EFF_UNDERGLOW = 12, /* Bottom underglow LEDs only */
    SOFLE_RGB_EFF_COUNT = 13,
};

struct sofle_rgb_status {
    bool ambient_on;
    bool indicators_on;
    bool battery_boost; /* True when user unlocked full RGB power on battery */
    uint8_t effect;
    uint8_t brightness; /* 5..100 user level */
    uint8_t saturation; /* 0..100 user level */
    uint16_t hue;       /* 0..350 */
    bool usb_powered;
    uint16_t est_ma;    /* Estimated ambient + indicator mA */
};

void sofle_rgb_get_status(struct sofle_rgb_status *out);
bool sofle_split_is_connected(void);

/* OLED screen toast & page control hooks (implemented in sofle_oled_screen.c) */
enum sofle_oled_page {
    SOFLE_OLED_PAGE_PET = 0,
    SOFLE_OLED_PAGE_WPM = 1,
    SOFLE_OLED_PAGE_DASH = 2,
    SOFLE_OLED_PAGE_LUNA = 3,
    SOFLE_OLED_PAGE_MTRX = 4,
    SOFLE_OLED_PAGE_RADR = 5,
    SOFLE_OLED_PAGE_EYES = 6,
    SOFLE_OLED_PAGE_WALK = 7,
    SOFLE_OLED_PAGE_FISH = 8,
    SOFLE_OLED_PAGE_DUEL = 9,
    SOFLE_OLED_PAGE_WAVE = 10,
    SOFLE_OLED_PAGE_STRM = 11,
    SOFLE_OLED_PAGE_COUNT = 12,
};

#if IS_ENABLED(CONFIG_SOFLE_OLED_HUB)
void sofle_oled_notify_toast(const char *line1, const char *line2);
uint8_t sofle_oled_get_page(void);
void sofle_oled_set_page(uint8_t page);
void sofle_oled_sync_peer(void);

/* Reset local OLED idle countdown when the opposite split half wakes or is actively typed on */
void sofle_oled_note_peer_activity(void);
#else
static inline void sofle_oled_notify_toast(const char *line1, const char *line2) {
    (void)line1;
    (void)line2;
}
static inline uint8_t sofle_oled_get_page(void) { return 0; }
static inline void sofle_oled_set_page(uint8_t page) { (void)page; }
static inline void sofle_oled_sync_peer(void) {}
#endif
