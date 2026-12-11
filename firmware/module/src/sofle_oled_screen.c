/*
 * Copyright (c) 2026 Sofle RGB v2.1 Improved
 * SPDX-License-Identifier: MIT
 *
 * Vertical 32x128 OLED Multi-Mode Hub for 0.91" SSD1306 (128x32) on LVGL 9:
 *   Top pinned bar: Output/Link + Dual Battery (L/R) + Layer + CAPS + RGB badge
 *   Switchable Pages (&sofle_oled OLED_NEXT / PREV / SET_*):
 *     Page 1 (PET):  Interactive Bongo Cat pixel pet (taps on keypress, sleeps w/ Zzz)
 *     Page 2 (WPM):  Live scrolling WPM / tap-rate waveform + Peak + Session Key Odometer
 *     Page 3 (DASH): RGB/Power/Current telemetry + Uptime + Burn-in-safe starfield animation
 *   Global Toast Popups:
 *     Encoder turn, RGB toggle/effect/brightness, Page switch, CAPS Lock, BT/USB switch
 */

#define DT_DRV_COMPAT zmk_behavior_sofle_oled

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#if IS_ENABLED(CONFIG_SETTINGS)
#include <zephyr/settings/settings.h>
#endif

#include <lvgl.h>

#include <drivers/behavior.h>
#include <dt-bindings/zmk/hid_indicators.h>
#include <dt-bindings/zmk/sofle_custom.h>

#include <zmk/activity.h>
#include <zmk/battery.h>
#include <zmk/display.h>
#include <zmk/display/status_screen.h>
#include <zmk/event_manager.h>
#include <zmk/events/activity_state_changed.h>
#include <zmk/events/battery_state_changed.h>
#include <zmk/events/hid_indicators_changed.h>
#include <zmk/events/position_state_changed.h>
#include <zmk/events/sensor_event.h>
#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
#include <zmk/events/usb_conn_state_changed.h>
#include <zmk/usb.h>
#endif

#if !IS_ENABLED(CONFIG_ZMK_SPLIT) || IS_ENABLED(CONFIG_ZMK_SPLIT_ROLE_CENTRAL)
#define IS_CENTRAL_HALF 1
#include <zmk/ble.h>
#include <zmk/endpoints.h>
#include <zmk/events/ble_active_profile_changed.h>
#include <zmk/events/endpoint_changed.h>
#include <zmk/events/layer_state_changed.h>
#include <zmk/events/wpm_state_changed.h>
#include <zmk/hid_indicators.h>
#include <zmk/keymap.h>
#include <zmk/wpm.h>
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
#include <zmk/split/central.h>
#include <zmk/workqueue.h>
#endif
#else
#define IS_CENTRAL_HALF 0
#include <zmk/events/split_peripheral_status_changed.h>
#include <zmk/split/bluetooth/peripheral.h>
#endif

#include <sofle_features.h>

LOG_MODULE_DECLARE(zmk, CONFIG_ZMK_LOG_LEVEL);

/* Physical SSD1306 is 128x32; virtual vertical canvas is 32x128 */
#define PHYS_W 128
#define PHYS_H 32
#define VIRT_W 32
#define VIRT_H 128

#define WPM_HISTORY_LEN 28
#define TOAST_DURATION_MS 1400
#define SLEEP_PET_IDLE_MS 10000
#define OLED_FAST_MS 125 /* 8 FPS during active typing / animations / toasts */
#define OLED_SLOW_MS 625 /* ~1.6 FPS when idle > 5s on non-animated pages */
#define OLED_IDLE_SLOWDOWN_MS 5000
#define OLED_CYCLE_SPD_COUNT 6

/* 6-level adjustable OLED auto-cycle interval table (fastest -> slowest) */
static const uint16_t oled_cycle_secs[OLED_CYCLE_SPD_COUNT] = {10, 20, 30, 60, 120, 300};
static const char *const oled_cycle_labels[OLED_CYCLE_SPD_COUNT] = {
    "10S", "20S", "30S", "1MIN", "2MIN", "5MIN",
};

static uint8_t oled_default_cycle_spd_idx(void) {
    uint16_t target = CONFIG_SOFLE_OLED_AUTO_CYCLE_SEC;
    uint8_t best = 2; /* 30S default */
    uint32_t best_diff = 0xFFFFU;
    for (uint8_t i = 0; i < OLED_CYCLE_SPD_COUNT; i++) {
        uint32_t d = (oled_cycle_secs[i] > target) ? (oled_cycle_secs[i] - target)
                                                   : (target - oled_cycle_secs[i]);
        if (d < best_diff) {
            best_diff = d;
            best = i;
        }
    }
    return best;
}

#define CANVAS_FMT LV_COLOR_FORMAT_L8
#define CANVAS_BUF_BYTES                                                                           \
    LV_CANVAS_BUF_SIZE(PHYS_W, PHYS_H, LV_COLOR_FORMAT_GET_BPP(CANVAS_FMT),                        \
                       LV_DRAW_BUF_STRIDE_ALIGN)

static uint8_t lv_canvas_buf[CANVAS_BUF_BYTES];
static uint8_t vfb[VIRT_H][VIRT_W]; /* 1 = lit pixel, 0 = dark */

static lv_obj_t *oled_canvas = NULL;
static bool screen_ready = false;

struct oled_state {
    uint8_t page;
    bool awake;

    /* Power & connectivity */
    uint8_t batt_local;
    uint8_t batt_remote;
    bool batt_remote_valid;
    bool usb_powered;

#if IS_CENTRAL_HALF
    enum zmk_transport transport;
    uint8_t bt_profile;
    bool bt_connected;
    bool bt_bonded;
    uint8_t layer_idx;
    char layer_name[8];
#else
    bool split_connected;
#endif

    bool caps_on;
    bool num_on;

    /* Typing & WPM telemetry */
    uint32_t key_count;
    uint16_t keys_this_sec;
    uint8_t wpm_curr;
    uint8_t wpm_peak;
    uint8_t wpm_hist[WPM_HISTORY_LEN];
    int64_t last_key_ms;
    uint8_t bongo_tap_toggle; /* 0 = left paw, 1 = right paw */
    int64_t bongo_tap_until_ms;

    /* Toast popup */
    char toast_l1[10];
    char toast_l2[10];
    int64_t toast_until_ms;

    /* Animation tick counter & adaptive FPS state */
    uint32_t frame;
    int64_t last_wpm_sample_ms;
    uint32_t curr_period_ms;

    /* Automatic carousel cycling across all 8 OLED effects + shallow-sleep bar */
    bool auto_cycle;
    uint8_t cycle_spd_idx; /* 0..5 index into oled_cycle_secs[] */
    int64_t last_auto_cycle_ms;
    int64_t last_activity_ms;

    /* Dual-screen linked state (EYES + WALK cross-screen stage) */
    uint16_t link_tick;     /* 0..2047 phase-locked 8Hz tick across L+R */
    uint8_t eye_gaze;       /* 0=center, 1=left, 2=right, 3=up, 4=down, 5=cross */
    uint8_t eye_mood;       /* 0=norm, 1=happy, 2=angry, 3=starry, 4=sleepy, 5=wink */
    int64_t gaze_lock_until;
    int16_t pet_world_x;    /* -16..79 in 68px virtual L+gap+R stage */
    bool pet_dir_left;      /* false = walking L->R, true = walking R->L */
    bool pet_dash;          /* true = fast typing zoomie */
    int64_t last_link_sync_ms;
};

static struct oled_state ost = {
    .page = CONFIG_SOFLE_OLED_DEFAULT_MODE,
    .awake = true,
    .batt_local = 100,
    .batt_remote = 0,
    .batt_remote_valid = false,
    .usb_powered = false,
#if IS_CENTRAL_HALF
    .transport = ZMK_TRANSPORT_BLE,
    .bt_profile = 0,
    .bt_connected = false,
    .bt_bonded = false,
    .layer_idx = 0,
    .layer_name = "BASE",
#else
    .split_connected = false,
#endif
    .caps_on = false,
    .num_on = false,
    .key_count = 0,
    .keys_this_sec = 0,
    .wpm_curr = 0,
    .wpm_peak = 0,
    .wpm_hist = {0},
    .last_key_ms = 0,
    .bongo_tap_toggle = 0,
    .bongo_tap_until_ms = 0,
    .toast_l1 = "",
    .toast_l2 = "",
    .toast_until_ms = 0,
    .frame = 0,
    .last_wpm_sample_ms = 0,
    .curr_period_ms = OLED_FAST_MS,
    .auto_cycle = IS_ENABLED(CONFIG_SOFLE_OLED_AUTO_CYCLE_DEFAULT),
    .cycle_spd_idx = 2, /* 30S default (overridden from Kconfig/NVS on init) */
    .last_auto_cycle_ms = 0,
    .last_activity_ms = 0,
    .link_tick = 0,
    .eye_gaze = 0,
    .eye_mood = 0,
    .gaze_lock_until = 0,
    .pet_world_x = 6,
    .pet_dir_left = false,
    .pet_dash = false,
    .last_link_sync_ms = 0,
};

static K_MUTEX_DEFINE(oled_lock);

static inline int64_t oled_cycle_interval_ms_locked(void) {
    uint8_t idx = MIN(ost.cycle_spd_idx, (uint8_t)(OLED_CYCLE_SPD_COUNT - 1));
    return (int64_t)oled_cycle_secs[idx] * 1000LL;
}

#if IS_ENABLED(CONFIG_SETTINGS)
struct oled_saved_prefs {
    uint8_t auto_cycle;
    uint8_t cycle_spd_idx;
};

static struct k_work_delayable oled_save_work;

static void oled_save_work_fn(struct k_work *work) {
    ARG_UNUSED(work);
    struct oled_saved_prefs prefs;
    k_mutex_lock(&oled_lock, K_FOREVER);
    prefs.auto_cycle = ost.auto_cycle ? 1 : 0;
    prefs.cycle_spd_idx = ost.cycle_spd_idx;
    k_mutex_unlock(&oled_lock);
    settings_save_one("sofle_oled/prefs", &prefs, sizeof(prefs));
}

static int oled_settings_set(const char *name, size_t len, settings_read_cb read_cb,
                             void *cb_arg) {
    const char *next;
    if (settings_name_steq(name, "prefs", &next) && !next) {
        if (len != sizeof(struct oled_saved_prefs)) {
            return -EINVAL;
        }
        struct oled_saved_prefs prefs;
        int rc = read_cb(cb_arg, &prefs, sizeof(prefs));
        if (rc >= 0) {
            k_mutex_lock(&oled_lock, K_FOREVER);
            ost.auto_cycle = (prefs.auto_cycle != 0);
            if (prefs.cycle_spd_idx < OLED_CYCLE_SPD_COUNT) {
                ost.cycle_spd_idx = prefs.cycle_spd_idx;
            }
            k_mutex_unlock(&oled_lock);
            return 0;
        }
        return rc;
    }
    return -ENOENT;
}

SETTINGS_STATIC_HANDLER_DEFINE(sofle_oled, "sofle_oled", NULL, oled_settings_set, NULL, NULL);

static void oled_queue_save(void) {
    k_work_reschedule(&oled_save_work, K_MSEC(CONFIG_ZMK_SETTINGS_SAVE_DEBOUNCE));
}
#else
static void oled_queue_save(void) {}
#endif

/* ============================================================================
 * Compact 5x7 Pixel Font (uppercase ASCII + digits + symbols)
 * Each glyph is 5 columns x 7 rows (LSB = top row)
 * ============================================================================ */
static const uint8_t *get_glyph_5x7(char c) {
    static const uint8_t g_space[5] = {0x00, 0x00, 0x00, 0x00, 0x00};
    static const uint8_t g_digits[10][5] = {
        {0x3E, 0x51, 0x49, 0x45, 0x3E}, /* 0 */
        {0x00, 0x42, 0x7F, 0x40, 0x00}, /* 1 */
        {0x42, 0x61, 0x51, 0x49, 0x46}, /* 2 */
        {0x21, 0x41, 0x45, 0x4B, 0x31}, /* 3 */
        {0x18, 0x14, 0x12, 0x7F, 0x10}, /* 4 */
        {0x27, 0x45, 0x45, 0x45, 0x39}, /* 5 */
        {0x3C, 0x4A, 0x49, 0x49, 0x30}, /* 6 */
        {0x01, 0x71, 0x09, 0x05, 0x03}, /* 7 */
        {0x36, 0x49, 0x49, 0x49, 0x36}, /* 8 */
        {0x06, 0x49, 0x49, 0x29, 0x1E}, /* 9 */
    };
    static const uint8_t g_alpha[26][5] = {
        {0x7E, 0x11, 0x11, 0x11, 0x7E}, /* A */
        {0x7F, 0x49, 0x49, 0x49, 0x36}, /* B */
        {0x3E, 0x41, 0x41, 0x41, 0x22}, /* C */
        {0x7F, 0x41, 0x41, 0x22, 0x1C}, /* D */
        {0x7F, 0x49, 0x49, 0x49, 0x41}, /* E */
        {0x7F, 0x09, 0x09, 0x09, 0x01}, /* F */
        {0x3E, 0x41, 0x49, 0x49, 0x7A}, /* G */
        {0x7F, 0x08, 0x08, 0x08, 0x7F}, /* H */
        {0x00, 0x41, 0x7F, 0x41, 0x00}, /* I */
        {0x20, 0x40, 0x41, 0x3F, 0x01}, /* J */
        {0x7F, 0x08, 0x14, 0x22, 0x41}, /* K */
        {0x7F, 0x40, 0x40, 0x40, 0x40}, /* L */
        {0x7F, 0x02, 0x0C, 0x02, 0x7F}, /* M */
        {0x7F, 0x04, 0x08, 0x10, 0x7F}, /* N */
        {0x3E, 0x41, 0x41, 0x41, 0x3E}, /* O */
        {0x7F, 0x09, 0x09, 0x09, 0x06}, /* P */
        {0x3E, 0x41, 0x51, 0x21, 0x5E}, /* Q */
        {0x7F, 0x09, 0x19, 0x29, 0x46}, /* R */
        {0x46, 0x49, 0x49, 0x49, 0x31}, /* S */
        {0x01, 0x01, 0x7F, 0x01, 0x01}, /* T */
        {0x3F, 0x40, 0x40, 0x40, 0x3F}, /* U */
        {0x1F, 0x20, 0x40, 0x20, 0x1F}, /* V */
        {0x3F, 0x40, 0x38, 0x40, 0x3F}, /* W */
        {0x63, 0x14, 0x08, 0x14, 0x63}, /* X */
        {0x07, 0x08, 0x70, 0x08, 0x07}, /* Y */
        {0x61, 0x51, 0x49, 0x45, 0x43}, /* Z */
    };
    static const uint8_t g_colon[5] = {0x00, 0x36, 0x36, 0x00, 0x00};
    static const uint8_t g_pct[5] = {0x23, 0x13, 0x08, 0x64, 0x62};
    static const uint8_t g_minus[5] = {0x08, 0x08, 0x08, 0x08, 0x08};
    static const uint8_t g_plus[5] = {0x08, 0x08, 0x3E, 0x08, 0x08};
    static const uint8_t g_dot[5] = {0x00, 0x60, 0x60, 0x00, 0x00};
    static const uint8_t g_slash[5] = {0x20, 0x10, 0x08, 0x04, 0x02};
    static const uint8_t g_excl[5] = {0x00, 0x00, 0x5F, 0x00, 0x00};
    static const uint8_t g_quest[5] = {0x02, 0x01, 0x51, 0x09, 0x06};
    static const uint8_t g_lt[5] = {0x08, 0x14, 0x22, 0x41, 0x00};
    static const uint8_t g_gt[5] = {0x41, 0x22, 0x14, 0x08, 0x00};

    if (c >= 'a' && c <= 'z') {
        c = (char)(c - 'a' + 'A');
    }
    if (c >= '0' && c <= '9') {
        return g_digits[c - '0'];
    }
    if (c >= 'A' && c <= 'Z') {
        return g_alpha[c - 'A'];
    }
    switch (c) {
    case ':':
        return g_colon;
    case '%':
        return g_pct;
    case '-':
        return g_minus;
    case '+':
        return g_plus;
    case '.':
        return g_dot;
    case '/':
        return g_slash;
    case '!':
        return g_excl;
    case '?':
        return g_quest;
    case '<':
        return g_lt;
    case '>':
        return g_gt;
    default:
        return g_space;
    }
}

/* ============================================================================
 * Virtual Framebuffer Drawing Primitives (32x128)
 * ============================================================================ */
static inline void fb_clear(void) { memset(vfb, 0, sizeof(vfb)); }

static inline void fb_px(int x, int y, uint8_t on) {
    if (x >= 0 && x < VIRT_W && y >= 0 && y < VIRT_H) {
        vfb[y][x] = on ? 1 : 0;
    }
}

static void fb_hline(int x, int y, int w, uint8_t on) {
    for (int i = 0; i < w; i++) {
        fb_px(x + i, y, on);
    }
}

static void fb_vline(int x, int y, int h, uint8_t on) {
    for (int i = 0; i < h; i++) {
        fb_px(x, y + i, on);
    }
}

static void fb_rect_fill(int x, int y, int w, int h, uint8_t on) {
    for (int j = 0; j < h; j++) {
        for (int i = 0; i < w; i++) {
            fb_px(x + i, y + j, on);
        }
    }
}

static void fb_rect_outline(int x, int y, int w, int h, uint8_t on) {
    fb_hline(x, y, w, on);
    fb_hline(x, y + h - 1, w, on);
    fb_vline(x, y, h, on);
    fb_vline(x + w - 1, y, h, on);
}

static void fb_char(int x, int y, char c, uint8_t on) {
    const uint8_t *g = get_glyph_5x7(c);
    for (int col = 0; col < 5; col++) {
        uint8_t bits = g[col];
        for (int row = 0; row < 7; row++) {
            if (bits & (1U << row)) {
                fb_px(x + col, y + row, on);
            }
        }
    }
}

static void fb_text(int x, int y, const char *s, uint8_t on) {
    int cx = x;
    while (*s) {
        fb_char(cx, y, *s, on);
        cx += 6;
        s++;
    }
}

static void fb_text_center(int y, const char *s, uint8_t on) {
    int len = (int)strlen(s);
    int w = (len > 0) ? (len * 6 - 1) : 0;
    int x = (VIRT_W - w) / 2;
    fb_text(x, y, s, on);
}

static void fb_text_2x_center(int y, const char *s, uint8_t on) {
    int len = (int)strlen(s);
    int w = (len > 0) ? (len * 11 - 1) : 0;
    int cx = (VIRT_W - w) / 2;
    while (*s) {
        const uint8_t *g = get_glyph_5x7(*s);
        for (int col = 0; col < 5; col++) {
            uint8_t bits = g[col];
            for (int row = 0; row < 7; row++) {
                if (bits & (1U << row)) {
                    fb_rect_fill(cx + col * 2, y + row * 2, 2, 2, on);
                }
            }
        }
        cx += 11;
        s++;
    }
}

/* ============================================================================
 * Hand-crafted Pixel Art: Bongo Cat (28x22)
 * ============================================================================ */
static void draw_bongo_cat(int ox, int oy, int state, uint32_t frame) {
    /* state: 0 = idle, 1 = left paw tap, 2 = right paw tap, 3 = sleeping */
    static const char *const head_awake[10] = {
        "....##..............##......",
        "...#..#............#..#.....",
        "..#....############....#....",
        "..#....................#....",
        ".#......................#...",
        ".#....##..........##....#...",
        ".#....##....##....##....#...",
        ".#.........#..#.........#...",
        ".#......................#...",
        "..#....................#....",
    };
    static const char *const head_blink[10] = {
        "....##..............##......",
        "...#..#............#..#.....",
        "..#....############....#....",
        "..#....................#....",
        ".#......................#...",
        ".#......................#...",
        ".#...###....##....###...#...",
        ".#.........#..#.........#...",
        ".#......................#...",
        "..#....................#....",
    };
    static const char *const body_idle[8] = {
        "..#....................#....",
        ".#......................#...",
        ".#..###............###..#...",
        ".#.#...#..........#...#.#...",
        "####...############...####..",
        "............................",
        "############################",
        "............................",
    };
    static const char *const body_left_tap[8] = {
        "..#....................#....",
        ".#......................#...",
        ".#................###...#...",
        ".#..####.........#...#..#...",
        "##.#....##########...####...",
        "...#####....................",
        "############################",
        "...#...#....................",
    };
    static const char *const body_right_tap[8] = {
        "..#....................#....",
        ".#......................#...",
        ".#..###.................#...",
        ".#.#...#.........####...#...",
        "####...##########....#.##...",
        "...................#####....",
        "############################",
        "...................#...#....",
    };
    static const char *const body_sleep[8] = {
        "..#....................#....",
        ".#......................#...",
        ".#...####........####...#...",
        ".#..#....#......#....#..#...",
        "############################",
        "............................",
        "############################",
        "............................",
    };

    bool blink = (state == 0 && (frame % 32) == 0);
    const char *const *head = (state == 3 || blink) ? head_blink : head_awake;
    const char *const *body = body_idle;
    if (state == 1) {
        body = body_left_tap;
    } else if (state == 2) {
        body = body_right_tap;
    } else if (state == 3) {
        body = body_sleep;
    }

    int y_bob = (state == 1 || state == 2) ? -1 : 0;

    for (int r = 0; r < 10; r++) {
        for (int c = 0; c < 28; c++) {
            if (head[r][c] == '#') {
                fb_px(ox + c, oy + r + y_bob, 1);
            }
        }
    }
    for (int r = 0; r < 8; r++) {
        for (int c = 0; c < 28; c++) {
            if (body[r][c] == '#') {
                fb_px(ox + c, oy + 10 + r, 1);
            }
        }
    }

    /* Animated effects above head */
    if (state == 3) {
        /* Floating Zzz */
        int z_phase = (frame / 4) % 4;
        fb_text(ox + 18, oy - 7 - (z_phase % 2), (z_phase < 2) ? "Z" : "Z", 1);
        if (z_phase >= 1) {
            fb_px(ox + 24, oy - 9, 1);
            fb_px(ox + 25, oy - 9, 1);
            fb_px(ox + 24, oy - 8, 1);
            fb_px(ox + 24, oy - 7, 1);
            fb_px(ox + 25, oy - 7, 1);
        }
    } else if (state == 1) {
        /* Left tap sparkle */
        fb_px(ox + 2, oy - 4, 1);
        fb_px(ox + 4, oy - 6, 1);
        fb_px(ox + 6, oy - 4, 1);
    } else if (state == 2) {
        /* Right tap music note */
        fb_vline(ox + 23, oy - 7, 5, 1);
        fb_px(ox + 24, oy - 7, 1);
        fb_px(ox + 25, oy - 6, 1);
        fb_rect_fill(ox + 21, oy - 3, 2, 2, 1);
    }
}

/* Mini battery gauge (20x7) */
static void draw_batt_row(int y, char prefix, uint8_t pct, bool valid, bool charging) {
    char buf[8];
    fb_char(1, y, prefix, 1);
    if (!valid) {
        fb_text(8, y, "--", 1);
        return;
    }

    /* Compact battery icon at x=8..20, percentage or bar */
    if (pct >= 100) {
        snprintf(buf, sizeof(buf), "100");
    } else {
        snprintf(buf, sizeof(buf), "%2u%c", pct, charging ? '+' : '%');
    }
    fb_text(8, y, buf, 1);

    /* Tiny 3px vertical charge bar at right edge x=28..30 */
    fb_rect_outline(27, y, 4, 7, 1);
    int fill = (pct * 5 + 50) / 100;
    if (fill > 5) {
        fill = 5;
    }
    if (fill > 0) {
        fb_rect_fill(28, y + 6 - fill, 2, fill, 1);
    }
}

/* ============================================================================
 * Top Pinned Status Bar (Y = 0..38) - Status + Live Shallow-Sleep Countdown Bar
 * ============================================================================ */
static void draw_top_bar(int shift_x, int64_t now_ms) {
#if IS_CENTRAL_HALF
    char buf[10];
    /* Row 1 (Y=1): Output (USB or BT1..5) + connection dot */
    if (ost.transport == ZMK_TRANSPORT_USB) {
        fb_text(1 + shift_x, 1, "USB", 1);
        fb_rect_fill(24 + shift_x, 2, 5, 5, 1);
    } else {
        snprintf(buf, sizeof(buf), "BT%u", ost.bt_profile + 1);
        fb_text(1 + shift_x, 1, buf, 1);
        if (ost.bt_connected) {
            /* Solid connected diamond */
            fb_rect_fill(24 + shift_x, 2, 5, 5, 1);
        } else if (ost.bt_bonded) {
            /* Disconnected X */
            fb_px(24 + shift_x, 2, 1);
            fb_px(28 + shift_x, 2, 1);
            fb_px(26 + shift_x, 4, 1);
            fb_px(24 + shift_x, 6, 1);
            fb_px(28 + shift_x, 6, 1);
        } else {
            /* Open/advertising hollow box blinking */
            if ((ost.frame / 4) % 2 == 0) {
                fb_rect_outline(24 + shift_x, 2, 5, 5, 1);
            }
        }
    }

    /* Row 2 (Y=10): Left battery */
    draw_batt_row(10, 'L', ost.batt_local, true, ost.usb_powered);

    /* Row 3 (Y=19): Right battery */
    draw_batt_row(19, 'R', ost.batt_remote, ost.batt_remote_valid, false);

    /* Row 4 (Y=28): Layer pill + CAPS indicator */
    if (ost.caps_on) {
        fb_rect_fill(1, 28, 30, 9, 1);
        fb_text_center(29, "CAPS", 0);
    } else {
        fb_rect_fill(1, 28, 25, 9, 1);
        fb_text(2, 29, ost.layer_name, 0);
        /* Tiny RGB ambient status indicator dot on right */
        struct sofle_rgb_status rs;
        sofle_rgb_get_status(&rs);
        if (rs.ambient_on) {
            fb_rect_fill(28, 30, 3, 5, 1);
        } else {
            fb_rect_outline(28, 30, 3, 5, 1);
        }
    }
#else
    /* Peripheral Half Top Bar */
    fb_text_center(1, ost.split_connected ? "R-LNK" : "R-SRC", 1);
    draw_batt_row(11, 'R', ost.batt_local, true, ost.usb_powered);

    if (ost.caps_on) {
        fb_rect_fill(1, 22, 30, 9, 1);
        fb_text_center(23, "CAPS", 0);
    } else {
        struct sofle_rgb_status rs;
        sofle_rgb_get_status(&rs);
        fb_text_center(23, rs.ambient_on ? "RGB+" : "SOFLE", 1);
    }
#endif

    /* Divider line doubles as live shallow-sleep (idle) countdown bar (Y = 38):
     * Full 30px right after typing -> shrinks to 0px at CONFIG_ZMK_IDLE_TIMEOUT (2 min).
     * Subtle scale dots every 6px (~24s each) keep the frame clean; blinks in final 15s. */
    for (int tx = 1; tx <= 30; tx += 6) {
        fb_px(tx, 38, 1);
    }
    fb_px(30, 38, 1);
#if CONFIG_ZMK_IDLE_TIMEOUT > 0
    int64_t idle_ms = (ost.last_activity_ms > 0 && now_ms > ost.last_activity_ms)
                          ? (now_ms - ost.last_activity_ms)
                          : 0;
    int64_t rem_ms = (int64_t)CONFIG_ZMK_IDLE_TIMEOUT - idle_ms;
    if (rem_ms < 0) {
        rem_ms = 0;
    }
    int sleep_w = (int)((rem_ms * 30LL + (int64_t)CONFIG_ZMK_IDLE_TIMEOUT - 1LL) /
                        (int64_t)CONFIG_ZMK_IDLE_TIMEOUT);
    sleep_w = CLAMP(sleep_w, 0, 30);
    bool warn_blink = (rem_ms > 0 && rem_ms <= 15000 && ((ost.frame / 2) % 2) == 0);
    if (sleep_w > 0 && !warn_blink) {
        fb_hline(1, 38, sleep_w, 1);
    }
#else
    fb_hline(1, 38, 30, 1);
#endif
}

/* ============================================================================
 * Page Indicator Footer (Y = 119..127)
 * ============================================================================ */
static void draw_footer(uint8_t page, int64_t now_ms) {
    fb_hline(1, 118, 30, 1);
    /* Eight compact page indicators centered across 32px width (x = 1,5,9,13,17,21,25,29) */
    for (int i = 0; i < SOFLE_OLED_PAGE_COUNT; i++) {
        int dx = 1 + i * 4;
        if (i == page) {
            fb_rect_fill(dx, 120, 3, 4, 1);
        } else {
            fb_rect_fill(dx, 122, 2, 2, 1);
        }
    }
    /* Sleek 1px progress bar along bottom edge when auto-cycle carousel is active */
    if (ost.auto_cycle) {
        int64_t interval_ms = oled_cycle_interval_ms_locked();
        int64_t elapsed = (ost.last_auto_cycle_ms > 0 && now_ms > ost.last_auto_cycle_ms)
                              ? (now_ms - ost.last_auto_cycle_ms)
                              : 0;
        int prog = (int)((elapsed * 30LL) / interval_ms);
        prog = CLAMP(prog, 1, 30);
        fb_hline(1, 126, prog, 1);
    }
}

/* ============================================================================
 * Page 1: Interactive Bongo Cat Pet
 * ============================================================================ */
static void draw_page_pet(int64_t now_ms) {
    int cat_state = 0;
    if (now_ms < ost.bongo_tap_until_ms) {
        cat_state = ost.bongo_tap_toggle ? 2 : 1;
    } else if (ost.last_key_ms == 0 || (now_ms - ost.last_key_ms) > SLEEP_PET_IDLE_MS) {
        cat_state = 3; /* Sleeping */
    }

    draw_bongo_cat(2, 50, cat_state, ost.frame);

    /* Big live WPM (central) or tap count (peripheral) */
    char num[16];
#if IS_CENTRAL_HALF
    fb_text_center(76, "WPM", 1);
    snprintf(num, sizeof(num), "%u", ost.wpm_curr);
    fb_text_2x_center(86, num, 1);

    if (cat_state == 3) {
        fb_text_center(105, "ZZZ..", 1);
    } else if (ost.wpm_curr >= 60) {
        fb_text_center(105, "FAST!", 1);
    } else {
        fb_text_center(105, "BONGO", 1);
    }
#else
    fb_text_center(76, "TAPS", 1);
    if (ost.key_count >= 10000) {
        snprintf(num, sizeof(num), "%uK", (unsigned)(ost.key_count / 1000));
    } else {
        snprintf(num, sizeof(num), "%u", (unsigned)ost.key_count);
    }
    fb_text_center(89, num, 1);
    fb_text_center(105, (cat_state == 3) ? "ZZZ.." : "MEOW", 1);
#endif
}

/* ============================================================================
 * Page 2: Live WPM / Speed Waveform + Session Key Odometer
 * ============================================================================ */
static void draw_page_wpm(void) {
    /* Waveform frame: x=1..30 (30px), y=42..75 (34px) */
    fb_rect_outline(1, 42, 30, 34, 1);

    uint8_t max_v = 20;
    for (int i = 0; i < WPM_HISTORY_LEN; i++) {
        if (ost.wpm_hist[i] > max_v) {
            max_v = ost.wpm_hist[i];
        }
    }

    for (int i = 0; i < WPM_HISTORY_LEN; i++) {
        uint8_t val = ost.wpm_hist[i];
        int bar_h = (val * 30) / max_v;
        if (bar_h > 30) {
            bar_h = 30;
        }
        int x = 2 + i;
        if (bar_h > 0) {
            /* Bright crest pixel + subtle vertical bar */
            fb_px(x, 74 - bar_h, 1);
            for (int y = 74 - bar_h + 1; y <= 74; y++) {
                if (((y + i) & 1) == 0 || y == 74) {
                    fb_px(x, y, 1);
                }
            }
        }
    }

    char buf[10];
    snprintf(buf, sizeof(buf), "W:%3u", ost.wpm_curr);
    fb_text(1, 79, buf, 1);

    snprintf(buf, sizeof(buf), "P:%3u", ost.wpm_peak);
    fb_text(1, 89, buf, 1);

    fb_hline(3, 98, 26, 1);

    /* Session keystroke odometer */
    fb_text_center(100, "KEYS", 1);
    if (ost.key_count >= 100000) {
        snprintf(buf, sizeof(buf), "%uK", (unsigned)(ost.key_count / 1000));
    } else {
        snprintf(buf, sizeof(buf), "%05u", (unsigned)ost.key_count);
    }
    fb_text_center(109, buf, 1);
}

/* ============================================================================
 * Page 3: Enhanced Telemetry Dashboard + Burn-In-Safe Starfield Animation
 * ============================================================================ */
static void draw_page_dashboard(int64_t now_ms) {
    struct sofle_rgb_status rs;
    sofle_rgb_get_status(&rs);

    static const char *const eff_names[] = {
        "RIP", "CRS", "SPL", "RBM", "PIN", "BCN", "AUR", "SWL", "RDR", "STR", "BRH", "SLD", "UDG",
    };
    const char *ename = (rs.effect < SOFLE_RGB_EFF_COUNT) ? eff_names[rs.effect] : "RGB";

    char buf[10];
    snprintf(buf, sizeof(buf), "R:%s", rs.ambient_on ? ename : "OFF");
    fb_text(1, 42, buf, 1);

    snprintf(buf, sizeof(buf), "%2uMA", (unsigned)rs.est_ma);
    fb_text(1, 51, buf, 1);

    const char *pwr_lbl = rs.usb_powered ? "USB+" : (rs.battery_boost ? "BST!" : "BAT!");
    snprintf(buf, sizeof(buf), "%s", pwr_lbl);
    fb_text(1, 60, buf, 1);

    /* Uptime HH:MM */
    uint32_t mins = (uint32_t)(now_ms / 60000);
    uint32_t hrs = (mins / 60) % 100;
    mins %= 60;
    snprintf(buf, sizeof(buf), "%02u:%02u", hrs, mins);
    fb_text(1, 69, buf, 1);

    /* Burn-in protection starfield + bouncing pixel block (Y = 80..115) */
    fb_rect_outline(1, 80, 30, 35, 1);

    /* 6 drifting stars */
    static const uint8_t star_y[6] = {84, 90, 96, 102, 108, 112};
    static const uint8_t star_spd[6] = {1, 2, 1, 3, 2, 1};
    for (int i = 0; i < 6; i++) {
        int sx = 2 + (int)((ost.frame * star_spd[i] + i * 7) % 28);
        fb_px(sx, star_y[i], 1);
    }

    /* Smooth bouncing 3x3 pixel cube */
    int bx_cycle = (int)(ost.frame % 48);
    int bx = (bx_cycle < 24) ? bx_cycle : (48 - bx_cycle); /* 0..24 */
    int by_cycle = (int)((ost.frame * 2) % 56);
    int by = (by_cycle < 28) ? by_cycle : (56 - by_cycle); /* 0..28 */
    fb_rect_fill(3 + bx, 82 + by, 3, 3, 1);
}

/* ============================================================================
 * Bresenham Line & Circle Helpers (for Weather Radar & Animations)
 * ============================================================================ */
static void fb_line(int x0, int y0, int x1, int y1, uint8_t on) {
    int dx = (x1 > x0) ? (x1 - x0) : (x0 - x1);
    int sx = (x0 < x1) ? 1 : -1;
    int dy = -((y1 > y0) ? (y1 - y0) : (y0 - y1));
    int sy = (y0 < y1) ? 1 : -1;
    int err = dx + dy;

    for (;;) {
        fb_px(x0, y0, on);
        if (x0 == x1 && y0 == y1) {
            break;
        }
        int e2 = 2 * err;
        if (e2 >= dy) {
            err += dy;
            x0 += sx;
        }
        if (e2 <= dx) {
            err += dx;
            y0 += sy;
        }
    }
}

static void fb_circle(int cx, int cy, int r, uint8_t on) {
    int x = r;
    int y = 0;
    int err = 1 - x;
    while (x >= y) {
        fb_px(cx + x, cy + y, on);
        fb_px(cx + y, cy + x, on);
        fb_px(cx - y, cy + x, on);
        fb_px(cx - x, cy + y, on);
        fb_px(cx - x, cy - y, on);
        fb_px(cx - y, cy - x, on);
        fb_px(cx + y, cy - x, on);
        fb_px(cx + x, cy - y, on);
        y++;
        if (err < 0) {
            err += 2 * y + 1;
        } else {
            x--;
            err += 2 * (y - x + 1);
        }
    }
}

/* ============================================================================
 * Page 4: Luna Pixel Dog (Sit / Walk / Run / Caps-Lock Bark!)
 * ============================================================================ */
static void draw_luna_dog(int ox, int oy, int mode, uint32_t frame) {
    /* mode: 0 = sit, 1 = walk, 2 = run, 3 = bark (Caps Lock!) */
    static const char *const dog_sit[16] = {
        "................##..##......",
        "...............###.###......",
        "...............#######......",
        "..............##.#.###......",
        "..............########......",
        "...............######.......",
        ".............########.......",
        "............#########.......",
        "......##...##########.......",
        ".....###..###########.......",
        "......##############........",
        ".......############.........",
        "........###....###..........",
        "........###....###..........",
        ".......####...####..........",
        "............................",
    };
    static const char *const dog_walk1[16] = {
        ".................##..##.....",
        "................###.###.....",
        "................#######.....",
        "...............##.#.###.....",
        "...............########.....",
        ".....##.........######......",
        "....###....##########.......",
        ".....################.......",
        "......###############.......",
        ".......#############........",
        ".......###......###.........",
        "......###........###........",
        ".....###..........###.......",
        "............................",
        "............................",
        "............................",
    };
    static const char *const dog_walk2[16] = {
        ".................##..##.....",
        "................###.###.....",
        "................#######.....",
        "...............##.#.###.....",
        "...............########.....",
        "......##........######......",
        ".....###...##########.......",
        "......###############.......",
        "......###############.......",
        ".......#############........",
        "........###....###..........",
        ".........###..###...........",
        ".........###..###...........",
        "............................",
        "............................",
        "............................",
    };
    static const char *const dog_run1[16] = {
        "..................##..##....",
        ".................###.###....",
        ".................#######....",
        "................##.#.###....",
        "................########....",
        "###..............######.....",
        "..###################.......",
        "....#################.......",
        ".....###############........",
        "....###..........###........",
        "..###..............###......",
        "............................",
        "............................",
        "............................",
        "............................",
        "............................",
    };
    static const char *const dog_run2[16] = {
        "..................##..##....",
        ".................###.###....",
        ".................#######....",
        "................##.#.###....",
        "................########....",
        "..##.............######.....",
        "....#################.......",
        ".....################.......",
        "......##############........",
        "........###....###..........",
        "........##......##..........",
        "............................",
        "............................",
        "............................",
        "............................",
        "............................",
    };
    static const char *const dog_bark[16] = {
        "...............##..##.......",
        "..............###.###.......",
        "..............#######.......",
        ".............##.#.####......",
        ".............########.......",
        "..............#####.###.....",
        ".............#########......",
        "............#########.......",
        "......##...##########.......",
        ".....###..###########.......",
        "......##############........",
        ".......############.........",
        "........###....###..........",
        "........###....###..........",
        ".......####...####..........",
        "............................",
    };

    const char *const *spr = dog_sit;
    if (mode == 3) {
        spr = ((frame / 2) % 2) ? dog_bark : dog_sit;
    } else if (mode == 2) {
        spr = (frame % 2) ? dog_run1 : dog_run2;
    } else if (mode == 1) {
        spr = ((frame / 2) % 2) ? dog_walk1 : dog_walk2;
    }

    int y_off = (mode == 2 && (frame % 2)) ? -1 : 0;
    for (int r = 0; r < 16; r++) {
        for (int c = 0; c < 28; c++) {
            if (spr[r][c] == '#') {
                fb_px(ox + c, oy + r + y_off, 1);
            }
        }
    }

    /* Animated ground line + scrolling pebbles */
    int gy = oy + 16;
    fb_hline(1, gy, 30, 1);
    if (mode == 1 || mode == 2) {
        int spd = (mode == 2) ? 3 : 1;
        for (int i = 0; i < 4; i++) {
            int gx = 30 - (int)((frame * spd + i * 8) % 29);
            fb_px(gx, gy + 2, 1);
        }
    }

    /* Extra mood effects */
    if (mode == 3) {
        /* Bark exclamation & sound arcs */
        if ((frame / 2) % 2) {
            fb_text(ox + 22, oy - 8, "!", 1);
            fb_px(ox + 26, oy + 2, 1);
            fb_px(ox + 27, oy + 4, 1);
            fb_px(ox + 26, oy + 6, 1);
        }
    } else if (mode == 2) {
        /* Speed dust puffs behind paws */
        fb_px(ox + (frame % 3), oy + 12, 1);
        fb_px(ox + 2 + (frame % 2), oy + 14, 1);
    } else if (mode == 0 && (frame % 16) < 4) {
        /* Happy wagging tail pixel */
        fb_px(ox + 4, oy + 7, 1);
        fb_px(ox + 3, oy + 6, 1);
    }
}

static void draw_page_luna(int64_t now_ms) {
    int mode = 0;
    if (ost.caps_on) {
        mode = 3; /* Bark on Caps Lock! */
    } else if (ost.wpm_curr >= 50 || (now_ms < ost.bongo_tap_until_ms && ost.wpm_curr >= 35)) {
        mode = 2; /* Sprint */
    } else if (ost.wpm_curr > 0 || (ost.last_key_ms > 0 && (now_ms - ost.last_key_ms) < 2500)) {
        mode = 1; /* Walk */
    }

    draw_luna_dog(2, 52, mode, ost.frame);

    static const char *const mood_lbl[] = {"SIT", "WALK", "RUN!", "BARK!"};
    fb_text_center(76, "LUNA", 1);

    char num[8];
    if (mode == 3) {
        fb_rect_fill(0, 88, 32, 11, 1);
        fb_text_center(90, "WOOF!", 0);
    } else {
        snprintf(num, sizeof(num), "%u", ost.wpm_curr);
        fb_text_2x_center(86, num, 1);
    }
    fb_text_center(105, mood_lbl[mode], 1);
}

/* ============================================================================
 * Page 5: Matrix Digital Rain + Hex Keystroke Counter
 * ============================================================================ */
static void draw_page_matrix(int64_t now_ms) {
    /* Rain viewport: x=1..30, y=41..101 (height 61) */
    fb_rect_outline(1, 41, 30, 61, 1);

    static const uint8_t col_x[6] = {3, 8, 13, 18, 23, 27};
    static const uint8_t col_spd[6] = {2, 3, 1, 2, 3, 2};
    static const uint8_t col_len[6] = {14, 18, 12, 16, 20, 13};
    static const uint8_t col_off[6] = {0, 17, 35, 9, 28, 46};

    bool boost = (now_ms < ost.bongo_tap_until_ms);

    for (int c = 0; c < 6; c++) {
        int step = (int)(ost.frame * col_spd[c] + col_off[c] + (ost.key_count * (c + 1)));
        int head_y = 42 + (step % 76) - 10;

        for (int t = 0; t < col_len[c]; t++) {
            int y = head_y - t * 2;
            if (y < 42 || y > 100) {
                continue;
            }
            if (t == 0) {
                /* Bright 2x2 rain head */
                fb_rect_fill(col_x[c], y, 2, 2, 1);
            } else if (t < 4 || (boost && c == (int)(ost.key_count % 6))) {
                /* Dense upper glyph trail */
                uint8_t hash = (uint8_t)((y * 13 + c * 7 + ost.frame) & 3);
                fb_px(col_x[c] + (hash & 1), y, 1);
                if (hash != 0) {
                    fb_px(col_x[c] + ((hash >> 1) & 1), y + 1, 1);
                }
            } else {
                /* Fading sparse tail */
                if (((y + ost.frame + c) % 3) == 0) {
                    fb_px(col_x[c] + ((y + c) & 1), y, 1);
                }
            }
        }
    }

    char hex[10];
    snprintf(hex, sizeof(hex), "%04X", (unsigned)(ost.key_count & 0xFFFF));
    fb_text_center(105, hex, 1);
}

/* ============================================================================
 * Page 6: Doppler Weather Radar + Dynamic Sky (Clear / Cloud / Storm)
 * ============================================================================ */
static void draw_page_radar(int64_t now_ms) {
    /* 16-direction integer lookup table (radius 13) */
    static const int8_t sweep_dx[16] = {0, 5, 9, 12, 13, 12, 9, 5, 0, -5, -9, -12, -13, -12, -9, -5};
    static const int8_t sweep_dy[16] = {-13, -12, -9, -5, 0, 5, 9, 12, 13, 12, 9, 5, 0, -5, -9, -12};

    const int cx = 16;
    const int cy = 56;

    /* Outer range ring (r=14) & inner range ring (r=7) */
    fb_circle(cx, cy, 14, 1);
    for (int i = 0; i < 16; i += 2) {
        fb_px(cx + sweep_dx[i] / 2, cy + sweep_dy[i] / 2, 1);
    }

    /* Dotted crosshairs */
    for (int d = -12; d <= 12; d += 3) {
        fb_px(cx + d, cy, 1);
        fb_px(cx, cy + d, 1);
    }

    /* Rotating radar sweep arm */
    uint8_t angle = (uint8_t)((ost.frame / 2) % 16);
    fb_line(cx, cy, cx + sweep_dx[angle], cy + sweep_dy[angle], 1);

    /* Simulated Doppler storm echoes (shift slightly with keystrokes) */
    static const int8_t echo_x[4] = {-6, 5, 7, -4};
    static const int8_t echo_y[4] = {-5, -6, 4, 7};
    static const uint8_t echo_ang[4] = {14, 2, 6, 10};
    for (int i = 0; i < 4; i++) {
        uint8_t age = (uint8_t)((angle + 16 - echo_ang[i]) % 16);
        if (age < 7) {
            int ex = cx + echo_x[i] + (int)((ost.key_count + i) % 3) - 1;
            int ey = cy + echo_y[i];
            fb_px(ex, ey, 1);
            if (age < 3) {
                fb_px(ex + 1, ey, 1);
                fb_px(ex, ey + 1, 1);
            }
        }
    }

    /* Lower section (Y = 74..115): Dynamic Weather Pixel Art by typing intensity */
    bool storm = ost.caps_on || (ost.wpm_curr >= 50);
    bool cloudy = !storm && (ost.wpm_curr > 0 ||
                             (ost.last_key_ms > 0 && (now_ms - ost.last_key_ms) < 4000));

    if (!cloudy && !storm) {
        /* Clear sunny sky: pulsing pixel sun */
        int sx = 16;
        int sy = 87;
        fb_circle(sx, sy, 4, 1);
        fb_rect_fill(sx - 2, sy - 2, 5, 5, 1);
        bool alt = ((ost.frame / 4) % 2) != 0;
        if (alt) {
            fb_vline(sx, sy - 9, 3, 1);
            fb_vline(sx, sy + 7, 3, 1);
            fb_hline(sx - 9, sy, 3, 1);
            fb_hline(sx + 7, sy, 3, 1);
        } else {
            fb_line(sx - 7, sy - 7, sx - 5, sy - 5, 1);
            fb_line(sx + 5, sy - 5, sx + 7, sy - 7, 1);
            fb_line(sx - 7, sy + 7, sx - 5, sy + 5, 1);
            fb_line(sx + 5, sy + 5, sx + 7, sy + 7, 1);
        }
        fb_text_center(105, "CLEAR", 1);
    } else {
        /* Drifting cumulus / cumulonimbus cloud */
        int drift = (int)((ost.frame / 6) % 5) - 2;
        int clx = 6 + drift;
        int cly = 80;
        static const char *const cloud[8] = {
            "......####..........",
            "....########........",
            "...##########.###...",
            ".##################.",
            "####################",
            "####################",
            ".##################.",
            "....................",
        };
        for (int r = 0; r < 8; r++) {
            for (int c = 0; c < 20; c++) {
                if (cloud[r][c] == '#') {
                    fb_px(clx + c, cly + r, 1);
                }
            }
        }

        if (storm) {
            /* Convective storm: flashing lightning bolt + heavy rain */
            if ((ost.frame % 4) < 2) {
                fb_line(16, 88, 13, 93, 1);
                fb_hline(13, 93, 5, 1);
                fb_line(17, 93, 13, 100, 1);
            }
            for (int i = 0; i < 4; i++) {
                int rx = 6 + i * 6;
                int ry = 89 + (int)((ost.frame * 2 + i * 3) % 10);
                fb_vline(rx, ry, 2, 1);
            }
            fb_text_center(105, "STORM", 1);
        } else {
            /* Gentle rain / cloud breeze */
            for (int i = 0; i < 3; i++) {
                int rx = 9 + i * 6;
                int ry = 89 + (int)((ost.frame + i * 4) % 9);
                fb_vline(rx, ry, 2, 1);
            }
            fb_text_center(105, "CLOUD", 1);
        }
    }
}

/* ============================================================================
 * Dual-Screen Linked State Packing & BLE Sync (Central -> Peripheral)
 *   - Keeps EYES blink/gaze/mood and WALK pet position phase-locked across L+R
 *   - Zero BLE traffic on non-linked pages or when idle/asleep
 * ============================================================================ */
#define LINK_WORLD_RIGHT_X0 36 /* Left OLED: 0..31, physical gap: 32..35, Right OLED: 36..67 */
#define LINK_PET_MIN_X 4
#define LINK_PET_MAX_X 48

#if IS_CENTRAL_HALF
static bool pos_is_left_half(uint32_t pos) {
    if (pos <= 5 || (pos >= 12 && pos <= 17) || (pos >= 24 && pos <= 29) ||
        (pos >= 36 && pos <= 42) || (pos >= 50 && pos <= 54)) {
        return true;
    }
    return false;
}

static uint32_t oled_pack_link_state_locked(bool apply_page) {
    uint32_t pet_enc = (uint32_t)CLAMP(ost.pet_world_x + 16, 0, 95);
    uint32_t v = 0;
    v |= ((uint32_t)(ost.link_tick & 0x7FFU)) << 0;
    v |= ((uint32_t)(ost.eye_gaze & 0x7U)) << 11;
    v |= ((uint32_t)(ost.eye_mood & 0x7U)) << 14;
    v |= (pet_enc & 0x7FU) << 17;
    v |= (ost.pet_dir_left ? 1U : 0U) << 24;
    v |= (ost.pet_dash ? 1U : 0U) << 25;
    v |= ((uint32_t)(ost.page & 0x7U)) << 26;
    v |= (apply_page ? 1U : 0U) << 29;
    v |= (ost.auto_cycle ? 1U : 0U) << 30;
    return v;
}
#endif

#if !IS_CENTRAL_HALF
static void oled_unpack_link_state_locked(uint32_t v, int64_t now) {
    ost.link_tick = (uint16_t)(v & 0x7FFU);
    ost.eye_gaze = (uint8_t)((v >> 11) & 0x7U);
    ost.eye_mood = (uint8_t)((v >> 14) & 0x7U);
    int16_t pet_enc = (int16_t)((v >> 17) & 0x7FU);
    ost.pet_world_x = pet_enc - 16;
    ost.pet_dir_left = ((v >> 24) & 0x1U) != 0;
    ost.pet_dash = ((v >> 25) & 0x1U) != 0;
    ost.auto_cycle = ((v >> 30) & 0x1U) != 0;
    bool apply_page = ((v >> 29) & 0x1U) != 0;
    if (apply_page) {
        uint8_t p = (uint8_t)((v >> 26) & 0x7U);
        if (p < SOFLE_OLED_PAGE_COUNT) {
            ost.page = p;
        }
        ost.last_auto_cycle_ms = now;
    }
}
#endif

#if IS_CENTRAL_HALF && IS_ENABLED(CONFIG_ZMK_SPLIT_BLE) && DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)
static bool oled_pending_apply_page;

static void oled_push_link_work_fn(struct k_work *work) {
    ARG_UNUSED(work);
    k_mutex_lock(&oled_lock, K_FOREVER);
    bool apply_p = oled_pending_apply_page;
    oled_pending_apply_page = false;
    uint32_t packed = oled_pack_link_state_locked(apply_p);
    k_mutex_unlock(&oled_lock);

    struct zmk_behavior_binding binding = {
        .behavior_dev = DEVICE_DT_NAME(DT_DRV_INST(0)),
        .param1 = OLED_SYNC_LINK,
        .param2 = packed,
    };
    struct zmk_behavior_binding_event ev = {
        .position = 0,
        .timestamp = k_uptime_get(),
    };
    zmk_split_central_invoke_behavior(0, &binding, ev, true);
}
static K_WORK_DEFINE(oled_push_link_work, oled_push_link_work_fn);

static void oled_queue_link_sync_locked(int64_t now, bool apply_page) {
    if (apply_page) {
        oled_pending_apply_page = true;
    }
    ost.last_link_sync_ms = now;
    k_work_submit_to_queue(zmk_workqueue_lowprio_work_q(), &oled_push_link_work);
}
#else
static inline void oled_queue_link_sync_locked(int64_t now, bool apply_page) {
    ARG_UNUSED(now);
    ARG_UNUSED(apply_page);
}
#endif

/* Advance shared dual-screen phase & animation state each render tick */
static void oled_step_linked_state_locked(int64_t now) {
    ost.link_tick = (uint16_t)((ost.link_tick + 1U) & 0x7FFU);

    bool is_linked_page =
        (ost.page == SOFLE_OLED_PAGE_EYES || ost.page == SOFLE_OLED_PAGE_WALK);
    if (!is_linked_page) {
        return;
    }

    bool idle_sleep =
        (ost.last_key_ms == 0 || (now - ost.last_key_ms) > SLEEP_PET_IDLE_MS);

    /* Advance cross-screen pet position symmetrically on both halves */
    if (!idle_sleep || ost.page == SOFLE_OLED_PAGE_WALK) {
        bool walk_sleep =
            (ost.last_key_ms > 0 && (now - ost.last_key_ms) > (SLEEP_PET_IDLE_MS + 4000));
        if (!walk_sleep) {
            int step = ost.pet_dash ? 2 : 1;
            if ((ost.link_tick % 2U) == 0U || ost.pet_dash) {
                if (ost.pet_dir_left) {
                    ost.pet_world_x -= step;
                    if (ost.pet_world_x <= LINK_PET_MIN_X) {
                        ost.pet_world_x = LINK_PET_MIN_X;
                        ost.pet_dir_left = false;
                    }
                } else {
                    ost.pet_world_x += step;
                    if (ost.pet_world_x >= LINK_PET_MAX_X) {
                        ost.pet_world_x = LINK_PET_MAX_X;
                        ost.pet_dir_left = true;
                    }
                }
            }
        }
    }

#if IS_CENTRAL_HALF
    uint8_t prev_mood = ost.eye_mood;
    uint8_t prev_gaze = ost.eye_gaze;
    bool prev_dash = ost.pet_dash;

    ost.pet_dash = (ost.wpm_curr >= 35);

    if (ost.caps_on) {
        ost.eye_mood = 2; /* Angry / fierce alert */
    } else if (ost.layer_idx > 0) {
        ost.eye_mood = 1; /* Happy ^ ^ */
    } else if (ost.wpm_curr >= 45) {
        ost.eye_mood = 3; /* Starry hyped */
    } else if (idle_sleep) {
        ost.eye_mood = 4; /* Sleepy zZ */
    } else if ((ost.link_tick % 96U) >= 90U) {
        ost.eye_mood = 5; /* Periodic cute wink easter egg */
    } else {
        ost.eye_mood = 0; /* Normal interactive gaze */
    }

    /* Autonomous glance choreography when not locked by recent typing */
    if (now >= ost.gaze_lock_until) {
        static const uint8_t idle_gaze_seq[8] = {0, 1, 0, 2, 0, 5, 3, 0};
        ost.eye_gaze = idle_gaze_seq[(ost.link_tick / 18U) & 7U];
    }

    bool state_changed =
        (prev_mood != ost.eye_mood) || (prev_gaze != ost.eye_gaze) || (prev_dash != ost.pet_dash);
    bool debounce_ok = (now - ost.last_link_sync_ms) >= 400;
    bool heartbeat_due = (!idle_sleep) && ((now - ost.last_link_sync_ms) >= 3000);

    if ((state_changed && debounce_ok) || heartbeat_due) {
        oled_queue_link_sync_locked(now, false);
    }
#else
    /* Peripheral local fallback when disconnected from Central */
    if (!ost.split_connected) {
        if (ost.caps_on) {
            ost.eye_mood = 2;
        } else if (idle_sleep) {
            ost.eye_mood = 4;
        } else {
            ost.eye_mood = 0;
        }
        ost.pet_dash = (ost.wpm_curr >= 35);
    }
#endif
}

/* ============================================================================
 * Page 7: Dual-Screen Linked Cyber Eyes (Left OLED = Left Eye, Right = Right Eye)
 * ============================================================================ */
static void draw_rounded_eye_fill(int x, int y, int w, int h, int color) {
    fb_rect_fill(x + 2, y, w - 4, h, color);
    fb_rect_fill(x + 1, y + 1, w - 2, h - 2, color);
    fb_rect_fill(x, y + 3, w, h - 6, color);
}

static void draw_page_eyes(int64_t now_ms) {
    ARG_UNUSED(now_ms);
    bool is_left = (IS_CENTRAL_HALF != 0);
    uint8_t mood = ost.eye_mood;
    uint8_t gaze = ost.eye_gaze;
    bool blink = ((ost.link_tick % 32U) >= 30U);

    if (mood == 4) {
        /* Sleepy closed eye arc + floating zZ */
        for (int i = 0; i < 3; i++) {
            fb_hline(4, 72 + i, 24, 1);
        }
        fb_rect_fill(3, 70, 3, 3, 1);
        fb_rect_fill(26, 70, 3, 3, 1);
        fb_rect_fill(6, 75, 20, 2, 1);

        int z_bob = (int)((ost.link_tick / 4U) % 5U);
        fb_text(is_left ? 18 : 6, 46 + z_bob, "Z", 1);
        fb_text(is_left ? 10 : 18, 56 - (z_bob / 2), "z", 1);
        fb_text_center(105, "ZZZ..", 1);
        return;
    }

    if (mood == 1) {
        /* Happy ^ ^ smiling eyes + cute blush marks */
        fb_hline(7, 42, 18, 1);
        for (int t = 0; t < 4; t++) {
            fb_line(4, 74 + t, 15, 58 + t, 1);
            fb_line(16, 58 + t, 27, 74 + t, 1);
        }
        /* Cute cheek blush lines */
        for (int i = 0; i < 3; i++) {
            int bx = 6 + i * 7;
            fb_line(bx, 86, bx + 2, 83, 1);
        }
        fb_text_center(105, "HAPPY", 1);
        return;
    }

    if (mood == 5 && is_left) {
        /* Left eye playful '>' wink while Right eye smiles wide */
        fb_hline(6, 44, 18, 1);
        for (int t = 0; t < 3; t++) {
            fb_line(6, 58 + t, 24, 68 + t, 1);
            fb_line(24, 70 + t, 6, 80 + t, 1);
        }
        fb_text_center(105, "WINK!", 1);
        return;
    }

    if (mood == 0 && blink) {
        /* Phase-locked synchronized blink across both screens */
        fb_hline(6, 46, 20, 1);
        fb_rect_fill(3, 68, 26, 4, 1);
        fb_rect_fill(6, 72, 20, 2, 1);
        fb_text_center(105, "BLINK", 1);
        return;
    }

    /* Open luminous rounded cyber eye socket (x=2..29, y=50..91) */
    draw_rounded_eye_fill(2, 50, 28, 42, 1);

    /* Compute pupil offset (dx, dy) */
    int dx = 0;
    int dy = 0;
    if (mood == 2) {
        /* Fierce inward stare toward center gap */
        dx = is_left ? 4 : -4;
        dy = 2;
    } else if (mood == 5 && !is_left) {
        /* Right eye glances gently toward winking Left eye */
        dx = -4;
        dy = 0;
    } else {
        switch (gaze) {
        case 1: /* Look Left together */
            dx = -5;
            break;
        case 2: /* Look Right together */
            dx = 5;
            break;
        case 3: /* Look Up */
            dy = -6;
            break;
        case 4: /* Look Down */
            dy = 6;
            break;
        case 5: /* Cross-eyed peek at each other! */
            dx = is_left ? 5 : -5;
            break;
        default:
            break;
        }
    }

    int px = 10 + dx; /* 12px wide pupil centered in 2..29 */
    int py = 62 + dy; /* 18px tall pupil centered in 50..91 */
    draw_rounded_eye_fill(px, py, 12, 18, 0);

    if (mood == 3) {
        /* Starry hyped eyes: pulsing 4-point pixel star inside pupil + corner sparkles */
        int cx = px + 6;
        int cy = py + 9;
        int arm = ((ost.link_tick / 2U) % 2U) ? 5 : 3;
        fb_hline(cx - arm, cy, arm * 2 + 1, 1);
        fb_vline(cx, cy - arm, arm * 2 + 1, 1);
        fb_rect_fill(cx - 1, cy - 1, 3, 3, 1);
        fb_px(4, 43, 1);
        fb_px(27, 43, 1);
        fb_px(is_left ? 27 : 4, 96, 1);
    } else {
        /* Glossy specular catchlights */
        fb_rect_fill(px + 2, py + 3, 3, 3, 1);
        fb_rect_fill(px + 8, py + 12, 2, 2, 1);
    }

    /* Eyebrow layer (Angry mode cuts a mirrored fierce brow across L+R!) */
    if (mood == 2) {
        /* Carve black wedge into top of eye socket + draw thick angled brow */
        for (int x = 2; x <= 29; x++) {
            int cut_y = is_left ? (49 + (x * 11) / 28) : (49 + ((29 - x) * 11) / 28);
            for (int y = 49; y <= cut_y; y++) {
                fb_px(x, y, 0);
            }
        }
        for (int t = 0; t < 2; t++) {
            if (is_left) {
                fb_line(3, 42 + t, 28, 52 + t, 1);
            } else {
                fb_line(28, 42 + t, 3, 52 + t, 1);
            }
        }
        fb_text_center(105, "CAPS!", 1);
    } else {
        /* Gentle eyebrow arch */
        fb_hline(6, 44, 20, 1);
        fb_px(5, 45, 1);
        fb_px(26, 45, 1);

        if (mood == 3) {
            fb_text_center(105, "HYPED", 1);
        } else if (mood == 5) {
            fb_text_center(105, "WINK!", 1);
        } else if (gaze == 1) {
            fb_text_center(105, "<- L", 1);
        } else if (gaze == 2) {
            fb_text_center(105, "R ->", 1);
        } else if (gaze == 5) {
            fb_text_center(105, "PEEK!", 1);
        } else {
            fb_text_center(105, is_left ? "EYE-L" : "EYE-R", 1);
        }
    }
}

/* ============================================================================
 * Page 8: Cross-Screen Walking Pet (68px Virtual Stage Spanning Left + Right)
 * ============================================================================ */
static void draw_sprite_world(const char *const *spr, int h, int w, int world_x, int y0,
                              bool flip_x, int view_x0) {
    for (int r = 0; r < h; r++) {
        for (int c = 0; c < w; c++) {
            int sc = flip_x ? (w - 1 - c) : c;
            if (spr[r][sc] == '#') {
                int sx = (world_x + c) - view_x0;
                if (sx >= 0 && sx < VIRT_W) {
                    fb_px(sx, y0 + r, 1);
                }
            }
        }
    }
}

static void draw_page_walk(int64_t now_ms) {
    bool is_left = (IS_CENTRAL_HALF != 0);
    int view_x0 = is_left ? 0 : LINK_WORLD_RIGHT_X0;
    bool sleeping =
        (ost.last_key_ms > 0 && (now_ms - ost.last_key_ms) > (SLEEP_PET_IDLE_MS + 4000));

    /* 1. Continuous sky: clouds seamlessly drift across Left -> Right */
    static const char *const mini_cloud[5] = {
        "...####.....",
        ".########...",
        "###########.",
        ".#########..",
        "............",
    };
    int c1_wx = (int)((ost.link_tick / 3U) % 84U) - 12;
    int c2_wx = ((c1_wx + 42 + 12) % 84) - 12;
    draw_sprite_world(mini_cloud, 5, 12, c1_wx, 43, false, view_x0);
    draw_sprite_world(mini_cloud, 5, 12, c2_wx, 52, false, view_x0);

    /* Subtle stars in upper sky */
    if (((ost.link_tick / 6U) % 2U) == 0U) {
        fb_px(is_left ? 5 : 26, 42, 1);
    } else {
        fb_px(is_left ? 24 : 7, 46, 1);
    }

    /* 2. Ground horizon + tiny grass tufts */
    fb_hline(0, 92, 32, 1);
    for (int g = 3; g < 30; g += 9) {
        fb_px(g, 91, 1);
        fb_px(g + 1, 90, 1);
    }

    /* 3. Pixel Cat sprite (18x14, facing right by default) */
    static const char *const cat_walk1[14] = {
        "...........#...#..",
        "..........###.###.",
        "..........#######.",
        "..........##.#.##.",
        "..........#######.",
        "..##.......#####..",
        ".#..#############.",
        ".#...############.",
        ".....############.",
        "......##########..",
        ".......##....##...",
        "......##......##..",
        ".....##........##.",
        "..................",
    };
    static const char *const cat_walk2[14] = {
        "...........#...#..",
        "..........###.###.",
        "..........#######.",
        "..........##.#.##.",
        "..........#######.",
        ".##........#####..",
        "..###############.",
        "...##############.",
        ".....############.",
        "......##########..",
        "........##..##....",
        "........##..##....",
        ".......##....##...",
        "..................",
    };
    static const char *const cat_sleep[10] = {
        "....#...#.......",
        "...###.###......",
        "..#########.....",
        ".##--###--##....",
        ".############...",
        "##############..",
        ".############...",
        "..##########....",
        "................",
        "................",
    };

    int px = ost.pet_world_x;
    bool pet_visible = (px + 18 > view_x0) && (px < view_x0 + VIRT_W);

    if (sleeping) {
        if (pet_visible) {
            draw_sprite_world(cat_sleep, 10, 16, px, 82, ost.pet_dir_left, view_x0);
            int zb = (int)((ost.link_tick / 4U) % 4U);
            fb_text(14, 65 + zb, "zZ", 1);
            fb_text_center(105, "NAP..", 1);
        } else {
            /* Quiet crescent moon on the empty companion screen */
            fb_circle(16, 70, 6, 1);
            fb_rect_fill(18, 64, 6, 12, 0);
            fb_text_center(105, "QUIET", 1);
        }
        return;
    }

    if (pet_visible) {
        const char *const *spr = ((ost.link_tick / (ost.pet_dash ? 1U : 2U)) % 2U) ? cat_walk1
                                                                                  : cat_walk2;
        int y_bob = (ost.pet_dash && (ost.link_tick % 2U)) ? -1 : 0;
        draw_sprite_world(spr, 14, 18, px, 78 + y_bob, ost.pet_dir_left, view_x0);

        /* Speed zoomie lines behind the running cat */
        if (ost.pet_dash) {
            int trail_wx = ost.pet_dir_left ? (px + 19) : (px - 5);
            for (int l = 0; l < 3; l++) {
                int sx = trail_wx - view_x0;
                if (sx >= 0 && sx + 3 < VIRT_W) {
                    fb_hline(sx, 81 + l * 3, 4, 1);
                }
            }
            fb_text_center(105, "DASH!", 1);
        } else {
            fb_text_center(105, "MEOW!", 1);
        }
    } else {
        /* Companion screen interacts with the traveling pet! */
        bool coming_here = is_left ? ost.pet_dir_left : !ost.pet_dir_left;
        if (coming_here) {
            /* Bobbing fish treat luring the cat across the split gap! */
            static const char *const fish[7] = {
                ".....###...",
                "...######.#",
                ".########.#",
                "##.#######.",
                ".########.#",
                "...######.#",
                ".....###...",
            };
            int fbob = (int)((ost.link_tick / 3U) % 3U) - 1;
            int fx = is_left ? 10 : 11;
            draw_sprite_world(fish, 7, 11, view_x0 + fx, 76 + fbob, !is_left, view_x0);
            fb_text_center(105, "FISH!", 1);
        } else {
            /* Tiny pawprints + direction chevrons pointing toward where the cat went */
            for (int p = 0; p < 3; p++) {
                int pwx = 5 + p * 8;
                fb_rect_fill(pwx, 87, 2, 2, 1);
                fb_px(pwx + 2, 85, 1);
            }
            fb_text_center(70, is_left ? ">>>" : "<<<", 1);
            fb_text_center(105, is_left ? "-> R" : "<- L", 1);
        }
    }
}

/* ============================================================================
 * Global Toast Overlay (pops over any page for 1.4s on encoder/RGB/page/Caps)
 * ============================================================================ */
static void draw_toast_overlay(void) {
    /* Full-width crisp popup box with 1px dark outer margin to avoid visual clash */
    fb_rect_fill(0, 43, 32, 33, 0);
    fb_rect_outline(0, 44, 32, 30, 1);
    fb_rect_fill(1, 45, 30, 11, 1);
    fb_text_center(47, ost.toast_l1, 0);
    fb_text_center(60, ost.toast_l2, 1);
}

/* ============================================================================
 * Flush 32x128 Virtual Framebuffer -> 128x32 Physical LVGL 9 Canvas
 * ============================================================================ */
static void flush_vfb_to_canvas(void) {
    if (!oled_canvas) {
        return;
    }

    lv_draw_buf_t *dbuf = lv_canvas_get_draw_buf(oled_canvas);
    if (!dbuf || !dbuf->data) {
        return;
    }

    const uint32_t stride = dbuf->header.stride;
    uint8_t *dst = dbuf->data;

    for (int vy = 0; vy < VIRT_H; vy++) {
        for (int vx = 0; vx < VIRT_W; vx++) {
            int px, py;
#if IS_ENABLED(CONFIG_SOFLE_OLED_ROTATE_270)
            px = (PHYS_W - 1) - vy;
            py = vx;
#else
            px = vy;
            py = (PHYS_H - 1) - vx;
#endif
            /* Monochrome OLED: 0xFF = white/lit, 0x00 = black/dark */
            dst[py * stride + px] = vfb[vy][vx] ? 0xFF : 0x00;
        }
    }

    lv_obj_invalidate(oled_canvas);
}

static struct k_timer oled_timer;

/* Determine whether OLED needs crisp 8 FPS or can safely downshift to ~1.6 FPS */
static bool oled_needs_fast_fps_locked(int64_t now) {
    /* Active toast popup always renders fast */
    if (now < ost.toast_until_ms && ost.toast_l1[0] != '\0') {
        return true;
    }
    /* Continuous animation pages (Starfield / Matrix Rain / Doppler Radar / Linked Eyes & Walk) */
    if (ost.page == SOFLE_OLED_PAGE_DASH || ost.page == SOFLE_OLED_PAGE_MTRX ||
        ost.page == SOFLE_OLED_PAGE_RADR) {
        return true;
    }
    if (ost.page == SOFLE_OLED_PAGE_EYES && ost.eye_mood != 4) {
        return true;
    }
    if (ost.page == SOFLE_OLED_PAGE_WALK &&
        (ost.last_key_ms == 0 || (now - ost.last_key_ms) <= (SLEEP_PET_IDLE_MS + 4000))) {
        return true;
    }
    /* Recent keypress within 5 seconds */
    if (ost.last_key_ms > 0 && (now - ost.last_key_ms) < OLED_IDLE_SLOWDOWN_MS) {
        return true;
    }
    /* Luna barking on Caps Lock or actively moving */
    if (ost.page == SOFLE_OLED_PAGE_LUNA && (ost.caps_on || ost.wpm_curr > 0)) {
        return true;
    }
    /* Bongo Cat currently mid-tap */
    if (ost.page == SOFLE_OLED_PAGE_PET && now < ost.bongo_tap_until_ms) {
        return true;
    }
    return false;
}

static void oled_apply_adaptive_fps_locked(int64_t now) {
    if (!screen_ready || !ost.awake) {
        return;
    }
    uint32_t target = oled_needs_fast_fps_locked(now) ? OLED_FAST_MS : OLED_SLOW_MS;
    if (target != ost.curr_period_ms) {
        ost.curr_period_ms = target;
        k_timer_start(&oled_timer, K_MSEC(target), K_MSEC(target));
    }
}

/* ============================================================================
 * Periodic UI Render & Real-Time 1-Second WPM Sampling Work
 * ============================================================================ */
static void oled_render_work_fn(struct k_work *work) {
    if (!screen_ready || !oled_canvas) {
        return;
    }

    int64_t now = k_uptime_get();

    k_mutex_lock(&oled_lock, K_FOREVER);

    if (!ost.awake) {
        k_mutex_unlock(&oled_lock);
        return;
    }

    ost.frame++;

    /* Automatic synced carousel across all 8 OLED effects while awake */
    if (ost.last_auto_cycle_ms == 0) {
        ost.last_auto_cycle_ms = now;
    }
    if (ost.last_activity_ms == 0) {
        ost.last_activity_ms = now;
    }
    int64_t cycle_ms = oled_cycle_interval_ms_locked();
    if (ost.auto_cycle && (now - ost.last_auto_cycle_ms) >= cycle_ms) {
#if IS_CENTRAL_HALF
        ost.page = (ost.page + 1) % SOFLE_OLED_PAGE_COUNT;
        ost.last_auto_cycle_ms = now;
        oled_queue_link_sync_locked(now, true);
#else
        if (!ost.split_connected) {
            ost.page = (ost.page + 1) % SOFLE_OLED_PAGE_COUNT;
            ost.last_auto_cycle_ms = now;
        }
#endif
    }

    oled_step_linked_state_locked(now);

    /* Sample WPM every 1000 ms using real uptime (accurate regardless of FPS throttling) */
    if (ost.last_wpm_sample_ms == 0 || (now - ost.last_wpm_sample_ms) >= 1000) {
        ost.last_wpm_sample_ms = now;
#if IS_CENTRAL_HALF
        ost.wpm_curr = zmk_wpm_get_state();
#else
        /* Approximate peripheral hand WPM from taps/sec (5 chars = 1 word -> x12) */
        uint16_t est = ost.keys_this_sec * 12;
        ost.wpm_curr = (uint8_t)MIN(255, est);
        ost.keys_this_sec = 0;
#endif
        if (ost.wpm_curr > ost.wpm_peak) {
            ost.wpm_peak = ost.wpm_curr;
        }
        memmove(&ost.wpm_hist[0], &ost.wpm_hist[1], WPM_HISTORY_LEN - 1);
        ost.wpm_hist[WPM_HISTORY_LEN - 1] = ost.wpm_curr;
    }

    /* Subtle ±1px burn-in pixel shift every 30s */
    int shift_x = ((now / 30000) % 2) ? 1 : 0;

    fb_clear();
    draw_top_bar(shift_x, now);

    switch (ost.page) {
    case SOFLE_OLED_PAGE_PET:
        draw_page_pet(now);
        break;
    case SOFLE_OLED_PAGE_WPM:
        draw_page_wpm();
        break;
    case SOFLE_OLED_PAGE_DASH:
        draw_page_dashboard(now);
        break;
    case SOFLE_OLED_PAGE_LUNA:
        draw_page_luna(now);
        break;
    case SOFLE_OLED_PAGE_MTRX:
        draw_page_matrix(now);
        break;
    case SOFLE_OLED_PAGE_RADR:
        draw_page_radar(now);
        break;
    case SOFLE_OLED_PAGE_EYES:
        draw_page_eyes(now);
        break;
    case SOFLE_OLED_PAGE_WALK:
    default:
        draw_page_walk(now);
        break;
    }

    draw_footer(ost.page, now);

    if (now < ost.toast_until_ms && ost.toast_l1[0] != '\0') {
        draw_toast_overlay();
    }

    flush_vfb_to_canvas();
    oled_apply_adaptive_fps_locked(now);

    k_mutex_unlock(&oled_lock);
}

static K_WORK_DEFINE(oled_render_work, oled_render_work_fn);

static void oled_timer_cb(struct k_timer *timer) {
    k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
}

static K_TIMER_DEFINE(oled_timer, oled_timer_cb, NULL);

/* ============================================================================
 * Public Hooks (called by RGB engine & behavior)
 * ============================================================================ */
void sofle_oled_notify_toast(const char *line1, const char *line2) {
    int64_t now = k_uptime_get();
    k_mutex_lock(&oled_lock, K_FOREVER);
    snprintf(ost.toast_l1, sizeof(ost.toast_l1), "%.5s", line1 ? line1 : "");
    snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%.5s", line2 ? line2 : "");
    ost.toast_until_ms = now + TOAST_DURATION_MS;
    oled_apply_adaptive_fps_locked(now);
    k_mutex_unlock(&oled_lock);

    if (screen_ready) {
        k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
    }
}

uint8_t sofle_oled_get_page(void) {
    uint8_t p;
    k_mutex_lock(&oled_lock, K_FOREVER);
    p = ost.page;
    k_mutex_unlock(&oled_lock);
    return p;
}

void sofle_oled_set_page(uint8_t page) {
    static const char *const page_labels[] = {
        "1 PET", "2 WPM", "3 DSH", "4 LUN", "5 MTX", "6 RDR", "7 EYE", "8 WLK",
    };
    page %= SOFLE_OLED_PAGE_COUNT;
    int64_t now = k_uptime_get();

    k_mutex_lock(&oled_lock, K_FOREVER);
    ost.page = page;
    snprintf(ost.toast_l1, sizeof(ost.toast_l1), "PAGE");
    snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s", page_labels[page]);
    ost.toast_until_ms = now + TOAST_DURATION_MS;
    oled_apply_adaptive_fps_locked(now);
    k_mutex_unlock(&oled_lock);

    if (screen_ready) {
        k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
    }
}

/* ============================================================================
 * ZMK Event Listeners for Real-Time OLED Updates
 * ============================================================================ */
static int oled_event_listener(const zmk_event_t *eh) {
    int64_t now = k_uptime_get();

    k_mutex_lock(&oled_lock, K_FOREVER);

    const struct zmk_activity_state_changed *act = as_zmk_activity_state_changed(eh);
    if (act) {
        ost.awake = (act->state == ZMK_ACTIVITY_ACTIVE);
        if (ost.awake && screen_ready) {
            ost.last_auto_cycle_ms = now;
            ost.last_activity_ms = now;
            ost.curr_period_ms = OLED_FAST_MS;
            k_timer_start(&oled_timer, K_NO_WAIT, K_MSEC(OLED_FAST_MS));
        } else {
            k_timer_stop(&oled_timer);
        }
        k_mutex_unlock(&oled_lock);
        return 0;
    }

    const struct zmk_position_state_changed *pos = as_zmk_position_state_changed(eh);
    if (pos && pos->state) {
        ost.key_count++;
        ost.keys_this_sec++;
        ost.last_key_ms = now;
        ost.last_activity_ms = now;
        ost.bongo_tap_toggle ^= 1;
        ost.bongo_tap_until_ms = now + 220;

#if IS_CENTRAL_HALF
        /* Dual-screen reactive eyes & pet lure: look/run toward the side being typed! */
        bool typed_left = pos_is_left_half(pos->position);
        uint8_t want_gaze = typed_left ? 1 : 2;
        bool gaze_changed = (ost.eye_gaze != want_gaze);
        ost.eye_gaze = want_gaze;
        ost.gaze_lock_until = now + 1800;

        /* Gently lure walking cat toward the active hand if it's on the opposite side */
        if (ost.page == SOFLE_OLED_PAGE_WALK) {
            if (typed_left && ost.pet_world_x > 26) {
                ost.pet_dir_left = true;
            } else if (!typed_left && ost.pet_world_x < 22) {
                ost.pet_dir_left = false;
            }
        }
        if ((ost.page == SOFLE_OLED_PAGE_EYES || ost.page == SOFLE_OLED_PAGE_WALK) &&
            gaze_changed && (now - ost.last_link_sync_ms) >= 350) {
            oled_queue_link_sync_locked(now, false);
        }
#endif

        /* Fun milestone toast every 1000 keypresses */
        if ((ost.key_count % 1000) == 0) {
            snprintf(ost.toast_l1, sizeof(ost.toast_l1), "KEYS");
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%uK!",
                     (unsigned)(ost.key_count / 1000));
            ost.toast_until_ms = now + 1800;
        }
        oled_apply_adaptive_fps_locked(now);
        k_mutex_unlock(&oled_lock);
        if (screen_ready) {
            k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
        }
        return 0;
    }

    const struct zmk_sensor_event *sen = as_zmk_sensor_event(eh);
    if (sen && sen->channel_data_size > 0) {
        int32_t dir = sen->channel_data[0].value.val1;
        bool cw = (dir > 0);
        ost.last_activity_ms = now;
        if (sen->sensor_index == 0) {
            snprintf(ost.toast_l1, sizeof(ost.toast_l1), "VOL");
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s", cw ? "UP +" : "DN -");
        } else {
            snprintf(ost.toast_l1, sizeof(ost.toast_l1), "SCR");
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s", cw ? "UP +" : "DN -");
        }
        ost.toast_until_ms = now + TOAST_DURATION_MS;
        oled_apply_adaptive_fps_locked(now);
        k_mutex_unlock(&oled_lock);
        if (screen_ready) {
            k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
        }
        return 0;
    }

    const struct zmk_hid_indicators_changed *hid = as_zmk_hid_indicators_changed(eh);
    if (hid) {
        bool new_caps = (hid->indicators & HID_INDICATOR_CAPS_LOCK) != 0;
        if (new_caps != ost.caps_on) {
            ost.caps_on = new_caps;
            snprintf(ost.toast_l1, sizeof(ost.toast_l1), "CAPS");
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s", new_caps ? "ON" : "OFF");
            ost.toast_until_ms = now + TOAST_DURATION_MS;
        }
        ost.num_on = (hid->indicators & HID_INDICATOR_NUM_LOCK) != 0;
        k_mutex_unlock(&oled_lock);
        return 0;
    }

    const struct zmk_battery_state_changed *batt = as_zmk_battery_state_changed(eh);
    if (batt) {
        ost.batt_local = batt->state_of_charge;
        k_mutex_unlock(&oled_lock);
        return 0;
    }

#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
    const struct zmk_usb_conn_state_changed *usb = as_zmk_usb_conn_state_changed(eh);
    if (usb) {
        ost.usb_powered = zmk_usb_is_powered();
        k_mutex_unlock(&oled_lock);
        return 0;
    }
#endif

#if IS_CENTRAL_HALF
    const struct zmk_peripheral_battery_state_changed *pbatt =
        as_zmk_peripheral_battery_state_changed(eh);
    if (pbatt) {
        ost.batt_remote = pbatt->state_of_charge;
        ost.batt_remote_valid = true;
        k_mutex_unlock(&oled_lock);
        return 0;
    }

    const struct zmk_layer_state_changed *lyr = as_zmk_layer_state_changed(eh);
    if (lyr) {
        zmk_keymap_layer_index_t idx = zmk_keymap_highest_layer_active();
        zmk_keymap_layer_id_t id = zmk_keymap_layer_index_to_id(idx);
        const char *name = zmk_keymap_layer_name(id);
        ost.layer_idx = idx;
        if (name && name[0] != '\0') {
            snprintf(ost.layer_name, sizeof(ost.layer_name), "%.4s", name);
        } else {
            snprintf(ost.layer_name, sizeof(ost.layer_name), "L%u", idx);
        }
        k_mutex_unlock(&oled_lock);
        return 0;
    }

    const struct zmk_endpoint_changed *ep = as_zmk_endpoint_changed(eh);
    const struct zmk_ble_active_profile_changed *ble = as_zmk_ble_active_profile_changed(eh);
    if (ep || ble) {
        struct zmk_endpoint_instance inst = zmk_endpoint_get_selected();
        ost.transport = inst.transport;
        ost.bt_profile = (uint8_t)zmk_ble_active_profile_index();
        ost.bt_connected = zmk_ble_active_profile_is_connected();
        ost.bt_bonded = !zmk_ble_active_profile_is_open();

        snprintf(ost.toast_l1, sizeof(ost.toast_l1), "OUT");
        if (inst.transport == ZMK_TRANSPORT_USB) {
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "USB");
        } else {
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "BT %u", ost.bt_profile + 1);
        }
        ost.toast_until_ms = now + TOAST_DURATION_MS;
        k_mutex_unlock(&oled_lock);
        return 0;
    }

    const struct zmk_wpm_state_changed *wpm = as_zmk_wpm_state_changed(eh);
    if (wpm) {
        ost.wpm_curr = wpm->state;
        if (ost.wpm_curr > ost.wpm_peak) {
            ost.wpm_peak = ost.wpm_curr;
        }
        k_mutex_unlock(&oled_lock);
        return 0;
    }
#else
    const struct zmk_split_peripheral_status_changed *pstat =
        as_zmk_split_peripheral_status_changed(eh);
    if (pstat) {
        ost.split_connected = pstat->connected;
        k_mutex_unlock(&oled_lock);
        return 0;
    }
#endif

    k_mutex_unlock(&oled_lock);
    return 0;
}

ZMK_LISTENER(sofle_oled_hub, oled_event_listener);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_activity_state_changed);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_position_state_changed);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_sensor_event);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_hid_indicators_changed);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_battery_state_changed);
#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_usb_conn_state_changed);
#endif
#if IS_CENTRAL_HALF
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_peripheral_battery_state_changed);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_layer_state_changed);
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_endpoint_changed);
#if IS_ENABLED(CONFIG_ZMK_BLE)
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_ble_active_profile_changed);
#endif
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_wpm_state_changed);
#else
ZMK_SUBSCRIPTION(sofle_oled_hub, zmk_split_peripheral_status_changed);
#endif

/* ============================================================================
 * Custom ZMK Status Screen Entrypoint (overrides weak zmk_display_status_screen)
 * ============================================================================ */
lv_obj_t *zmk_display_status_screen(void) {
    lv_obj_t *scr = lv_obj_create(NULL);

    oled_canvas = lv_canvas_create(scr);
    lv_canvas_set_buffer(oled_canvas, lv_canvas_buf, PHYS_W, PHYS_H, CANVAS_FMT);
    lv_obj_align(oled_canvas, LV_ALIGN_TOP_LEFT, 0, 0);

    k_mutex_lock(&oled_lock, K_FOREVER);
    ost.last_activity_ms = k_uptime_get();
    ost.last_auto_cycle_ms = ost.last_activity_ms;
    if (ost.cycle_spd_idx >= OLED_CYCLE_SPD_COUNT) {
        ost.cycle_spd_idx = oled_default_cycle_spd_idx();
    }
#if IS_ENABLED(CONFIG_SETTINGS)
    k_work_init_delayable(&oled_save_work, oled_save_work_fn);
#endif
    ost.batt_local = zmk_battery_state_of_charge();
#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
    ost.usb_powered = zmk_usb_is_powered();
#endif
#if IS_CENTRAL_HALF
    ost.transport = zmk_endpoint_get_selected().transport;
    ost.bt_profile = (uint8_t)zmk_ble_active_profile_index();
    ost.bt_connected = zmk_ble_active_profile_is_connected();
    ost.bt_bonded = !zmk_ble_active_profile_is_open();
    ost.caps_on = (zmk_hid_indicators_get_current_profile() & HID_INDICATOR_CAPS_LOCK) != 0;
#else
    ost.split_connected = zmk_split_bt_peripheral_is_connected();
#endif
    screen_ready = true;
    k_mutex_unlock(&oled_lock);

    ost.curr_period_ms = OLED_FAST_MS;
    k_timer_start(&oled_timer, K_NO_WAIT, K_MSEC(OLED_FAST_MS));
    return scr;
}

/* ============================================================================
 * ZMK Behavior Implementation (&sofle_oled <cmd>) with Split Sync + Studio Metadata
 * ============================================================================ */
#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)

#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)
static const struct behavior_parameter_value_metadata soled_param_values[] = {
    {.display_name = "Next OLED Page",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_NEXT},
    {.display_name = "Prev OLED Page",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_PREV},
    {.display_name = "Page 1: Bongo Pet",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_PET},
    {.display_name = "Page 2: WPM Graph",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_WPM},
    {.display_name = "Page 3: Dashboard",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_DASH},
    {.display_name = "Page 4: Luna Dog",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_LUNA},
    {.display_name = "Page 5: Matrix Rain",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_MTRX},
    {.display_name = "Page 6: Weather Radar",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_RADR},
    {.display_name = "Page 7: Linked Cyber Eyes",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_EYES},
    {.display_name = "Page 8: Cross-Screen Pet",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SET_WALK},
    {.display_name = "Left OLED Next Page",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_L_NEXT},
    {.display_name = "Right OLED Next Page",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_R_NEXT},
    {.display_name = "Toggle OLED Auto-Cycle",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_AUTO},
    {.display_name = "OLED Cycle Faster",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SPI},
    {.display_name = "OLED Cycle Slower",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = OLED_SPD},
};

static const struct behavior_parameter_metadata_set soled_meta_sets[] = {
    {
        .param1_values = soled_param_values,
        .param1_values_len = ARRAY_SIZE(soled_param_values),
    },
};

static const struct behavior_parameter_metadata soled_metadata = {
    .sets_len = ARRAY_SIZE(soled_meta_sets),
    .sets = soled_meta_sets,
};
#endif /* CONFIG_ZMK_BEHAVIOR_METADATA */

static int soled_behavior_pressed(struct zmk_behavior_binding *binding,
                                  struct zmk_behavior_binding_event event) {
    uint8_t cur = sofle_oled_get_page();
    int64_t now = k_uptime_get();
    if (binding->param1 != OLED_SYNC_LINK) {
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.last_activity_ms = now;
        k_mutex_unlock(&oled_lock);
    }
    switch (binding->param1) {
    case OLED_NEXT:
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.last_auto_cycle_ms = now;
        k_mutex_unlock(&oled_lock);
        sofle_oled_set_page((cur + 1) % SOFLE_OLED_PAGE_COUNT);
        break;
    case OLED_PREV:
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.last_auto_cycle_ms = now;
        k_mutex_unlock(&oled_lock);
        sofle_oled_set_page((cur + SOFLE_OLED_PAGE_COUNT - 1) % SOFLE_OLED_PAGE_COUNT);
        break;
    case OLED_SET_PET:
    case OLED_SET_WPM:
    case OLED_SET_DASH:
    case OLED_SET_LUNA:
    case OLED_SET_MTRX:
    case OLED_SET_RADR:
    case OLED_SET_EYES:
    case OLED_SET_WALK: {
        uint8_t target = SOFLE_OLED_PAGE_PET;
        if (binding->param1 == OLED_SET_WPM) {
            target = SOFLE_OLED_PAGE_WPM;
        } else if (binding->param1 == OLED_SET_DASH) {
            target = SOFLE_OLED_PAGE_DASH;
        } else if (binding->param1 == OLED_SET_LUNA) {
            target = SOFLE_OLED_PAGE_LUNA;
        } else if (binding->param1 == OLED_SET_MTRX) {
            target = SOFLE_OLED_PAGE_MTRX;
        } else if (binding->param1 == OLED_SET_RADR) {
            target = SOFLE_OLED_PAGE_RADR;
        } else if (binding->param1 == OLED_SET_EYES) {
            target = SOFLE_OLED_PAGE_EYES;
        } else if (binding->param1 == OLED_SET_WALK) {
            target = SOFLE_OLED_PAGE_WALK;
        }
        /* Direct page selection pins the chosen page (pauses auto-cycle) */
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.auto_cycle = false;
        k_mutex_unlock(&oled_lock);
        sofle_oled_set_page(target);
        break;
    }
    case OLED_AUTO: {
        bool enabled;
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.auto_cycle = !ost.auto_cycle;
        ost.last_auto_cycle_ms = now;
        ost.last_activity_ms = now;
        enabled = ost.auto_cycle;
        snprintf(ost.toast_l1, sizeof(ost.toast_l1), "AUTO");
        if (enabled) {
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s",
                     oled_cycle_labels[MIN(ost.cycle_spd_idx,
                                           (uint8_t)(OLED_CYCLE_SPD_COUNT - 1))]);
        } else {
            snprintf(ost.toast_l2, sizeof(ost.toast_l2), "OFF");
        }
        ost.toast_until_ms = now + TOAST_DURATION_MS;
        oled_apply_adaptive_fps_locked(now);
#if IS_CENTRAL_HALF
        oled_queue_link_sync_locked(now, true);
#endif
        k_mutex_unlock(&oled_lock);
        oled_queue_save();
        if (screen_ready) {
            k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
        }
        break;
    }
    case OLED_SPI:
    case OLED_SPD: {
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.auto_cycle = true;
        if (binding->param1 == OLED_SPI) {
            /* Faster = shorter interval */
            if (ost.cycle_spd_idx > 0) {
                ost.cycle_spd_idx--;
            }
        } else {
            /* Slower = longer interval */
            if (ost.cycle_spd_idx + 1 < OLED_CYCLE_SPD_COUNT) {
                ost.cycle_spd_idx++;
            }
        }
        ost.last_auto_cycle_ms = now;
        ost.last_activity_ms = now;
        snprintf(ost.toast_l1, sizeof(ost.toast_l1), "CYCLE");
        snprintf(ost.toast_l2, sizeof(ost.toast_l2), "%s", oled_cycle_labels[ost.cycle_spd_idx]);
        ost.toast_until_ms = now + TOAST_DURATION_MS;
        oled_apply_adaptive_fps_locked(now);
#if IS_CENTRAL_HALF
        oled_queue_link_sync_locked(now, true);
#endif
        k_mutex_unlock(&oled_lock);
        oled_queue_save();
        if (screen_ready) {
            k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
        }
        break;
    }
    case OLED_SYNC_LINK: {
#if !IS_CENTRAL_HALF
        k_mutex_lock(&oled_lock, K_FOREVER);
        oled_unpack_link_state_locked(binding->param2, now);
        oled_apply_adaptive_fps_locked(now);
        k_mutex_unlock(&oled_lock);
        if (screen_ready) {
            k_work_submit_to_queue(zmk_display_work_q(), &oled_render_work);
        }
#endif
        break;
    }
    case OLED_L_NEXT:
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.auto_cycle = false;
        k_mutex_unlock(&oled_lock);
#if IS_CENTRAL_HALF
        sofle_oled_set_page((cur + 1) % SOFLE_OLED_PAGE_COUNT);
#endif
        break;
    case OLED_R_NEXT:
        k_mutex_lock(&oled_lock, K_FOREVER);
        ost.auto_cycle = false;
        k_mutex_unlock(&oled_lock);
#if !IS_CENTRAL_HALF
        sofle_oled_set_page((cur + 1) % SOFLE_OLED_PAGE_COUNT);
#endif
        break;
    default:
        return -ENOTSUP;
    }
#if IS_CENTRAL_HALF
    /* Immediately sync page & auto_cycle state across L+R */
    if (binding->param1 == OLED_NEXT || binding->param1 == OLED_PREV ||
        binding->param1 == OLED_SET_PET || binding->param1 == OLED_SET_WPM ||
        binding->param1 == OLED_SET_DASH || binding->param1 == OLED_SET_LUNA ||
        binding->param1 == OLED_SET_MTRX || binding->param1 == OLED_SET_RADR ||
        binding->param1 == OLED_SET_EYES || binding->param1 == OLED_SET_WALK) {
        k_mutex_lock(&oled_lock, K_FOREVER);
        oled_queue_link_sync_locked(now, true);
        k_mutex_unlock(&oled_lock);
    }
#endif
    return ZMK_BEHAVIOR_OPAQUE;
}

static int soled_behavior_released(struct zmk_behavior_binding *binding,
                                   struct zmk_behavior_binding_event event) {
    return ZMK_BEHAVIOR_OPAQUE;
}

static const struct behavior_driver_api soled_behavior_api = {
    .binding_pressed = soled_behavior_pressed,
    .binding_released = soled_behavior_released,
    .locality = BEHAVIOR_LOCALITY_GLOBAL,
#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)
    .parameter_metadata = &soled_metadata,
#endif
};

BEHAVIOR_DT_INST_DEFINE(0, NULL, NULL, NULL, NULL, POST_KERNEL, CONFIG_KERNEL_INIT_PRIORITY_DEFAULT,
                        &soled_behavior_api);

#endif /* DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT) */
