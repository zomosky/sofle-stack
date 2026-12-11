/*
 * Copyright (c) 2026 Sofle RGB v2.1 Improved
 * SPDX-License-Identifier: MIT
 *
 * Full-Featured Power-Safe RGB Engine:
 *   - 13 Effects (QMK-class Multisplash, Rainbow Wave, Pinwheel, Concentric Beacon,
 *     Digital Rain, Aurora, Swirl, Starlight, Reactive Ripple, Crosshair, Breathe,
 *     Solid, Underglow)
 *   - Fine HSB Color Controls: Hue (10 deg), Saturation (10%, 0%=pure white),
 *     Brightness (5% steps), Speed (1..5), Afterglow Decay (SHRT/MID/LONG)
 *   - Battery Eco Limiter (20mA / 55% cap / low-density) + On-Demand Full-Power
 *     Unlock Toggle (SRGB_BOOST)
 *   - Independent Caps Lock / Layer / BLE / Low-Battery + 6-LED Battery Gauge Bar
 */

#define DT_DRV_COMPAT zmk_behavior_sofle_rgb

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/drivers/led_strip.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>

#include <drivers/behavior.h>
#include <dt-bindings/zmk/hid_indicators.h>
#include <dt-bindings/zmk/sofle_custom.h>

#include <zmk/activity.h>
#include <zmk/battery.h>
#include <zmk/event_manager.h>
#include <zmk/events/activity_state_changed.h>
#include <zmk/events/battery_state_changed.h>
#include <zmk/events/hid_indicators_changed.h>
#include <zmk/events/position_state_changed.h>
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
#include <zmk/hid_indicators.h>
#include <zmk/keymap.h>
#else
#define IS_CENTRAL_HALF 0
#endif
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#if IS_CENTRAL_HALF
#include <zmk/split/central.h>
#else
#include <zmk/events/split_peripheral_status_changed.h>
#endif
#endif
#include <zmk/workqueue.h>

#include <sofle_features.h>

LOG_MODULE_DECLARE(zmk, CONFIG_ZMK_LOG_LEVEL);

#if !DT_HAS_CHOSEN(zmk_underglow)
#error "A zmk,underglow chosen node must be declared for SOFLE_POWER_SAFE_RGB"
#endif

#define STRIP_CHOSEN DT_CHOSEN(zmk_underglow)
#define STRIP_NUM_PIXELS DT_PROP(STRIP_CHOSEN, chain_length)

/* Under-PCB LED layout on Sofle RGB v2.1 Improved:
 *   [0]     D37 (inner status/underglow)
 *   [1..6]  D33..D36 (6 bottom underglow LEDs -> also 6-step battery bar)
 *   [7..35] 29 per-key LEDs (serpentine column order; SW18 outer pinky row 2 = index 9)
 */
#define UNDERGLOW_LED_COUNT  7
#define CAPS_LED_IDX         CONFIG_SOFLE_RGB_CAPS_LED_INDEX
#define STATUS_LED_IDX       CONFIG_SOFLE_RGB_STATUS_LED_INDEX
#define LAYER_FALLBACK_IDX   1

#define TICK_PERIOD_MS       50 /* 20 FPS when active; stopped when static/idle */
#define FLASH_DURATION_MS    1200
#define BATT_BAR_DURATION_MS 2200

#define MAX_RIPPLE_WAVES     6
#define MAX_STAR_SLOTS       8
#define SPEED_MIN            1
#define SPEED_MAX            5
#define DECAY_SHORT          0
#define DECAY_MID            1
#define DECAY_LONG           2
#define DECAY_COUNT          3

#define HUE_STEP             10
#define SAT_STEP             10
#define BRT_STEP             5
#define BRT_MIN              5

/* Exact 5x6 physical grid (r=0..4 top->bottom, c=0..5 pinky->inner) -> LED index */
static const int8_t key_rc_to_led[5][6] = {
    {11, 12, 21, 22, 31, 32}, /* row 0: SW6..SW1 */
    {10, 13, 20, 23, 30, 33}, /* row 1: SW12..SW7 */
    { 9, 14, 19, 24, 29, 34}, /* row 2: SW18..SW13 */
    { 8, 15, 18, 25, 28, 35}, /* row 3: SW24..SW19 */
    { 7, 16, 17, 26, 27, -1}, /* row 4: SW30..SW26, SW25(EC11) */
};

/* Precomputed polar angle (0..359 deg) around grid center (2.0, 2.5) for QMK Pinwheel */
static const uint16_t pinwheel_deg[5][6] = {
    {219, 233, 256, 284, 307, 321},
    {202, 214, 243, 297, 326, 338},
    {180, 180, 180,   0,   0,   0},
    {158, 146, 117,  63,  34,  22},
    {141, 127, 104,  76,  53,  39},
};

/* Precomputed radial distance (x10) from grid center (2.0, 2.5) for QMK Concentric Beacon */
static const uint8_t center_dist10[5][6] = {
    {32, 25, 21, 21, 25, 32},
    {27, 18, 11, 11, 18, 27},
    {25, 15,  5,  5, 15, 25},
    {27, 18, 11, 11, 18, 27},
    {32, 25, 21, 21, 25, 32},
};

struct ripple_wave {
    bool active;
    int8_t r;
    int8_t c;
    int64_t start_ms;
};

struct star_slot {
    bool active;
    uint8_t led_idx;
    int8_t hue_delta;
    int64_t start_ms;
    uint16_t life_ms;
};

/* Persisted user RGB preferences (ambient_on & battery_boost always reset false on cold boot) */
struct srgb_saved_prefs {
    uint16_t hue;
    uint8_t saturation;
    uint8_t brightness;
    uint8_t effect;
    uint8_t speed;
    uint8_t decay;
    bool indicators_on;
};

struct srgb_runtime {
    bool ambient_on;
    bool indicators_on;
    bool battery_boost; /* User override: bypass 20mA/density/55% cap on battery */
    uint8_t effect;
    uint8_t brightness; /* 5..100 (step 5) */
    uint8_t saturation; /* 0..100 (step 10) */
    uint16_t hue;       /* 0..350 (step 10) */
    uint8_t speed;      /* 1..5 */
    uint8_t decay;      /* 0..2 */
    uint16_t anim_step;

    bool awake;
    bool usb_powered;      /* Local half has 5V VBUS */
    bool peer_usb_powered; /* Central only: Right half has 5V VBUS */
    bool unified_usb_ok;   /* True ONLY when BOTH halves have 5V VBUS */
    uint8_t battery_pct;
    uint8_t hid_indicators;
    uint8_t active_layer;

    struct ripple_wave waves[MAX_RIPPLE_WAVES];
    uint8_t wave_cursor;
    struct star_slot stars[MAX_STAR_SLOTS];
    uint32_t rng_state;

    int64_t flash_until_ms;
    struct led_rgb flash_color;
    int64_t batt_bar_until_ms;

    uint16_t last_est_ma;
};

static const struct device *led_strip;
static struct led_rgb pixels[STRIP_NUM_PIXELS];

static struct srgb_runtime rt = {
    .ambient_on = false,    /* Safe default: OFF at boot, manually toggled ON */
    .indicators_on = true,
    .battery_boost = false, /* Safe default: ECO cap active on battery until unlocked */
    .effect = SOFLE_RGB_EFF_RIPPLE,
    .brightness = 55,
    .saturation = 90,
    .hue = 190, /* Ice cyan */
    .speed = 3,
    .decay = DECAY_MID,
    .anim_step = 0,
    .awake = true,
    .usb_powered = false,
    .peer_usb_powered = false,
    .unified_usb_ok = false,
    .battery_pct = 100,
    .hid_indicators = 0,
    .active_layer = 0,
    .wave_cursor = 0,
    .rng_state = 0x5A17C391U,
    .flash_until_ms = 0,
    .flash_color = {0, 0, 0},
    .batt_bar_until_ms = 0,
    .last_est_ma = 0,
};

static K_MUTEX_DEFINE(srgb_lock);

static inline bool is_unified_usb_locked(void) {
#if IS_CENTRAL_HALF
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
    return rt.usb_powered && rt.peer_usb_powered;
#else
    return rt.usb_powered;
#endif
#else
    /* Hardware fail-safe: Peripheral never enters USB full power if local VBUS is absent */
    return rt.usb_powered && rt.unified_usb_ok;
#endif
}

static inline bool is_full_density_locked(void) {
    return is_unified_usb_locked() || rt.battery_boost;
}

static inline uint8_t current_brt_cap_locked(void) {
    if (is_unified_usb_locked()) {
        return 100;
    }
    return rt.battery_boost ? CONFIG_SOFLE_RGB_BATTERY_BOOST_BRT_CAP
                            : CONFIG_SOFLE_RGB_BATTERY_BRT_CAP;
}

static inline uint32_t current_max_ma_locked(void) {
    if (is_unified_usb_locked()) {
        return CONFIG_SOFLE_RGB_USB_MAX_MA;
    }
    return rt.battery_boost ? CONFIG_SOFLE_RGB_BATTERY_BOOST_MAX_MA
                            : CONFIG_SOFLE_RGB_BATTERY_MAX_MA;
}

static const char *effect_short_name(uint8_t eff) {
    switch (eff) {
    case SOFLE_RGB_EFF_RIPPLE:
        return "RIP";
    case SOFLE_RGB_EFF_CROSS:
        return "CRS";
    case SOFLE_RGB_EFF_SPLASH:
        return "SPL";
    case SOFLE_RGB_EFF_RAINBOW:
        return "RBM";
    case SOFLE_RGB_EFF_PINWHEEL:
        return "PIN";
    case SOFLE_RGB_EFF_BEACON:
        return "BCN";
    case SOFLE_RGB_EFF_AURORA:
        return "AUR";
    case SOFLE_RGB_EFF_SWIRL:
        return "SWL";
    case SOFLE_RGB_EFF_RAIN:
        return "RDR";
    case SOFLE_RGB_EFF_STAR:
        return "STR";
    case SOFLE_RGB_EFF_BREATHE:
        return "BRH";
    case SOFLE_RGB_EFF_SOLID:
        return "SLD";
    case SOFLE_RGB_EFF_UNDERGLOW:
        return "UDG";
    default:
        return "RGB";
    }
}

static const char *decay_short_name(uint8_t dec) {
    switch (dec) {
    case DECAY_SHORT:
        return "SHRT";
    case DECAY_LONG:
        return "LONG";
    default:
        return "MID";
    }
}

static uint32_t srgb_rand_next(void) {
    uint32_t x = rt.rng_state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    rt.rng_state = x ? x : 0xA341316CU;
    return rt.rng_state;
}

/* Map ZMK 60-key Sofle position (0..59) to local half (r=0..4, c=0..5 pinky->inner) */
static bool pos_to_local_rc(uint32_t pos, int8_t *out_r, int8_t *out_c) {
#if IS_CENTRAL_HALF
    if (pos <= 5) {
        *out_r = 0;
        *out_c = (int8_t)pos;
        return true;
    }
    if (pos >= 12 && pos <= 17) {
        *out_r = 1;
        *out_c = (int8_t)(pos - 12);
        return true;
    }
    if (pos >= 24 && pos <= 29) {
        *out_r = 2;
        *out_c = (int8_t)(pos - 24);
        return true;
    }
    if (pos >= 36 && pos <= 41) {
        *out_r = 3;
        *out_c = (int8_t)(pos - 36);
        return true;
    }
    if (pos == 42) {
        *out_r = 4;
        *out_c = 5;
        return true;
    }
    if (pos >= 50 && pos <= 54) {
        *out_r = 4;
        *out_c = (int8_t)(pos - 50);
        return true;
    }
    return false;
#else
    if (pos >= 6 && pos <= 11) {
        *out_r = 0;
        *out_c = (int8_t)(11 - pos);
        return true;
    }
    if (pos >= 18 && pos <= 23) {
        *out_r = 1;
        *out_c = (int8_t)(23 - pos);
        return true;
    }
    if (pos >= 30 && pos <= 35) {
        *out_r = 2;
        *out_c = (int8_t)(35 - pos);
        return true;
    }
    if (pos == 43) {
        *out_r = 4;
        *out_c = 5;
        return true;
    }
    if (pos >= 44 && pos <= 49) {
        *out_r = 3;
        *out_c = (int8_t)(49 - pos);
        return true;
    }
    if (pos >= 55 && pos <= 59) {
        *out_r = 4;
        *out_c = (int8_t)(59 - pos);
        return true;
    }
    return false;
#endif
}

/* Pack all 10 dimensions cleanly into 28 bits for atomic split sync */
static uint32_t srgb_pack_state(void) {
    uint32_t brt_step = CLAMP(rt.brightness / BRT_STEP, 1U, 20U);
    uint32_t sat_step = MIN(rt.saturation / SAT_STEP, 10U);
    uint32_t hue_step = (rt.hue / HUE_STEP) % 36U;

    uint32_t v = 0;
    v |= (rt.ambient_on ? 1U : 0U) << 0;
    v |= (rt.indicators_on ? 1U : 0U) << 1;
    v |= (rt.battery_boost ? 1U : 0U) << 2;
    v |= ((uint32_t)(rt.effect & 0xFU)) << 3;
    v |= (brt_step & 0x1FU) << 7;
    v |= (sat_step & 0xFU) << 12;
    v |= (hue_step & 0x3FU) << 16;
    v |= ((uint32_t)(rt.speed & 0x7U)) << 22;
    v |= ((uint32_t)(rt.decay & 0x3U)) << 25;
    v |= (is_unified_usb_locked() ? 1U : 0U) << 27;
    return v;
}

static void srgb_unpack_state(uint32_t v) {
    rt.ambient_on = (v & 0x1U) != 0;
    rt.indicators_on = ((v >> 1) & 0x1U) != 0;
    rt.battery_boost = ((v >> 2) & 0x1U) != 0;
    rt.effect = (uint8_t)((v >> 3) & 0xFU) % SOFLE_RGB_EFF_COUNT;
    uint8_t brt_step = CLAMP((uint8_t)((v >> 7) & 0x1FU), 1, 20);
    rt.brightness = brt_step * BRT_STEP;
    uint8_t sat_step = MIN((uint8_t)((v >> 12) & 0xFU), 10);
    rt.saturation = sat_step * SAT_STEP;
    uint8_t hue_step = (uint8_t)((v >> 16) & 0x3FU) % 36;
    rt.hue = (uint16_t)hue_step * HUE_STEP;
    rt.speed = CLAMP((uint8_t)((v >> 22) & 0x7U), SPEED_MIN, SPEED_MAX);
    rt.decay = (uint8_t)((v >> 25) & 0x3U) % DECAY_COUNT;
    rt.unified_usb_ok = ((v >> 27) & 0x1U) != 0;
}

/* Fast integer HSV -> RGB (h: 0..359, s: 0..100, v: 0..100) */
static struct led_rgb hsv_to_rgb(uint16_t h, uint8_t s, uint8_t v) {
    h %= 360;
    uint32_t region = h / 60;
    uint32_t rem = (h % 60) * 255 / 60;

    uint32_t val = (uint32_t)v * 255 / 100;
    uint32_t sat = (uint32_t)s * 255 / 100;

    uint32_t p = (val * (255 - sat)) / 255;
    uint32_t q = (val * (255 - (sat * rem) / 255)) / 255;
    uint32_t t = (val * (255 - (sat * (255 - rem)) / 255)) / 255;

    struct led_rgb out = {0, 0, 0};
    switch (region) {
    case 0:
        out.r = val;
        out.g = t;
        out.b = p;
        break;
    case 1:
        out.r = q;
        out.g = val;
        out.b = p;
        break;
    case 2:
        out.r = p;
        out.g = val;
        out.b = t;
        break;
    case 3:
        out.r = p;
        out.g = q;
        out.b = val;
        break;
    case 4:
        out.r = t;
        out.g = p;
        out.b = val;
        break;
    default:
        out.r = val;
        out.g = p;
        out.b = q;
        break;
    }
    return out;
}

/* Low-density mask when on battery ECO mode (~39% lit -> brighter per LED within 20 mA) */
static bool led_allowed_in_eco(int idx) {
    if (idx < UNDERGLOW_LED_COUNT) {
        return (idx % 2) == 0; /* 4 of 7 underglow LEDs */
    }
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            if (key_rc_to_led[r][c] == idx) {
                return ((r + c) % 3) == 0; /* 10 evenly spaced key LEDs */
            }
        }
    }
    return false;
}

static int64_t ripple_onset_per_d10_ms(uint8_t speed) {
    static const int8_t ms_per_cell[5] = {95, 75, 58, 40, 24};
    uint8_t idx = CLAMP(speed, SPEED_MIN, SPEED_MAX) - 1;
    return ms_per_cell[idx];
}

static int64_t ripple_decay_scale_pct(uint8_t decay) {
    static const uint16_t pct[3] = {60, 100, 155};
    return pct[decay % DECAY_COUNT];
}

static int64_t reactive_max_age_locked(void) {
    int64_t cell = ripple_onset_per_d10_ms(rt.speed);
    int64_t dec = ripple_decay_scale_pct(rt.decay);
    if (rt.effect == SOFLE_RGB_EFF_SPLASH) {
        return (cell * 72) / 10 + (520 * dec) / 100 + 100;
    }
    return (cell * 24) / 10 + (720 * dec) / 100 + 80;
}

static bool has_active_waves_locked(int64_t now) {
    int64_t max_age = reactive_max_age_locked();
    for (int i = 0; i < MAX_RIPPLE_WAVES; i++) {
        if (rt.waves[i].active) {
            if ((now - rt.waves[i].start_ms) < max_age) {
                return true;
            }
            rt.waves[i].active = false;
        }
    }
    return false;
}

static bool is_reactive_effect(uint8_t eff) {
    return (eff == SOFLE_RGB_EFF_RIPPLE || eff == SOFLE_RGB_EFF_CROSS ||
            eff == SOFLE_RGB_EFF_SPLASH);
}

static bool is_continuous_effect(uint8_t eff) {
    return (eff == SOFLE_RGB_EFF_RAINBOW || eff == SOFLE_RGB_EFF_PINWHEEL ||
            eff == SOFLE_RGB_EFF_BEACON || eff == SOFLE_RGB_EFF_AURORA ||
            eff == SOFLE_RGB_EFF_SWIRL || eff == SOFLE_RGB_EFF_RAIN ||
            eff == SOFLE_RGB_EFF_STAR || eff == SOFLE_RGB_EFF_BREATHE);
}

static bool srgb_needs_animation_locked(void) {
    if (!rt.awake) {
        return false;
    }
    int64_t now = k_uptime_get();

    if (now < rt.batt_bar_until_ms) {
        return true;
    }
    if (rt.ambient_on) {
        if (is_continuous_effect(rt.effect)) {
            return true;
        }
        if (is_reactive_effect(rt.effect) && has_active_waves_locked(now)) {
            return true;
        }
    }
    if (rt.indicators_on) {
        if (now < rt.flash_until_ms) {
            return true;
        }
        if (!rt.usb_powered && rt.battery_pct <= 15) {
            return true;
        }
    }
    return false;
}

static void srgb_render_work_fn(struct k_work *work);
static K_WORK_DEFINE(srgb_render_work, srgb_render_work_fn);

static void srgb_timer_cb(struct k_timer *timer) {
    k_work_submit_to_queue(zmk_workqueue_lowprio_work_q(), &srgb_render_work);
}

static K_TIMER_DEFINE(srgb_timer, srgb_timer_cb, NULL);

static void srgb_schedule_locked(void) {
    if (srgb_needs_animation_locked()) {
        if (k_timer_remaining_get(&srgb_timer) == 0) {
            k_timer_start(&srgb_timer, K_NO_WAIT, K_MSEC(TICK_PERIOD_MS));
        }
    } else {
        k_timer_stop(&srgb_timer);
    }
    k_work_submit_to_queue(zmk_workqueue_lowprio_work_q(), &srgb_render_work);
}

#if IS_ENABLED(CONFIG_SETTINGS)
static struct k_work_delayable srgb_save_work;

static void srgb_save_work_fn(struct k_work *work) {
    struct srgb_saved_prefs prefs;
    k_mutex_lock(&srgb_lock, K_FOREVER);
    prefs.hue = rt.hue;
    prefs.saturation = rt.saturation;
    prefs.brightness = rt.brightness;
    prefs.effect = rt.effect;
    prefs.speed = rt.speed;
    prefs.decay = rt.decay;
    prefs.indicators_on = rt.indicators_on;
    k_mutex_unlock(&srgb_lock);

    settings_save_one("sofle_rgb/prefs", &prefs, sizeof(prefs));
}

static int srgb_settings_set(const char *name, size_t len, settings_read_cb read_cb, void *cb_arg) {
    const char *next;
    if (settings_name_steq(name, "prefs", &next) && !next) {
        if (len != sizeof(struct srgb_saved_prefs)) {
            return -EINVAL;
        }
        struct srgb_saved_prefs prefs;
        int rc = read_cb(cb_arg, &prefs, sizeof(prefs));
        if (rc >= 0) {
            k_mutex_lock(&srgb_lock, K_FOREVER);
            rt.hue = (prefs.hue / HUE_STEP) * HUE_STEP % 360;
            rt.saturation = MIN((prefs.saturation / SAT_STEP) * SAT_STEP, 100);
            rt.brightness = CLAMP((prefs.brightness / BRT_STEP) * BRT_STEP, BRT_MIN, 100);
            rt.effect = prefs.effect % SOFLE_RGB_EFF_COUNT;
            rt.speed = CLAMP(prefs.speed, SPEED_MIN, SPEED_MAX);
            rt.decay = prefs.decay % DECAY_COUNT;
            rt.indicators_on = prefs.indicators_on;
            /* Always boot safe: ambient_on = false, battery_boost = false */
            srgb_schedule_locked();
            k_mutex_unlock(&srgb_lock);
            return 0;
        }
        return rc;
    }
    return -ENOENT;
}

SETTINGS_STATIC_HANDLER_DEFINE(sofle_rgb, "sofle_rgb", NULL, srgb_settings_set, NULL, NULL);

static void srgb_queue_save(void) {
    k_work_reschedule(&srgb_save_work, K_MSEC(CONFIG_ZMK_SETTINGS_SAVE_DEBOUNCE));
}
#else
static void srgb_queue_save(void) {}
#endif

/* ============================================================================
 * Effect Renderers (All Respect Fine H/S/B, Speed 1..5, and Full-Power vs Eco)
 * ============================================================================ */

static void render_ripple_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    uint32_t max_energy = 0;
    int64_t cell_ms = ripple_onset_per_d10_ms(rt.speed);
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    int64_t max_age = reactive_max_age_locked();
    int max_d10 = (rt.decay == DECAY_LONG) ? 24 : 22;

    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            uint32_t best_val = 0;
            uint16_t best_hue = rt.hue;

            for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
                if (!rt.waves[w].active) {
                    continue;
                }
                int64_t age = now - rt.waves[w].start_ms;
                if (age < 0 || age >= max_age) {
                    rt.waves[w].active = false;
                    continue;
                }
                int dr = abs(r - rt.waves[w].r);
                int dc = abs(c - rt.waves[w].c);
                int mx = (dr > dc) ? dr : dc;
                int mn = (dr < dc) ? dr : dc;
                int d10 = mx * 10 + mn * 4;
                if (d10 > max_d10) {
                    continue;
                }

                int64_t onset = ((int64_t)d10 * cell_ms) / 10;
                int64_t base_decay = (d10 == 0) ? 700 : ((d10 <= 14) ? 540 : 380);
                int64_t decay = (base_decay * dec_pct) / 100;
                uint32_t peak = (d10 == 0) ? 100 : ((d10 == 10) ? 46 : ((d10 <= 14) ? 32 : 16));

                if (age < onset || age >= onset + decay) {
                    continue;
                }
                uint32_t rem = (uint32_t)((onset + decay - age) * 100 / decay);
                uint32_t val = (peak * rem * rem) / 10000U;
                if (val > best_val) {
                    best_val = val;
                    best_hue = (uint16_t)((rt.hue + d10 * 2) % 360);
                }
            }

            if (best_val > 0) {
                uint8_t v = (uint8_t)((best_val * eff_brt) / 100U);
                if (v > 0) {
                    pixels[idx] = hsv_to_rgb(best_hue, rt.saturation, v);
                }
                if (best_val > max_energy) {
                    max_energy = best_val;
                }
            }
        }
    }

    if (max_energy > 10) {
        uint8_t ug_scale = full_pwr ? 28 : 12;
        uint8_t ug_v = (uint8_t)((max_energy * eff_brt * ug_scale) / 10000U);
        if (ug_v > 0) {
            struct led_rgb ug = hsv_to_rgb((rt.hue + 20) % 360, rt.saturation, ug_v);
            int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
            for (int i = 1; i < limit; i++) {
                if (full_pwr || (i % 2) == 0) {
                    pixels[i] = ug;
                }
            }
        }
    }
}

static void render_cross_locked(int64_t now, uint8_t eff_brt) {
    int64_t cell_ms = (ripple_onset_per_d10_ms(rt.speed) * 7) / 10;
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    int64_t max_age = reactive_max_age_locked();

    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            uint32_t best_val = 0;
            uint16_t best_hue = rt.hue;

            for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
                if (!rt.waves[w].active) {
                    continue;
                }
                int64_t age = now - rt.waves[w].start_ms;
                if (age < 0 || age >= max_age) {
                    rt.waves[w].active = false;
                    continue;
                }
                if (r != rt.waves[w].r && c != rt.waves[w].c) {
                    continue;
                }

                int dist = abs(r - rt.waves[w].r) + abs(c - rt.waves[w].c);
                int64_t onset = (int64_t)dist * cell_ms;
                int64_t base_decay = (dist == 0) ? 680 : 440;
                int64_t decay = (base_decay * dec_pct) / 100;
                uint32_t peak = (dist == 0) ? 100 : (uint32_t)MAX(18, 60 - dist * 9);

                if (age < onset || age >= onset + decay) {
                    continue;
                }
                uint32_t rem = (uint32_t)((onset + decay - age) * 100 / decay);
                uint32_t val = (peak * rem * rem) / 10000U;
                if (val > best_val) {
                    best_val = val;
                    best_hue = (uint16_t)((rt.hue + dist * 16) % 360);
                }
            }

            if (best_val > 0) {
                uint8_t v = (uint8_t)((best_val * eff_brt) / 100U);
                if (v > 0) {
                    pixels[idx] = hsv_to_rgb(best_hue, rt.saturation, v);
                }
            }
        }
    }
}

/* QMK Multisplash: full-board expanding rainbow shockwave from every keypress */
static void render_splash_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    int64_t cell_ms = ripple_onset_per_d10_ms(rt.speed);
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    int64_t max_age = reactive_max_age_locked();
    int64_t ring_dur = (420 * dec_pct) / 100;
    uint32_t max_energy = 0;
    uint16_t ug_hue = rt.hue;

    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            if (!full_pwr && !led_allowed_in_eco(idx)) {
                /* Always allow immediate pressed key & 1-cell ring even in ECO */
                bool near_wave = false;
                for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
                    if (rt.waves[w].active && abs(r - rt.waves[w].r) <= 1 &&
                        abs(c - rt.waves[w].c) <= 1) {
                        near_wave = true;
                        break;
                    }
                }
                if (!near_wave) {
                    continue;
                }
            }

            uint32_t best_val = 0;
            uint16_t best_hue = rt.hue;

            for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
                if (!rt.waves[w].active) {
                    continue;
                }
                int64_t age = now - rt.waves[w].start_ms;
                if (age < 0 || age >= max_age) {
                    rt.waves[w].active = false;
                    continue;
                }

                int dr = abs(r - rt.waves[w].r);
                int dc = abs(c - rt.waves[w].c);
                int mx = (dr > dc) ? dr : dc;
                int mn = (dr < dc) ? dr : dc;
                int d10 = mx * 10 + mn * 4; /* 0..66 across entire half */

                int64_t onset = ((int64_t)d10 * cell_ms) / 10;
                if (age < onset || age >= onset + ring_dur) {
                    continue;
                }

                uint32_t rem = (uint32_t)((onset + ring_dur - age) * 100 / ring_dur);
                uint32_t val = (rem * rem) / 100U;
                if (val > best_val) {
                    best_val = val;
                    best_hue = (uint16_t)((rt.hue + d10 * 5 + (age / 4)) % 360);
                }
            }

            if (best_val > 0) {
                uint8_t v = (uint8_t)((best_val * eff_brt) / 100U);
                if (v > 0) {
                    pixels[idx] = hsv_to_rgb(best_hue, rt.saturation, v);
                }
                if (best_val > max_energy) {
                    max_energy = best_val;
                    ug_hue = best_hue;
                }
            }
        }
    }

    if (max_energy > 8) {
        uint8_t ug_v = (uint8_t)((max_energy * eff_brt * (full_pwr ? 60 : 25)) / 10000U);
        int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
        for (int i = 1; i < limit; i++) {
            if (full_pwr || (i % 2) == 0) {
                pixels[i] = hsv_to_rgb((ug_hue + i * 35) % 360, rt.saturation, ug_v);
            }
        }
    }
}

/* QMK Cycle Left-Right: smooth horizontal rainbow wave across physical columns */
static void render_rainbow_wave_locked(uint8_t eff_brt, bool full_pwr) {
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            if (!full_pwr && !led_allowed_in_eco(idx)) {
                continue;
            }
            uint16_t h = (rt.hue + rt.anim_step + c * 52 + r * 8) % 360;
            pixels[idx] = hsv_to_rgb(h, rt.saturation, eff_brt);
        }
    }
    int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
    for (int i = 0; i < limit; i++) {
        if (!full_pwr && (i % 2) != 0) {
            continue;
        }
        pixels[i] = hsv_to_rgb((rt.hue + rt.anim_step + i * 50) % 360, rt.saturation, eff_brt);
    }
    rt.anim_step = (rt.anim_step + rt.speed * 3) % 360;
}

/* QMK Cycle Pinwheel: 360-degree rotating rainbow vortex */
static void render_pinwheel_locked(uint8_t eff_brt, bool full_pwr) {
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            if (!full_pwr && !led_allowed_in_eco(idx)) {
                continue;
            }
            uint16_t h = (pinwheel_deg[r][c] + rt.hue + rt.anim_step) % 360;
            pixels[idx] = hsv_to_rgb(h, rt.saturation, eff_brt);
        }
    }
    int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
    for (int i = 0; i < limit; i++) {
        if (!full_pwr && (i % 2) != 0) {
            continue;
        }
        pixels[i] = hsv_to_rgb((rt.hue + rt.anim_step + i * 51) % 360, rt.saturation, eff_brt);
    }
    rt.anim_step = (rt.anim_step + rt.speed * 4) % 360;
}

/* QMK Cycle Out-In: expanding concentric rainbow beacon rings from center */
static void render_beacon_locked(uint8_t eff_brt, bool full_pwr) {
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            if (!full_pwr && !led_allowed_in_eco(idx)) {
                continue;
            }
            uint16_t h = (360 + rt.hue + center_dist10[r][c] * 7 - rt.anim_step) % 360;
            pixels[idx] = hsv_to_rgb(h, rt.saturation, eff_brt);
        }
    }
    int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
    for (int i = 0; i < limit; i++) {
        if (!full_pwr && (i % 2) != 0) {
            continue;
        }
        pixels[i] = hsv_to_rgb((360 + rt.hue + 200 - rt.anim_step) % 360, rt.saturation, eff_brt);
    }
    rt.anim_step = (rt.anim_step + rt.speed * 4) % 360;
}

/* Dual-Tone Aurora Wave: harmonic flow between hue and hue + 75 deg */
static void render_aurora_locked(uint8_t eff_brt, bool full_pwr) {
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            if (!full_pwr && !led_allowed_in_eco(idx)) {
                continue;
            }
            uint16_t phase = (rt.anim_step + c * 32 + r * 14) % 240;
            uint32_t tri = (phase < 120) ? phase : (240 - phase);
            uint16_t h = (rt.hue + (tri * 75) / 120) % 360;
            uint8_t b = (uint8_t)(eff_brt * (35 + (tri * 65) / 120) / 100);
            pixels[idx] = hsv_to_rgb(h, rt.saturation, b);
        }
    }
    int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
    for (int i = 0; i < limit; i++) {
        if (!full_pwr && (i % 2) != 0) {
            continue;
        }
        uint16_t phase = (rt.anim_step + i * 34) % 240;
        uint32_t tri = (phase < 120) ? phase : (240 - phase);
        uint16_t h = (rt.hue + (tri * 75) / 120) % 360;
        pixels[i] = hsv_to_rgb(h, rt.saturation, eff_brt);
    }
    rt.anim_step = (rt.anim_step + rt.speed * 2) % 240;
}

/* QMK Digital Rain: independent falling glowing drops across 6 columns */
static void render_digital_rain_locked(uint8_t eff_brt, bool full_pwr) {
    static const uint8_t col_off[6] = {0, 17, 35, 9, 26, 44};
    static const uint8_t col_mul[6] = {2, 3, 2, 3, 2, 3};

    for (int c = 0; c < 6; c++) {
        if (!full_pwr && (c % 2) != 0) {
            continue; /* 3 columns active in ECO, all 6 columns in full power */
        }
        /* Position in 0..79 mapped to row 0..7.9 (allows clean off-bottom gap) */
        int pos10 = (int)((rt.anim_step * col_mul[c] + col_off[c] * 2) % 80);

        for (int r = 0; r < 5; r++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            int d = pos10 - r * 10;
            if (d >= 0 && d < 32) {
                if (d < 8) {
                    /* Bright white-tinted raindrop head */
                    uint8_t head_sat = (rt.saturation > 45) ? (rt.saturation - 45) : 0;
                    pixels[idx] = hsv_to_rgb(rt.hue, head_sat, eff_brt);
                } else {
                    uint8_t fade = (uint8_t)(((32 - d) * eff_brt) / 28);
                    pixels[idx] = hsv_to_rgb(rt.hue, rt.saturation, fade);
                }
            }
        }
    }
    rt.anim_step = (rt.anim_step + rt.speed) % 480;
}

/* Starlight Twinkle: naturally sparse firefly stars twinkling gently */
static void render_starlight_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    int max_slots = full_pwr ? MAX_STAR_SLOTS : 5;
    uint16_t base_life = (uint16_t)(2600 - rt.speed * 320);

    for (int i = 0; i < max_slots; i++) {
        if (!rt.stars[i].active) {
            if ((srgb_rand_next() % 10) == 0) {
                uint32_t rnd = srgb_rand_next();
                rt.stars[i].active = true;
                rt.stars[i].led_idx = (uint8_t)(UNDERGLOW_LED_COUNT +
                                                (rnd % (STRIP_NUM_PIXELS - UNDERGLOW_LED_COUNT)));
                rt.stars[i].hue_delta = (int8_t)((int)(rnd >> 8) % 51 - 25);
                rt.stars[i].start_ms = now;
                rt.stars[i].life_ms = (uint16_t)(base_life + ((rnd >> 16) % 600));
            }
            continue;
        }

        int64_t age = now - rt.stars[i].start_ms;
        if (age < 0 || age >= rt.stars[i].life_ms) {
            rt.stars[i].active = false;
            continue;
        }

        uint32_t half = rt.stars[i].life_ms / 2;
        uint32_t dist = (age < half) ? (uint32_t)age : (uint32_t)(rt.stars[i].life_ms - age);
        uint32_t env = (half > 0) ? ((dist * 100U) / half) : 0;
        uint8_t v = (uint8_t)((env * env * eff_brt) / 10000U);
        if (v > 0 && rt.stars[i].led_idx < STRIP_NUM_PIXELS) {
            uint16_t h = (uint16_t)((rt.hue + 360 + rt.stars[i].hue_delta) % 360);
            pixels[rt.stars[i].led_idx] = hsv_to_rgb(h, rt.saturation, v);
        }
    }
}

/* ============================================================================
 * Main Render Pipeline
 * ============================================================================ */
static void srgb_render_work_fn(struct k_work *work) {
    if (!led_strip || !device_is_ready(led_strip)) {
        return;
    }

    memset(pixels, 0, sizeof(pixels));

    k_mutex_lock(&srgb_lock, K_FOREVER);

    if (!rt.awake) {
        rt.last_est_ma = 0;
        k_timer_stop(&srgb_timer);
        k_mutex_unlock(&srgb_lock);
        led_strip_update_rgb(led_strip, pixels, STRIP_NUM_PIXELS);
        return;
    }

    int64_t now = k_uptime_get();
    bool full_pwr = is_full_density_locked();

    /* Step 1: Ambient RGB Layer */
    if (rt.ambient_on) {
        uint8_t eff_brt = MIN(rt.brightness, current_brt_cap_locked());

        switch (rt.effect) {
        case SOFLE_RGB_EFF_RIPPLE:
            render_ripple_locked(now, eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_CROSS:
            render_cross_locked(now, eff_brt);
            break;
        case SOFLE_RGB_EFF_SPLASH:
            render_splash_locked(now, eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_RAINBOW:
            render_rainbow_wave_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_PINWHEEL:
            render_pinwheel_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_BEACON:
            render_beacon_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_AURORA:
            render_aurora_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_SWIRL: {
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                if (full_pwr || led_allowed_in_eco(i)) {
                    uint16_t h = (rt.hue + rt.anim_step + (i * 360) / STRIP_NUM_PIXELS) % 360;
                    pixels[i] = hsv_to_rgb(h, rt.saturation, eff_brt);
                }
            }
            rt.anim_step = (rt.anim_step + rt.speed * 2) % 360;
            break;
        }
        case SOFLE_RGB_EFF_RAIN:
            render_digital_rain_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_STAR:
            render_starlight_locked(now, eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_BREATHE: {
            uint16_t phase = rt.anim_step % 280;
            uint32_t tri = (phase < 140) ? phase : (280 - phase);
            uint8_t b = (uint8_t)(eff_brt * (15 + (tri * 85) / 140) / 100);
            struct led_rgb c = hsv_to_rgb(rt.hue, rt.saturation, b);
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                if (full_pwr || led_allowed_in_eco(i)) {
                    pixels[i] = c;
                }
            }
            rt.anim_step = (rt.anim_step + rt.speed) % 280;
            break;
        }
        case SOFLE_RGB_EFF_SOLID: {
            struct led_rgb c = hsv_to_rgb(rt.hue, rt.saturation, eff_brt);
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                if (full_pwr || led_allowed_in_eco(i)) {
                    pixels[i] = c;
                }
            }
            break;
        }
        case SOFLE_RGB_EFF_UNDERGLOW: {
            struct led_rgb c = hsv_to_rgb(rt.hue, rt.saturation, eff_brt);
            int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
            for (int i = 0; i < limit; i++) {
                if (full_pwr || (i % 2) == 0) {
                    pixels[i] = c;
                }
            }
            break;
        }
        default:
            break;
        }

        /* 3-tier current limiter: ECO 20mA / Battery-Boost 140mA / USB 260mA */
        uint32_t sum_rgb = 0;
        for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
            sum_rgb += (uint32_t)pixels[i].r + pixels[i].g + pixels[i].b;
        }

        uint32_t max_ma = current_max_ma_locked();
        uint32_t max_sum = (max_ma * 765U) / 50U;

        if (sum_rgb > max_sum && sum_rgb > 0) {
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                pixels[i].r = (uint8_t)(((uint32_t)pixels[i].r * max_sum) / sum_rgb);
                pixels[i].g = (uint8_t)(((uint32_t)pixels[i].g * max_sum) / sum_rgb);
                pixels[i].b = (uint8_t)(((uint32_t)pixels[i].b * max_sum) / sum_rgb);
            }
        }
    }

    /* Step 2: Independent Status Indicator Overlay (works even when ambient RGB is OFF) */
    if (rt.indicators_on) {
        bool caps_on = (rt.hid_indicators & HID_INDICATOR_CAPS_LOCK) != 0;
        bool num_on = (rt.hid_indicators & HID_INDICATOR_NUM_LOCK) != 0;

        if (caps_on) {
#if IS_CENTRAL_HALF
            if (CAPS_LED_IDX < STRIP_NUM_PIXELS) {
                pixels[CAPS_LED_IDX] = (struct led_rgb){.r = 36, .g = 4, .b = 6};
            }
#endif
            if (STATUS_LED_IDX < STRIP_NUM_PIXELS) {
                pixels[STATUS_LED_IDX] = (struct led_rgb){.r = 30, .g = 3, .b = 5};
            }
        }

        if (num_on && 2 < STRIP_NUM_PIXELS) {
            pixels[2] = (struct led_rgb){.r = 0, .g = 14, .b = 24};
        }

        if (rt.active_layer > 0) {
            uint8_t target = caps_on ? LAYER_FALLBACK_IDX : STATUS_LED_IDX;
            if (target < STRIP_NUM_PIXELS) {
                switch (rt.active_layer) {
                case 1: /* Layer 1: Cyan */
                    pixels[target] = (struct led_rgb){.r = 0, .g = 24, .b = 24};
                    break;
                case 2: /* Layer 2: Amber */
                    pixels[target] = (struct led_rgb){.r = 28, .g = 16, .b = 0};
                    break;
                default: /* Layer 3+ ADJUST: Violet */
                    pixels[target] = (struct led_rgb){.r = 24, .g = 4, .b = 28};
                    break;
                }
            }
        }

        /* Low battery heartbeat (<= 15% on battery): subtle red pulse every 6s */
        if (!rt.usb_powered && rt.battery_pct <= 15 && STATUS_LED_IDX < STRIP_NUM_PIXELS) {
            int64_t cycle = now % 6000;
            if (cycle < 450) {
                pixels[STATUS_LED_IDX] = (struct led_rgb){.r = 28, .g = 0, .b = 0};
                if (1 < STRIP_NUM_PIXELS) {
                    pixels[1] = (struct led_rgb){.r = 18, .g = 0, .b = 0};
                }
            }
        }

        if (now < rt.flash_until_ms && STATUS_LED_IDX < STRIP_NUM_PIXELS) {
            if (((now / 150) % 2) == 0) {
                pixels[STATUS_LED_IDX] = rt.flash_color;
            }
        }
    }

    /* Step 3: On-Demand 6-LED Underglow Battery Progress Bar (D31..D36 = index 1..6) */
    if (now < rt.batt_bar_until_ms && STRIP_NUM_PIXELS >= UNDERGLOW_LED_COUNT) {
        uint8_t lit = (uint8_t)((rt.battery_pct * 6U + 99U) / 100U);
        lit = CLAMP(lit, 1, 6);

        struct led_rgb bar_c;
        if (rt.battery_pct > 60) {
            bar_c = (struct led_rgb){.r = 0, .g = 28, .b = 8};
        } else if (rt.battery_pct > 25) {
            bar_c = (struct led_rgb){.r = 28, .g = 18, .b = 0};
        } else {
            bar_c = (struct led_rgb){.r = 32, .g = 2, .b = 2};
        }

        for (int i = 1; i <= 6; i++) {
            pixels[i] = (i <= lit) ? bar_c : (struct led_rgb){0, 0, 0};
        }
    }

    uint32_t final_sum = 0;
    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        final_sum += (uint32_t)pixels[i].r + pixels[i].g + pixels[i].b;
    }
    rt.last_est_ma = (uint16_t)((final_sum * 50U + 382U) / 765U);

    if (!srgb_needs_animation_locked()) {
        k_timer_stop(&srgb_timer);
    }

    k_mutex_unlock(&srgb_lock);

    int err = led_strip_update_rgb(led_strip, pixels, STRIP_NUM_PIXELS);
    if (err < 0) {
        LOG_ERR("Sofle RGB strip update failed (%d)", err);
    }
}

void sofle_rgb_get_status(struct sofle_rgb_status *out) {
    if (!out) {
        return;
    }
    k_mutex_lock(&srgb_lock, K_FOREVER);
    out->ambient_on = rt.ambient_on;
    out->indicators_on = rt.indicators_on;
    out->battery_boost = rt.battery_boost;
    out->effect = rt.effect;
    out->brightness = rt.brightness;
    out->saturation = rt.saturation;
    out->hue = rt.hue;
    out->usb_powered = is_unified_usb_locked();
    out->est_ma = rt.last_est_ma;
    k_mutex_unlock(&srgb_lock);
}

/* ============================================================================
 * Split BLE Unified USB Power Sync
 *   - Peripheral exposes a 1-byte GATT characteristic reporting its 5V VBUS state.
 *   - Central subscribes & reads it over the split BLE link (BT_CONN_ROLE_CENTRAL).
 *   - Full USB RGB power (260 mA / 100%) unlocks ONLY when BOTH halves have USB 5V;
 *     single-side USB keeps BOTH halves unified on the safe battery tier.
 * ============================================================================ */
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)

#define SOFLE_PWR_SVC_UUID_VAL \
    BT_UUID_128_ENCODE(0x50f1e210, 0x7a42, 0x4b91, 0x9c88, 0x50f1e0000001)
#define SOFLE_PWR_CHAR_UUID_VAL \
    BT_UUID_128_ENCODE(0x50f1e210, 0x7a42, 0x4b91, 0x9c88, 0x50f1e0000002)

#if !IS_CENTRAL_HALF
static struct bt_uuid_128 sofle_pwr_svc_uuid = BT_UUID_INIT_128(SOFLE_PWR_SVC_UUID_VAL);
#endif
static struct bt_uuid_128 sofle_pwr_char_uuid = BT_UUID_INIT_128(SOFLE_PWR_CHAR_UUID_VAL);

#if IS_CENTRAL_HALF

static void srgb_push_to_peer_fn(struct k_work *work) {
#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)
    k_mutex_lock(&srgb_lock, K_FOREVER);
    uint32_t packed = srgb_pack_state();
    k_mutex_unlock(&srgb_lock);

    struct zmk_behavior_binding binding = {
        .behavior_dev = DEVICE_DT_NAME(DT_DRV_INST(0)),
        .param1 = SRGB_SYNC_STATE,
        .param2 = packed,
    };
    struct zmk_behavior_binding_event ev = {
        .position = 0,
        .timestamp = k_uptime_get(),
    };
    zmk_split_central_invoke_behavior(0, &binding, ev, true);
#else
    ARG_UNUSED(work);
#endif
}
static K_WORK_DEFINE(srgb_push_to_peer_work, srgb_push_to_peer_fn);

static void srgb_queue_push_to_peer(void) {
    k_work_submit_to_queue(zmk_workqueue_lowprio_work_q(), &srgb_push_to_peer_work);
}

static struct bt_conn *sofle_peer_conn;
static uint16_t sofle_peer_val_handle;
static struct bt_gatt_discover_params sofle_disc_params;
static struct bt_gatt_discover_params sofle_sub_disc_params;
static struct bt_gatt_subscribe_params sofle_sub_params;
static struct bt_gatt_read_params sofle_read_params;

static void sofle_central_apply_peer_usb(bool peer_usb, bool force_sync) {
    k_mutex_lock(&srgb_lock, K_FOREVER);
    bool prev_uni = is_unified_usb_locked();
    bool peer_changed = (peer_usb != rt.peer_usb_powered);
    rt.peer_usb_powered = peer_usb;
    bool now_uni = is_unified_usb_locked();
    rt.unified_usb_ok = now_uni;
    bool show_toast = (prev_uni != now_uni) && rt.ambient_on;
    bool boosted = rt.battery_boost;
    if (peer_changed || (prev_uni != now_uni)) {
        srgb_schedule_locked();
    }
    k_mutex_unlock(&srgb_lock);

    if (force_sync || (prev_uni != now_uni)) {
        srgb_queue_push_to_peer();
    }
    if (show_toast) {
        sofle_oled_notify_toast("PWR", now_uni ? "USB+" : (boosted ? "BST!" : "ECO"));
    }
}

static uint8_t sofle_peer_notify_cb(struct bt_conn *conn,
                                    struct bt_gatt_subscribe_params *params, const void *data,
                                    uint16_t length) {
    if (!data) {
        params->value_handle = 0U;
        return BT_GATT_ITER_STOP;
    }
    if (length >= 1) {
        bool peer_usb = (((const uint8_t *)data)[0] != 0);
        sofle_central_apply_peer_usb(peer_usb, false);
    }
    return BT_GATT_ITER_CONTINUE;
}

static uint8_t sofle_peer_read_cb(struct bt_conn *conn, uint8_t err,
                                  struct bt_gatt_read_params *params, const void *data,
                                  uint16_t length) {
    if (!err && data && length >= 1) {
        bool peer_usb = (((const uint8_t *)data)[0] != 0);
        sofle_central_apply_peer_usb(peer_usb, true);
    } else {
        /* Even if initial read fails, sync our current RGB state to peer */
        srgb_queue_push_to_peer();
    }
    return BT_GATT_ITER_STOP;
}

static void sofle_peer_read_work_fn(struct k_work *work) {
    ARG_UNUSED(work);
    if (!sofle_peer_conn || sofle_peer_val_handle == 0) {
        return;
    }
    memset(&sofle_read_params, 0, sizeof(sofle_read_params));
    sofle_read_params.func = sofle_peer_read_cb;
    sofle_read_params.handle_count = 1;
    sofle_read_params.single.handle = sofle_peer_val_handle;
    sofle_read_params.single.offset = 0;
    int err = bt_gatt_read(sofle_peer_conn, &sofle_read_params);
    if (err) {
        LOG_DBG("Sofle peer USB read failed (%d)", err);
        srgb_queue_push_to_peer();
    }
}
static K_WORK_DELAYABLE_DEFINE(sofle_peer_read_work, sofle_peer_read_work_fn);

static uint8_t sofle_peer_disc_cb(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                                  struct bt_gatt_discover_params *params) {
    if (!attr) {
        return BT_GATT_ITER_STOP;
    }
    if (params->type == BT_GATT_DISCOVER_CHARACTERISTIC) {
        sofle_peer_val_handle = bt_gatt_attr_value_handle(attr);
        memset(&sofle_sub_params, 0, sizeof(sofle_sub_params));
        sofle_sub_params.notify = sofle_peer_notify_cb;
        sofle_sub_params.value = BT_GATT_CCC_NOTIFY;
        sofle_sub_params.value_handle = sofle_peer_val_handle;
        sofle_sub_params.end_handle = BT_ATT_LAST_ATTRIBUTE_HANDLE;
        sofle_sub_params.disc_params = &sofle_sub_disc_params;

        int err = bt_gatt_subscribe(conn, &sofle_sub_params);
        if (err && err != -EALREADY) {
            LOG_DBG("Sofle peer USB subscribe err (%d)", err);
        }
        k_work_reschedule_for_queue(zmk_workqueue_lowprio_work_q(), &sofle_peer_read_work,
                                    K_MSEC(350));
        return BT_GATT_ITER_STOP;
    }
    return BT_GATT_ITER_CONTINUE;
}

static void sofle_peer_disc_work_fn(struct k_work *work) {
    ARG_UNUSED(work);
    if (!sofle_peer_conn) {
        return;
    }
    memset(&sofle_disc_params, 0, sizeof(sofle_disc_params));
    sofle_disc_params.uuid = &sofle_pwr_char_uuid.uuid;
    sofle_disc_params.func = sofle_peer_disc_cb;
    sofle_disc_params.start_handle = BT_ATT_FIRST_ATTRIBUTE_HANDLE;
    sofle_disc_params.end_handle = BT_ATT_LAST_ATTRIBUTE_HANDLE;
    sofle_disc_params.type = BT_GATT_DISCOVER_CHARACTERISTIC;

    int err = bt_gatt_discover(sofle_peer_conn, &sofle_disc_params);
    if (err) {
        LOG_DBG("Sofle peer USB discover err (%d)", err);
    }
}
static K_WORK_DELAYABLE_DEFINE(sofle_peer_disc_work, sofle_peer_disc_work_fn);

static void sofle_peer_connected(struct bt_conn *conn, uint8_t err) {
    if (err) {
        return;
    }
    struct bt_conn_info info;
    if (bt_conn_get_info(conn, &info) != 0 || info.role != BT_CONN_ROLE_CENTRAL) {
        return;
    }
    if (sofle_peer_conn) {
        bt_conn_unref(sofle_peer_conn);
    }
    sofle_peer_conn = bt_conn_ref(conn);
    sofle_peer_val_handle = 0;
    /* Delay discovery until ZMK finishes its own split service discovery */
    k_work_reschedule_for_queue(zmk_workqueue_lowprio_work_q(), &sofle_peer_disc_work,
                                K_MSEC(1500));
}

static void sofle_peer_disconnected(struct bt_conn *conn, uint8_t reason) {
    ARG_UNUSED(reason);
    if (conn != sofle_peer_conn) {
        return;
    }
    k_work_cancel_delayable(&sofle_peer_disc_work);
    k_work_cancel_delayable(&sofle_peer_read_work);
    bt_conn_unref(sofle_peer_conn);
    sofle_peer_conn = NULL;
    sofle_peer_val_handle = 0;
    sofle_central_apply_peer_usb(false, false);
}

BT_CONN_CB_DEFINE(sofle_peer_conn_cb) = {
    .connected = sofle_peer_connected,
    .disconnected = sofle_peer_disconnected,
};

#else /* Peripheral half: expose local USB 5V VBUS state to Central */

static bool sofle_pwr_notify_enabled;

static ssize_t sofle_pwr_read_cb(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                                 uint16_t len, uint16_t offset) {
    k_mutex_lock(&srgb_lock, K_FOREVER);
    uint8_t val = rt.usb_powered ? 1U : 0U;
    k_mutex_unlock(&srgb_lock);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &val, sizeof(val));
}

static void sofle_pwr_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value) {
    ARG_UNUSED(attr);
    sofle_pwr_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

BT_GATT_SERVICE_DEFINE(
    sofle_pwr_svc,
    BT_GATT_PRIMARY_SERVICE(&sofle_pwr_svc_uuid),
    BT_GATT_CHARACTERISTIC(&sofle_pwr_char_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, sofle_pwr_read_cb, NULL, NULL),
    BT_GATT_CCC(sofle_pwr_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
);

static void sofle_pwr_notify_work_fn(struct k_work *work) {
    ARG_UNUSED(work);
    if (!sofle_pwr_notify_enabled) {
        return;
    }
    k_mutex_lock(&srgb_lock, K_FOREVER);
    uint8_t val = rt.usb_powered ? 1U : 0U;
    k_mutex_unlock(&srgb_lock);
    (void)bt_gatt_notify(NULL, &sofle_pwr_svc.attrs[1], &val, sizeof(val));
}
static K_WORK_DEFINE(sofle_pwr_notify_work, sofle_pwr_notify_work_fn);

static void srgb_notify_peripheral_usb(void) {
    k_work_submit_to_queue(zmk_workqueue_lowprio_work_q(), &sofle_pwr_notify_work);
}

#endif /* IS_CENTRAL_HALF */
#endif /* CONFIG_ZMK_SPLIT_BLE */

/* --- Event Listeners --- */

static int srgb_event_listener(const zmk_event_t *eh) {
    k_mutex_lock(&srgb_lock, K_FOREVER);

    const struct zmk_position_state_changed *pos = as_zmk_position_state_changed(eh);
    if (pos) {
        if (pos->state && rt.awake && rt.ambient_on && is_reactive_effect(rt.effect)) {
            int8_t r, c;
            if (pos_to_local_rc(pos->position, &r, &c)) {
                struct ripple_wave *slot = &rt.waves[rt.wave_cursor];
                rt.wave_cursor = (rt.wave_cursor + 1) % MAX_RIPPLE_WAVES;
                slot->active = true;
                slot->r = r;
                slot->c = c;
                slot->start_ms = k_uptime_get();
                srgb_schedule_locked();
            }
        }
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

    const struct zmk_activity_state_changed *act = as_zmk_activity_state_changed(eh);
    if (act) {
        rt.awake = (act->state == ZMK_ACTIVITY_ACTIVE);
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
    const struct zmk_usb_conn_state_changed *usb = as_zmk_usb_conn_state_changed(eh);
    if (usb) {
        bool now_usb = zmk_usb_is_powered();
        bool local_changed = (now_usb != rt.usb_powered);
        bool prev_uni = is_unified_usb_locked();
        rt.usb_powered = now_usb;
#if !IS_CENTRAL_HALF
        if (!now_usb) {
            rt.unified_usb_ok = false;
        }
#else
        rt.unified_usb_ok = is_unified_usb_locked();
#endif
        bool now_uni = is_unified_usb_locked();
        bool show_pwr_toast = (prev_uni != now_uni) && rt.ambient_on;
        bool show_half_toast = local_changed && now_usb && !now_uni && rt.ambient_on;
        bool boosted = rt.battery_boost;
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);

#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
#if IS_CENTRAL_HALF
        if (prev_uni != now_uni) {
            srgb_queue_push_to_peer();
        }
#else
        if (local_changed) {
            srgb_notify_peripheral_usb();
        }
#endif
#endif
        if (show_pwr_toast) {
            sofle_oled_notify_toast("PWR", now_uni ? "USB+" : (boosted ? "BST!" : "ECO"));
        } else if (show_half_toast) {
            sofle_oled_notify_toast("USB", "1/2");
        }
        return 0;
    }
#endif

#if !IS_CENTRAL_HALF && IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
    const struct zmk_split_peripheral_status_changed *pstat =
        as_zmk_split_peripheral_status_changed(eh);
    if (pstat) {
        if (!pstat->connected && rt.unified_usb_ok) {
            rt.unified_usb_ok = false;
            srgb_schedule_locked();
        }
        k_mutex_unlock(&srgb_lock);
        return 0;
    }
#endif

    const struct zmk_hid_indicators_changed *hid = as_zmk_hid_indicators_changed(eh);
    if (hid) {
        rt.hid_indicators = hid->indicators;
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

    const struct zmk_battery_state_changed *batt = as_zmk_battery_state_changed(eh);
    if (batt) {
        rt.battery_pct = batt->state_of_charge;
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

#if IS_CENTRAL_HALF
    const struct zmk_layer_state_changed *layer = as_zmk_layer_state_changed(eh);
    if (layer) {
        rt.active_layer = zmk_keymap_highest_layer_active();
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

    const struct zmk_endpoint_changed *ep = as_zmk_endpoint_changed(eh);
    const struct zmk_ble_active_profile_changed *ble = as_zmk_ble_active_profile_changed(eh);
    if (ep || ble) {
        struct zmk_endpoint_instance inst = zmk_endpoint_get_selected();
        if (inst.transport == ZMK_TRANSPORT_USB) {
            rt.flash_color = (struct led_rgb){.r = 22, .g = 22, .b = 18};
        } else if (zmk_ble_active_profile_is_connected()) {
            rt.flash_color = (struct led_rgb){.r = 0, .g = 26, .b = 8};
        } else {
            rt.flash_color = (struct led_rgb){.r = 0, .g = 12, .b = 28};
        }
        rt.flash_until_ms = k_uptime_get() + FLASH_DURATION_MS;
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return 0;
    }
#endif

    k_mutex_unlock(&srgb_lock);
    return 0;
}

ZMK_LISTENER(sofle_rgb_engine, srgb_event_listener);
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_position_state_changed);
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_activity_state_changed);
#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_usb_conn_state_changed);
#endif
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_hid_indicators_changed);
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_battery_state_changed);
#if IS_CENTRAL_HALF
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_layer_state_changed);
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_endpoint_changed);
#if IS_ENABLED(CONFIG_ZMK_BLE)
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_ble_active_profile_changed);
#endif
#elif IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_split_peripheral_status_changed);
#endif

/* --- ZMK Behavior Implementation (&sofle_rgb <cmd>) with Split Sync + Studio Metadata --- */

#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)

#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)
static const struct behavior_parameter_value_metadata srgb_param_values[] = {
    {.display_name = "Toggle Ambient RGB",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_TOG},
    {.display_name = "Ambient RGB On",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_ON},
    {.display_name = "Ambient RGB Off",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_OFF},
    {.display_name = "Next Effect (13 Modes)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_EFF},
    {.display_name = "Prev Effect (13 Modes)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_EFR},
    {.display_name = "Hue Up (+10 deg)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_HUI},
    {.display_name = "Hue Down (-10 deg)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_HUD},
    {.display_name = "Saturation Up (+10%)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_SAI},
    {.display_name = "Saturation Down (-10%)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_SAD},
    {.display_name = "Brightness Up (+5%)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_BRI},
    {.display_name = "Brightness Down (-5%)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_BRD},
    {.display_name = "Speed Up (1..5)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_SPI},
    {.display_name = "Speed Down (1..5)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_SPD},
    {.display_name = "Ripple Decay (Short/Mid/Long)",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_DEC},
    {.display_name = "Unlock Battery RGB Limit",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_BOOST},
    {.display_name = "Toggle Status LEDs",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_IND},
    {.display_name = "Show Battery LED Bar",
     .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE,
     .value = SRGB_BATT},
};

static const struct behavior_parameter_metadata_set srgb_meta_sets[] = {
    {
        .param1_values = srgb_param_values,
        .param1_values_len = ARRAY_SIZE(srgb_param_values),
    },
};

static const struct behavior_parameter_metadata srgb_metadata = {
    .sets_len = ARRAY_SIZE(srgb_meta_sets),
    .sets = srgb_meta_sets,
};
#endif /* CONFIG_ZMK_BEHAVIOR_METADATA */

static void srgb_apply_command_locked(uint32_t cmd, char *toast1, size_t t1_sz, char *toast2,
                                      size_t t2_sz) {
    switch (cmd) {
    case SRGB_TOG:
        rt.ambient_on = !rt.ambient_on;
        snprintf(toast1, t1_sz, "RGB");
        snprintf(toast2, t2_sz, "%s", rt.ambient_on ? effect_short_name(rt.effect) : "OFF");
        break;
    case SRGB_ON:
        rt.ambient_on = true;
        snprintf(toast1, t1_sz, "RGB");
        snprintf(toast2, t2_sz, "%s", effect_short_name(rt.effect));
        break;
    case SRGB_OFF:
        rt.ambient_on = false;
        snprintf(toast1, t1_sz, "RGB");
        snprintf(toast2, t2_sz, "OFF");
        break;
    case SRGB_EFF:
        rt.effect = (rt.effect + 1) % SOFLE_RGB_EFF_COUNT;
        rt.ambient_on = true;
        snprintf(toast1, t1_sz, "EFF");
        snprintf(toast2, t2_sz, "%s", effect_short_name(rt.effect));
        break;
    case SRGB_EFR:
        rt.effect = (rt.effect + SOFLE_RGB_EFF_COUNT - 1) % SOFLE_RGB_EFF_COUNT;
        rt.ambient_on = true;
        snprintf(toast1, t1_sz, "EFF");
        snprintf(toast2, t2_sz, "%s", effect_short_name(rt.effect));
        break;
    case SRGB_HUI:
        rt.hue = (rt.hue + HUE_STEP) % 360;
        snprintf(toast1, t1_sz, "HUE");
        snprintf(toast2, t2_sz, "%u", rt.hue);
        break;
    case SRGB_HUD:
        rt.hue = (rt.hue + 360 - HUE_STEP) % 360;
        snprintf(toast1, t1_sz, "HUE");
        snprintf(toast2, t2_sz, "%u", rt.hue);
        break;
    case SRGB_SAI:
        rt.saturation = MIN(100, rt.saturation + SAT_STEP);
        snprintf(toast1, t1_sz, "SAT");
        snprintf(toast2, t2_sz, "%u%%", rt.saturation);
        break;
    case SRGB_SAD:
        rt.saturation = (rt.saturation >= SAT_STEP) ? (rt.saturation - SAT_STEP) : 0;
        snprintf(toast1, t1_sz, "SAT");
        snprintf(toast2, t2_sz, "%u%%", rt.saturation);
        break;
    case SRGB_BRI: {
        uint8_t cap = current_brt_cap_locked();
        rt.brightness = MIN(cap, rt.brightness + BRT_STEP);
        snprintf(toast1, t1_sz, "BRT");
        snprintf(toast2, t2_sz, "%u%%", rt.brightness);
        break;
    }
    case SRGB_BRD:
        rt.brightness = (rt.brightness > BRT_MIN + BRT_STEP) ? (rt.brightness - BRT_STEP) : BRT_MIN;
        snprintf(toast1, t1_sz, "BRT");
        snprintf(toast2, t2_sz, "%u%%", rt.brightness);
        break;
    case SRGB_SPI:
        rt.speed = MIN(SPEED_MAX, rt.speed + 1);
        snprintf(toast1, t1_sz, "SPD");
        snprintf(toast2, t2_sz, "LV %u", rt.speed);
        break;
    case SRGB_SPD:
        rt.speed = (rt.speed > SPEED_MIN) ? (rt.speed - 1) : SPEED_MIN;
        snprintf(toast1, t1_sz, "SPD");
        snprintf(toast2, t2_sz, "LV %u", rt.speed);
        break;
    case SRGB_DEC:
        rt.decay = (rt.decay + 1) % DECAY_COUNT;
        snprintf(toast1, t1_sz, "DECAY");
        snprintf(toast2, t2_sz, "%s", decay_short_name(rt.decay));
        break;
    case SRGB_BOOST:
        rt.battery_boost = !rt.battery_boost;
        snprintf(toast1, t1_sz, "LIMIT");
        snprintf(toast2, t2_sz, "%s", rt.battery_boost ? "BST!" : "ECO");
        break;
    case SRGB_IND:
        rt.indicators_on = !rt.indicators_on;
        snprintf(toast1, t1_sz, "IND");
        snprintf(toast2, t2_sz, "%s", rt.indicators_on ? "ON" : "OFF");
        break;
    default:
        break;
    }
}

static int srgb_convert_central_params(struct zmk_behavior_binding *binding,
                                       struct zmk_behavior_binding_event event) {
    if (binding->param1 == SRGB_BATT) {
        return 0;
    }

    char t1[10] = {0};
    char t2[10] = {0};

    k_mutex_lock(&srgb_lock, K_FOREVER);
    srgb_apply_command_locked(binding->param1, t1, sizeof(t1), t2, sizeof(t2));
    uint32_t packed = srgb_pack_state();
    k_mutex_unlock(&srgb_lock);

    if (t1[0] != '\0') {
        sofle_oled_notify_toast(t1, t2);
    }

    binding->param1 = SRGB_SYNC_STATE;
    binding->param2 = packed;
    return 0;
}

static int srgb_behavior_pressed(struct zmk_behavior_binding *binding,
                                 struct zmk_behavior_binding_event event) {
    char t1[10] = {0};
    char t2[10] = {0};
    bool should_save = false;

    k_mutex_lock(&srgb_lock, K_FOREVER);

    if (binding->param1 == SRGB_BATT) {
        rt.battery_pct = zmk_battery_state_of_charge();
        rt.batt_bar_until_ms = k_uptime_get() + BATT_BAR_DURATION_MS;
        snprintf(t1, sizeof(t1), "BATT");
        snprintf(t2, sizeof(t2), "%u%%", rt.battery_pct);
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        sofle_oled_notify_toast(t1, t2);
        return ZMK_BEHAVIOR_OPAQUE;
    }

    if (binding->param1 == SRGB_SYNC_STATE) {
        bool prev_on = rt.ambient_on;
        bool prev_ind = rt.indicators_on;
        bool prev_bst = rt.battery_boost;
        bool prev_uni = is_unified_usb_locked();
        uint8_t prev_eff = rt.effect;
        uint8_t prev_brt = rt.brightness;
        uint8_t prev_sat = rt.saturation;
        uint16_t prev_hue = rt.hue;
        uint8_t prev_spd = rt.speed;
        uint8_t prev_dec = rt.decay;
        srgb_unpack_state(binding->param2);
        bool now_uni = is_unified_usb_locked();
        /* Only persist to Flash when actual user preferences changed (not USB plug/unplug) */
        should_save = (prev_eff != rt.effect) || (prev_brt != rt.brightness) ||
                      (prev_sat != rt.saturation) || (prev_hue != rt.hue) ||
                      (prev_spd != rt.speed) || (prev_dec != rt.decay) ||
                      (prev_ind != rt.indicators_on);

#if !IS_CENTRAL_HALF
        if (prev_uni != now_uni && rt.ambient_on) {
            snprintf(t1, sizeof(t1), "PWR");
            snprintf(t2, sizeof(t2), "%s", now_uni ? "USB+" : (rt.battery_boost ? "BST!" : "ECO"));
        } else if (prev_bst != rt.battery_boost) {
            snprintf(t1, sizeof(t1), "LIMIT");
            snprintf(t2, sizeof(t2), "%s", rt.battery_boost ? "BST!" : "ECO");
        } else if (prev_on != rt.ambient_on) {
            snprintf(t1, sizeof(t1), "RGB");
            snprintf(t2, sizeof(t2), "%s", rt.ambient_on ? effect_short_name(rt.effect) : "OFF");
        } else if (prev_eff != rt.effect) {
            snprintf(t1, sizeof(t1), "EFF");
            snprintf(t2, sizeof(t2), "%s", effect_short_name(rt.effect));
        } else if (prev_brt != rt.brightness) {
            snprintf(t1, sizeof(t1), "BRT");
            snprintf(t2, sizeof(t2), "%u%%", rt.brightness);
        } else if (prev_sat != rt.saturation) {
            snprintf(t1, sizeof(t1), "SAT");
            snprintf(t2, sizeof(t2), "%u%%", rt.saturation);
        } else if (prev_spd != rt.speed) {
            snprintf(t1, sizeof(t1), "SPD");
            snprintf(t2, sizeof(t2), "LV %u", rt.speed);
        } else if (prev_dec != rt.decay) {
            snprintf(t1, sizeof(t1), "DECAY");
            snprintf(t2, sizeof(t2), "%s", decay_short_name(rt.decay));
        }
#else
        (void)prev_on;
        (void)prev_bst;
        (void)prev_uni;
        (void)now_uni;
#endif
    } else {
        srgb_apply_command_locked(binding->param1, t1, sizeof(t1), t2, sizeof(t2));
        should_save = true;
    }

    srgb_schedule_locked();
    k_mutex_unlock(&srgb_lock);

    if (t1[0] != '\0') {
        sofle_oled_notify_toast(t1, t2);
    }
    if (should_save) {
        srgb_queue_save();
    }
    return ZMK_BEHAVIOR_OPAQUE;
}

static int srgb_behavior_released(struct zmk_behavior_binding *binding,
                                  struct zmk_behavior_binding_event event) {
    return ZMK_BEHAVIOR_OPAQUE;
}

static const struct behavior_driver_api srgb_behavior_api = {
    .binding_convert_central_state_dependent_params = srgb_convert_central_params,
    .binding_pressed = srgb_behavior_pressed,
    .binding_released = srgb_behavior_released,
    .locality = BEHAVIOR_LOCALITY_GLOBAL,
#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)
    .parameter_metadata = &srgb_metadata,
#endif
};

BEHAVIOR_DT_INST_DEFINE(0, NULL, NULL, NULL, NULL, POST_KERNEL, CONFIG_KERNEL_INIT_PRIORITY_DEFAULT,
                        &srgb_behavior_api);

#endif /* DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT) */

static int srgb_sys_init(void) {
    led_strip = DEVICE_DT_GET(STRIP_CHOSEN);
    if (!device_is_ready(led_strip)) {
        LOG_ERR("Sofle RGB strip device not ready");
        return -ENODEV;
    }

#if IS_ENABLED(CONFIG_SETTINGS)
    k_work_init_delayable(&srgb_save_work, srgb_save_work_fn);
#endif

    k_mutex_lock(&srgb_lock, K_FOREVER);
#if IS_ENABLED(CONFIG_USB_DEVICE_STACK)
    rt.usb_powered = zmk_usb_is_powered();
#else
    rt.usb_powered = false;
#endif
    rt.battery_pct = zmk_battery_state_of_charge();
#if IS_CENTRAL_HALF
    rt.hid_indicators = zmk_hid_indicators_get_current_profile();
#else
    rt.hid_indicators = 0;
#endif
    rt.awake = (zmk_activity_get_state() == ZMK_ACTIVITY_ACTIVE);
    srgb_schedule_locked();
    k_mutex_unlock(&srgb_lock);

    return 0;
}

SYS_INIT(srgb_sys_init, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);
