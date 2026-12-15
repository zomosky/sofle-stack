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
#include <zmk/split/bluetooth/peripheral.h>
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
#define LAYER_FALLBACK_IDX   3

#define TICK_PERIOD_MS       20    /* 50 FPS QMK-grade silky animations; stopped when idle */
#define FLASH_DURATION_MS    1200
#define DEV_IND_DURATION_MS  2600  /* 2.6s per-key BT1..5 / USB pairing status overlay */
#define BATT_BAR_DURATION_MS 2600  /* 2.6s 1..0 color gradient battery bar + underglow gauge */
#define BOOT_ALL_LED_TEST_MS 30000 /* 30s gentle low-brightness all-36-LED boot QA window */
#define BOOT_QA_BRT_CAP      25    /* Soft non-glaring brightness cap during 30s boot QA */
#define BOOT_QA_MAX_MA       36    /* Soft ~1 mA/LED cap on USB during 30s boot QA (20 mA on battery) */

#define MAX_RIPPLE_WAVES     6
#define MAX_STAR_SLOTS       10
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

/* Exact QMK-style physical (x: 0..127 pinky->inner, y: 0..63 top->bottom) coordinates for all 36 LEDs
 * Derived 1:1 from Sofle RGB v2.1 Improved PCB CAD coordinates (both 7 underglow + 29 per-key LEDs) */
static const uint8_t led_xy[36][2] = {
    {106, 29}, /* [ 0] D37  */ { 25, 15}, /* [ 1] D33  */ { 59, 11}, /* [ 2] D32  */
    { 93, 14}, /* [ 3] D31  */ {103, 50}, /* [ 4] D34  */ { 68, 47}, /* [ 5] D35  */
    { 36, 48}, /* [ 6] D36  */ { 42, 47}, /* [ 7] SW30 */ {  9, 39}, /* [ 8] SW24 */
    {  9, 28}, /* [ 9] SW18 */ {  9, 17}, /* [10] SW12 */ {  9,  7}, /* [11] SW6  */
    { 25,  7}, /* [12] SW5  */ { 25, 17}, /* [13] SW11 */ { 25, 28}, /* [14] SW17 */
    { 25, 39}, /* [15] SW23 */ { 59, 46}, /* [16] SW29 */ { 76, 47}, /* [17] SW28 */
    { 42, 36}, /* [18] SW22 */ { 42, 25}, /* [19] SW16 */ { 42, 15}, /* [20] SW10 */
    { 42,  4}, /* [21] SW4  */ { 59,  3}, /* [22] SW3  */ { 59, 13}, /* [23] SW9  */
    { 59, 24}, /* [24] SW15 */ { 59, 35}, /* [25] SW21 */ { 97, 50}, /* [26] SW27 */
    {110, 54}, /* [27] SW26 */ { 76, 36}, /* [28] SW20 */ { 76, 25}, /* [29] SW14 */
    { 76, 15}, /* [30] SW8  */ { 76,  4}, /* [31] SW2  */ { 93,  5}, /* [32] SW1  */
    { 93, 16}, /* [33] SW7  */ { 93, 27}, /* [34] SW13 */ { 93, 38}, /* [35] SW19 */
};

/* Precomputed polar angle (0..255) & radial distance (0..68) around board center (55, 26) for QMK Pinwheel/Beacon/Spiral */
static const uint8_t led_ang[36] = {
      3, 142, 202, 244,  19,  42,  93,  87, 117, 126, 136, 144,
    151, 140, 125, 111,  56,  32, 101, 130, 156, 170, 199, 204,
    238,  48,  21,  19,  19, 255, 237, 223, 236, 246,   1,  13,
};

static const uint8_t led_dist[36] = {
    51, 34, 21, 41, 59, 32, 37, 33, 50, 46, 48, 53,
    40, 33, 30, 35, 29, 36, 19, 13, 20, 33, 32, 18,
     5, 13, 54, 68, 25, 21, 26, 37, 48, 40, 38, 42,
};

struct ripple_wave {
    bool active;
    int8_t r;
    int8_t c;
    uint8_t x;
    uint8_t y;
    int64_t start_ms;
};

struct star_slot {
    bool active;
    uint8_t led_idx;
    int8_t hue_delta;
    int64_t start_ms;
    uint16_t life_ms;
};

struct rain_col {
    uint16_t pos256; /* 0..1791 -> row 0.0 .. 7.0 (includes off-bottom gap) */
    uint8_t spd;     /* velocity per 20ms tick */
    uint8_t wait;    /* random pause ticks before respawning drop */
};

/* Persisted user RGB preferences (battery_boost always resets false on cold boot) */
struct srgb_saved_prefs {
    uint16_t hue;
    uint8_t saturation;
    uint8_t brightness;
    uint8_t effect;
    uint8_t speed;
    uint8_t decay;
    bool indicators_on;
    bool ambient_on;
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
    uint16_t phase16;   /* Continuous 0..65535 time-driven animation phase (top 8 bits = 0..255) */
    int64_t last_render_ms;
    struct rain_col rain[6];
    uint8_t rain_glow[5][6]; /* Smooth phosphor decay buffer (0..255) for QMK Digital Rain */

    bool awake;
    bool boot_qa_done;     /* Cleared early if user manually adjusts RGB during first 30s */
    bool split_connected;  /* True when L+R BLE split link is active */
    bool usb_powered;      /* Local half has 5V VBUS */
    bool peer_usb_powered; /* Central only: Right half has 5V VBUS */
    bool unified_usb_ok;   /* True when BOTH halves have 5V VBUS (when linked) */
    uint8_t battery_pct;
    uint8_t peer_battery_pct;
    bool peer_battery_valid;
    uint8_t batt_bar_pct; /* Synced 0..100% value rendered across 1..0 key bar */
    uint8_t hid_indicators;
    uint8_t active_layer;

    struct ripple_wave waves[MAX_RIPPLE_WAVES];
    uint8_t wave_cursor;
    struct star_slot stars[MAX_STAR_SLOTS];
    uint32_t rng_state;

    int64_t flash_until_ms;
    struct led_rgb flash_color;
    int64_t dev_ind_until_ms;
    uint8_t dev_ind_mode; /* 0=USB, 1=BT conn, 2=BT bonded/reconn, 3=BT open/pairing */
    uint8_t dev_ind_slot; /* 0..4 -> BT1..BT5 */
    int64_t batt_bar_until_ms;
    int64_t last_wake_sync_ms;

    uint16_t last_est_ma;
};

static const struct device *led_strip;
static struct led_rgb pixels[STRIP_NUM_PIXELS];

static struct srgb_runtime rt = {
    .ambient_on = true,     /* Boot ALL-ON rainbow so fresh-flash soldering test works immediately */
    .indicators_on = true,
    .battery_boost = false, /* Safe default: ECO cap active on battery until unlocked */
    .effect = SOFLE_RGB_EFF_RAINBOW,
    .brightness = 60,
    .saturation = 100,
    .hue = 190, /* Ice cyan */
    .speed = 3,
    .decay = DECAY_MID,
    .phase16 = 0,
    .last_render_ms = 0,
    .rain = {
        {.pos256 = 0,    .spd = 15, .wait = 0},
        {.pos256 = 520,  .spd = 21, .wait = 0},
        {.pos256 = 1100, .spd = 13, .wait = 0},
        {.pos256 = 280,  .spd = 18, .wait = 0},
        {.pos256 = 860,  .spd = 23, .wait = 0},
        {.pos256 = 1420, .spd = 16, .wait = 0},
    },
    .rain_glow = {{0}},
    .awake = true,
    .boot_qa_done = false,
    .split_connected = false,
    .usb_powered = false,
    .peer_usb_powered = false,
    .unified_usb_ok = false,
    .battery_pct = 100,
    .peer_battery_pct = 100,
    .peer_battery_valid = false,
    .batt_bar_pct = 100,
    .hid_indicators = 0,
    .active_layer = 0,
    .wave_cursor = 0,
    .rng_state = 0x5A17C391U,
    .flash_until_ms = 0,
    .flash_color = {0, 0, 0},
    .dev_ind_until_ms = 0,
    .dev_ind_mode = 0,
    .dev_ind_slot = 0,
    .batt_bar_until_ms = 0,
    .last_wake_sync_ms = 0,
    .last_est_ma = 0,
};

static K_MUTEX_DEFINE(srgb_lock);

static inline bool is_unified_usb_locked(void) {
    /* Standalone single-half USB (e.g. bench solder test when other half is off):
     * allow full 36-LED USB power immediately so all LEDs can be verified! */
    if (rt.usb_powered && !rt.split_connected) {
        return true;
    }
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

/* Pack all 10 dimensions + 4-bit animation phase cleanly into 32 bits for atomic split sync */
static uint32_t srgb_pack_state_from(const struct srgb_runtime *s, bool uni_usb) {
    uint32_t brt_step = CLAMP(s->brightness / BRT_STEP, 1U, 20U);
    uint32_t sat_step = MIN(s->saturation / SAT_STEP, 10U);
    uint32_t hue_step = (s->hue / HUE_STEP) % 36U;
    uint32_t phase4 = (uint32_t)(s->phase16 >> 12) & 0xFU;

    uint32_t v = 0;
    v |= (s->ambient_on ? 1U : 0U) << 0;
    v |= (s->indicators_on ? 1U : 0U) << 1;
    v |= (s->battery_boost ? 1U : 0U) << 2;
    v |= ((uint32_t)(s->effect & 0xFU)) << 3;
    v |= (brt_step & 0x1FU) << 7;
    v |= (sat_step & 0xFU) << 12;
    v |= (hue_step & 0x3FU) << 16;
    v |= ((uint32_t)(s->speed & 0x7U)) << 22;
    v |= ((uint32_t)(s->decay & 0x3U)) << 25;
    v |= (uni_usb ? 1U : 0U) << 27;
    v |= (phase4 & 0xFU) << 28;
    return v;
}

#if IS_CENTRAL_HALF
static uint32_t srgb_pack_state(void) {
    return srgb_pack_state_from(&rt, is_unified_usb_locked());
}
#endif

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
#if !IS_CENTRAL_HALF
    uint32_t phase4 = (v >> 28) & 0xFU;
    rt.phase16 = (uint16_t)(phase4 << 12);
#endif
}

/* ============================================================================
 * QMK-Grade Integer Math Primitives (sin8, cos8, CIE perceptual gamma, 8-bit HSV)
 *   - 0..255 native resolution (2.55x finer than 0..100%)
 *   - Deterministic rounding with ZERO temporal dithering -> 100% flicker-free!
 * ============================================================================ */
static uint8_t qmk_sin8(uint8_t x) {
    /* Quarter-wave sine table (0..pi/2 -> 0..127) */
    static const uint8_t qsin[65] = {
          0,   3,   6,   9,  12,  16,  19,  22,  25,  28,  31,  34,  37,  40,  43,  46,
         49,  51,  54,  57,  60,  63,  65,  68,  71,  73,  76,  78,  81,  83,  85,  88,
         90,  92,  94,  96,  98, 100, 102, 104, 106, 107, 109, 111, 112, 113, 115, 116,
        117, 118, 120, 121, 122, 122, 123, 124, 125, 125, 126, 126, 126, 127, 127, 127,
        127,
    };
    uint8_t idx = x & 0x3FU;
    uint8_t quad = (x >> 6) & 0x03U;
    switch (quad) {
    case 0:
        return (uint8_t)(128U + qsin[idx]);
    case 1:
        return (uint8_t)(128U + qsin[64U - idx]);
    case 2:
        return (uint8_t)(128U - qsin[idx]);
    default:
        return (uint8_t)(128U - qsin[64U - idx]);
    }
}

static inline uint8_t qmk_cos8(uint8_t x) { return qmk_sin8((uint8_t)(x + 64U)); }

/* 16-bit interpolated raised-cosine wave (0 at phase16=0 -> 65535 at 32768 -> 0 at 65535)
 * Strictly monotonic on inhale & exhale: eliminates low-speed LUT quantization plateaus */
static uint16_t qmk_raised_cos16(uint16_t phase16) {
    uint8_t hi = (uint8_t)(phase16 >> 8);
    uint8_t lo = (uint8_t)(phase16 & 0xFFU);
    uint32_t c0 = 255U - (uint32_t)qmk_cos8(hi);
    uint32_t c1 = 255U - (uint32_t)qmk_cos8((uint8_t)(hi + 1U));
    uint32_t interp = (c0 * (256U - lo) + c1 * lo); /* 0..65280 */
    return (uint16_t)MIN(65535U, interp + (interp >> 8));
}

/* Perceptual CIE-like quadratic gamma curve (0..255 -> 0..255) for organic fades */
static inline uint8_t cie_gamma8(uint8_t v) {
    if (v == 0U) {
        return 0U;
    }
    uint32_t g = ((uint32_t)v * (uint32_t)v + 127U) / 255U;
    return (uint8_t)((g == 0U) ? 1U : g);
}

/* Convert user 0..359 deg hue to QMK 0..255 hue */
static inline uint8_t deg_to_h8(uint16_t deg) { return (uint8_t)(((uint32_t)(deg % 360U) * 256U) / 360U); }

/* Convert user 0..100% sat/val to 0..255 */
static inline uint8_t pct_to_u8(uint8_t pct) { return (uint8_t)(((uint32_t)MIN(pct, 100U) * 255U + 50U) / 100U); }

/* Full 8-bit QMK HSV -> RGB (h: 0..255, s: 0..255, v: 0..255) */
static struct led_rgb hsv_to_rgb_255(uint8_t h, uint8_t s, uint8_t v) {
    if (v == 0U) {
        return (struct led_rgb){0, 0, 0};
    }
    if (s == 0U) {
        return (struct led_rgb){v, v, v};
    }
    uint32_t region = (uint32_t)h / 43U;
    uint32_t rem = ((uint32_t)h - (region * 43U)) * 6U;
    if (rem > 255U) {
        rem = 255U;
    }

    uint32_t p = ((uint32_t)v * (255U - s) + 127U) / 255U;
    uint32_t q = ((uint32_t)v * (255U - ((s * rem + 127U) / 255U)) + 127U) / 255U;
    uint32_t t = ((uint32_t)v * (255U - ((s * (255U - rem) + 127U) / 255U)) + 127U) / 255U;

    switch (region) {
    case 0:
        return (struct led_rgb){v, (uint8_t)t, (uint8_t)p};
    case 1:
        return (struct led_rgb){(uint8_t)q, v, (uint8_t)p};
    case 2:
        return (struct led_rgb){(uint8_t)p, v, (uint8_t)t};
    case 3:
        return (struct led_rgb){(uint8_t)p, (uint8_t)q, v};
    case 4:
        return (struct led_rgb){(uint8_t)t, (uint8_t)p, v};
    default:
        return (struct led_rgb){v, (uint8_t)p, (uint8_t)q};
    }
}

/* Global unified X across split halves (Left: 0..127 pinky->inner, Right: 128..255 inner->pinky) */
static inline uint8_t led_global_x(int idx) {
#if IS_CENTRAL_HALF
    return led_xy[idx][0];
#else
    return (uint8_t)(255U - led_xy[idx][0]);
#endif
}

/* Pre-scale peak 8-bit value to fit an explicit power budget (max_ma) BEFORE applying envelopes.
 * Prevents the safety current limiter from flat-topping Breathing & Aurora curves! */
static uint8_t srgb_budget_peak_v_for_ma(uint8_t eff_brt, uint8_t sat255, int active_leds,
                                         uint32_t max_ma) {
    uint8_t user_v = pct_to_u8(eff_brt);
    if (active_leds <= 0) {
        return user_v;
    }
    uint32_t max_sum = (max_ma * 765U) / 50U;
    /* Average RGB channel sum per unit of V: ~3.0 at S=0 (white), ~1.5 at S=255 (saturated hue) */
    uint32_t sum_per_v_x10 = 30U - ((uint32_t)sat255 * 15U) / 255U;
    uint32_t v_cap = (max_sum * 10U) / ((uint32_t)active_leds * sum_per_v_x10);
    if (v_cap < 10U) {
        v_cap = 10U;
    }
    return (uint8_t)MIN((uint32_t)user_v, v_cap);
}

static uint8_t srgb_budget_peak_v_locked(uint8_t eff_brt, uint8_t sat255, int active_leds) {
    return srgb_budget_peak_v_for_ma(eff_brt, sat255, active_leds, current_max_ma_locked());
}

/* Fast integer Euclidean distance on QMK physical coordinates */
static uint16_t isqrt32(uint32_t n) {
    uint32_t x = n;
    uint32_t y = (x + 1U) >> 1;
    while (y < x) {
        x = y;
        y = (x + n / x) >> 1;
    }
    return (uint16_t)x;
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
    static const uint16_t rip_spd[5] = {65, 88, 112, 142, 175};
    static const uint16_t spl_spd[5] = {80, 110, 145, 185, 230};
    uint8_t sidx = CLAMP(rt.speed, SPEED_MIN, SPEED_MAX) - 1;
    int64_t dec = ripple_decay_scale_pct(rt.decay);
    if (rt.effect == SOFLE_RGB_EFF_SPLASH) {
        return (int64_t)((150U * 1000U) / spl_spd[sidx]) + 400;
    }
    if (rt.effect == SOFLE_RGB_EFF_RIPPLE) {
        uint32_t max_r = (rt.decay == DECAY_LONG) ? 54U : 44U;
        return (int64_t)((max_r * 1000U) / rip_spd[sidx]) + (720 * dec) / 100 + 120;
    }
    int64_t cell = ripple_onset_per_d10_ms(rt.speed);
    return (cell * 24) / 10 + (720 * dec) / 100 + 120;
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
        if (now < rt.flash_until_ms || now < rt.dev_ind_until_ms) {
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
    prefs.ambient_on = rt.ambient_on;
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
            rt.ambient_on = prefs.ambient_on;
            /* Always boot safe on battery boost (never leave high-drain boost stuck) */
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
 * QMK-Grade Organic Effect Renderers (50 FPS, Real Physical XY, CIE Gamma, Zero Flicker)
 * ============================================================================ */

/* Smooth Reactive Ripple (true Euclidean distance across keys + underglow, cosine wavefront) */
static void render_ripple_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    /* In ECO, pre-budget for ~6 concurrently glowing cells so rapid typing never causes brightness pumping */
    uint8_t peak_v = full_pwr ? pct_to_u8(eff_brt) : srgb_budget_peak_v_locked(eff_brt, sat, 6);
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    /* Wave expansion speed in physical XY units per second (65..175 units/s) */
    static const uint16_t spd_units_s[5] = {65, 88, 112, 142, 175};
    uint32_t wave_spd = spd_units_s[CLAMP(rt.speed, SPEED_MIN, SPEED_MAX) - 1];
    uint32_t max_r = (rt.decay == DECAY_LONG) ? 54U : 44U;
    int64_t max_age = (int64_t)((max_r * 1000U) / wave_spd) + (680 * dec_pct) / 100;

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        uint8_t lx = led_xy[i][0];
        uint8_t ly = led_xy[i][1];
        bool is_ug = (i < UNDERGLOW_LED_COUNT);
        uint32_t best_v = 0;
        uint8_t best_h = base_h;

        for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
            if (!rt.waves[w].active) {
                continue;
            }
            int64_t age = now - rt.waves[w].start_ms;
            if (age < 0 || age >= max_age) {
                rt.waves[w].active = false;
                continue;
            }
            int32_t dx = (int32_t)lx - (int32_t)rt.waves[w].x;
            int32_t dy = (int32_t)ly - (int32_t)rt.waves[w].y;
            uint32_t dist = isqrt32((uint32_t)(dx * dx + dy * dy));
            if (dist > max_r) {
                continue;
            }

            /* Wavefront arrival time & smooth cosine attack + quadratic tail decay */
            int64_t onset = (int64_t)((dist * 1000U) / wave_spd);
            int64_t attack = (dist == 0U) ? 25 : 90;
            int64_t decay = (((dist == 0U) ? 620 : 480) * dec_pct) / 100;
            if (age < onset || age >= onset + attack + decay) {
                continue;
            }
            uint32_t env;
            if (age < onset + attack) {
                uint32_t a = (uint32_t)(((age - onset) * 128LL) / attack);
                env = (uint32_t)(255U - qmk_cos8((uint8_t)MIN(a, 128U))); /* smooth 0..255 rise */
            } else {
                uint32_t rem = (uint32_t)(((onset + attack + decay - age) * 255LL) / decay);
                env = (rem * rem) / 255U; /* organic exponential-like tail */
            }
            /* Gentle spatial attenuation outward (100% at key -> 22% at edge) */
            uint32_t att = 255U - (dist * 195U) / max_r;
            uint32_t v = (env * att) / 255U;
            if (is_ug) {
                v = (v * (full_pwr ? 130U : 70U)) / 255U;
            }
            if (v > best_v) {
                best_v = v;
                best_h = (uint8_t)(base_h + (dist / 2U));
            }
        }
        if (best_v > 0U) {
            uint8_t gv = cie_gamma8((uint8_t)((best_v * peak_v) / 255U));
            if (gv > 0U) {
                pixels[i] = hsv_to_rgb_255(best_h, sat, gv);
            }
        }
    }
}

/* Smooth Reactive Cross (QMK solid_reactive_multicross with smooth attack & tail) */
static void render_cross_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t peak_v = full_pwr ? pct_to_u8(eff_brt) : srgb_budget_peak_v_locked(eff_brt, sat, 6);
    int64_t cell_ms = (ripple_onset_per_d10_ms(rt.speed) * 7) / 10;
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    int64_t max_age = reactive_max_age_locked();

    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 6; c++) {
            int8_t idx = key_rc_to_led[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            uint32_t best_v = 0;
            uint8_t best_h = base_h;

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
                int64_t attack = (dist == 0) ? 20 : 75;
                int64_t decay = (((dist == 0) ? 620 : 420) * dec_pct) / 100;
                if (age < onset || age >= onset + attack + decay) {
                    continue;
                }
                uint32_t env;
                if (age < onset + attack) {
                    env = (uint32_t)(((age - onset) * 255LL) / attack);
                } else {
                    uint32_t rem = (uint32_t)(((onset + attack + decay - age) * 255LL) / decay);
                    env = (rem * rem) / 255U;
                }
                uint32_t att = (dist == 0) ? 255U : (uint32_t)MAX(65, 195 - dist * 24);
                uint32_t v = (env * att) / 255U;
                if (v > best_v) {
                    best_v = v;
                    best_h = (uint8_t)(base_h + dist * 12);
                }
            }
            if (best_v > 0U) {
                uint8_t gv = cie_gamma8((uint8_t)((best_v * peak_v) / 255U));
                if (gv > 0U) {
                    pixels[idx] = hsv_to_rgb_255(best_h, sat, gv);
                }
            }
        }
    }
}

/* QMK Multisplash: full-board expanding cosine rainbow shockwave across true physical XY */
static void render_splash_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    /* No sparse ECO mask on SPL: every pressed key & full wave ring lights smoothly within ECO budget */
    uint8_t peak_v = full_pwr ? pct_to_u8(eff_brt) : srgb_budget_peak_v_locked(eff_brt, sat, 7);
    int64_t dec_pct = ripple_decay_scale_pct(rt.decay);
    static const uint16_t spd_units_s[5] = {80, 110, 145, 185, 230};
    uint32_t wave_spd = spd_units_s[CLAMP(rt.speed, SPEED_MIN, SPEED_MAX) - 1];
    uint32_t ring_w = (uint32_t)((26U * dec_pct) / 100U); /* smooth ring thickness in XY units */
    int64_t max_age = (int64_t)((150U * 1000U) / wave_spd) + 350;

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        uint8_t lx = led_xy[i][0];
        uint8_t ly = led_xy[i][1];
        uint32_t best_v = 0;
        uint8_t best_h = base_h;

        for (int w = 0; w < MAX_RIPPLE_WAVES; w++) {
            if (!rt.waves[w].active) {
                continue;
            }
            int64_t age = now - rt.waves[w].start_ms;
            if (age < 0 || age >= max_age) {
                rt.waves[w].active = false;
                continue;
            }
            int32_t dx = (int32_t)lx - (int32_t)rt.waves[w].x;
            int32_t dy = (int32_t)ly - (int32_t)rt.waves[w].y;
            uint32_t dist = isqrt32((uint32_t)(dx * dx + dy * dy));
            uint32_t front = (uint32_t)((age * (int64_t)wave_spd) / 1000LL);
            uint32_t delta = (front > dist) ? (front - dist) : (dist - front);
            if (delta >= ring_w) {
                continue;
            }
            /* Smooth raised-cosine bell ring (255 at wavefront -> 1 at edge, zero harsh edges) */
            uint8_t ang = (uint8_t)((delta * 128U) / ring_w);
            uint32_t bell = qmk_cos8(ang);
            /* Gentle fade as ring leaves board */
            uint32_t fade = (front < 130U) ? (255U - (front * 140U) / 130U) : 115U;
            uint32_t v = (bell * fade) / 255U;
            if (v > best_v) {
                best_v = v;
                best_h = (uint8_t)(base_h + dist * 2U + (uint32_t)(age / 10));
            }
        }
        if (best_v > 0U) {
            uint8_t gv = cie_gamma8((uint8_t)((best_v * peak_v) / 255U));
            if (gv > 0U) {
                pixels[i] = hsv_to_rgb_255(best_h, sat, gv);
            }
        }
    }
}

/* QMK Cycle Left-Right: seamless horizontal rainbow flowing continuously across L + R + underglow */
static void render_rainbow_wave_locked(uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t phase8 = (uint8_t)(rt.phase16 >> 8);
    int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
    uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        if (!full_pwr && !led_allowed_in_eco(i)) {
            continue;
        }
        /* Continuous 0..255 spatial X across split keyboard + subtle organic diagonal slant */
        uint8_t gx = led_global_x(i);
        uint8_t h = (uint8_t)(base_h + gx + (led_xy[i][1] >> 2) - phase8);
        pixels[i] = hsv_to_rgb_255(h, sat, v);
    }
}

/* QMK Cycle Pinwheel: 360-degree rotating vortex using true physical polar angles (all 36 LEDs) */
static void render_pinwheel_locked(uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t phase8 = (uint8_t)(rt.phase16 >> 8);
    int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
    uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        if (!full_pwr && !led_allowed_in_eco(i)) {
            continue;
        }
        uint8_t ang = IS_CENTRAL_HALF ? led_ang[i] : (uint8_t)(128U - led_ang[i]);
        uint8_t h = (uint8_t)(base_h + ang + phase8);
        pixels[i] = hsv_to_rgb_255(h, sat, v);
    }
}

/* QMK Cycle Out-In (Beacon): smooth expanding concentric rings from real board center */
static void render_beacon_locked(uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t phase8 = (uint8_t)(rt.phase16 >> 8);
    int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
    uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        if (!full_pwr && !led_allowed_in_eco(i)) {
            continue;
        }
        uint8_t h = (uint8_t)(base_h + led_dist[i] * 3U - phase8);
        pixels[i] = hsv_to_rgb_255(h, sat, v);
    }
}

/* Organic Dual-Harmonic Aurora: crossing sin8/cos8 waves across physical L+R (Northern Lights) */
static void render_aurora_locked(uint8_t eff_brt, bool full_pwr, bool boot_qa) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t phase8 = (uint8_t)(rt.phase16 >> 8);
    int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
    uint32_t aur_ma = current_max_ma_locked();
    if (boot_qa && aur_ma > BOOT_QA_MAX_MA) {
        aur_ma = BOOT_QA_MAX_MA;
    } else if (!is_full_density_locked() && aur_ma < 28U) {
        /* Aurora mean brightness is ~62% of peak -> 28 mA peak averages ~17 mA (< 20 mA ECO!) */
        aur_ma = 28U;
    }
    uint8_t peak_v = srgb_budget_peak_v_for_ma(eff_brt, sat, active_n, aur_ma);

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        if (!full_pwr && !led_allowed_in_eco(i)) {
            continue;
        }
        uint8_t gx = led_global_x(i);
        uint8_t ly = led_xy[i][1];
        /* Two softly interfering harmonic ribbons across X and Y */
        uint8_t w1 = qmk_sin8((uint8_t)(gx * 2U - phase8));
        uint8_t w2 = qmk_cos8((uint8_t)(ly * 3U + (uint8_t)(phase8 >> 1)));
        uint32_t blend = ((uint32_t)w1 + (uint32_t)w2) >> 1; /* smooth 0..255 */

        /* Hue drifts smoothly across ~60 deg, brightness undulates 22%..100% with static spatial sub-stepping */
        uint8_t h = (uint8_t)(base_h + (blend * 44U) / 255U);
        uint32_t g_soft = (blend * 40U + ((blend * blend) / 255U) * 60U) / 100U;
        uint32_t env = 56U + (g_soft * 199U) / 255U; /* 22%..100% */
        struct led_rgb base = hsv_to_rgb_255(h, sat, peak_v);
        uint32_t sp = ((uint32_t)i * 11U) & 15U;
        pixels[i].r = (uint8_t)MIN(255U, (((uint32_t)base.r * 16U * env) / 255U + sp) >> 4);
        pixels[i].g = (uint8_t)MIN(255U, (((uint32_t)base.g * 16U * env) / 255U + sp) >> 4);
        pixels[i].b = (uint8_t)MIN(255U, (((uint32_t)base.b * 16U * env) / 255U + sp) >> 4);
    }
}

/* QMK Cycle Spiral: true physical Archimedean rainbow spiral (replaces raw index swirl) */
static void render_spiral_locked(uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    uint8_t phase8 = (uint8_t)(rt.phase16 >> 8);
    int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
    uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);

    for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
        if (!full_pwr && !led_allowed_in_eco(i)) {
            continue;
        }
        uint8_t ang = IS_CENTRAL_HALF ? led_ang[i] : (uint8_t)(128U - led_ang[i]);
        uint8_t h = (uint8_t)(base_h + led_dist[i] * 2U - ang - phase8);
        pixels[i] = hsv_to_rgb_255(h, sat, v);
    }
}

/* QMK Digital Rain: authentic stateful Matrix drops with smooth phosphor decay */
static void render_digital_rain_locked(uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    /* In ECO, pre-budget for ~5 concurrent rain cells so overlapping drops never cause brightness pumping */
    uint8_t peak_v = full_pwr ? pct_to_u8(eff_brt) : srgb_budget_peak_v_locked(eff_brt, sat, 5);
    /* Smooth exponential-like phosphor decay every 20ms frame (scales gently with speed) */
    uint8_t decay_step = (uint8_t)(5U + rt.speed * 2U);

    for (int c = 0; c < 6; c++) {
        /* Decay existing column trails smoothly */
        for (int r = 0; r < 5; r++) {
            if (rt.rain_glow[r][c] > decay_step) {
                rt.rain_glow[r][c] -= decay_step;
            } else {
                rt.rain_glow[r][c] = 0;
            }
        }

        if (!full_pwr && (c % 2) != 0) {
            continue;
        }

        if (rt.rain[c].wait > 0) {
            rt.rain[c].wait--;
        } else {
            uint16_t step = (uint16_t)((rt.rain[c].spd * (rt.speed + 2U)) / 4U);
            rt.rain[c].pos256 += step;
            int row = (int)(rt.rain[c].pos256 >> 8);
            if (row >= 0 && row < 5) {
                rt.rain_glow[row][c] = 255U;
            }
            if (row >= 6) {
                uint32_t rnd = srgb_rand_next();
                rt.rain[c].pos256 = 0;
                rt.rain[c].spd = (uint8_t)(12U + (rnd % 15U));
                rt.rain[c].wait = (uint8_t)(4U + ((rnd >> 8) % 24U));
            }
        }

        for (int r = 0; r < 5; r++) {
            int8_t idx = key_rc_to_led[r][c];
            uint8_t glow = rt.rain_glow[r][c];
            if (idx < 0 || idx >= STRIP_NUM_PIXELS || glow == 0U) {
                continue;
            }
            uint32_t g_soft = ((uint32_t)glow * 40U + (((uint32_t)glow * glow) / 255U) * 60U) / 100U;
            uint8_t gv = (uint8_t)((g_soft * peak_v + 127U) / 255U);
            if (gv == 0U) {
                continue;
            }
            /* Crisp bright phosphor head smoothly desaturates toward white at peak */
            uint8_t cell_sat = (glow > 210U) ? (uint8_t)((sat * (255U - (glow - 210U) * 3U)) / 255U) : sat;
            pixels[idx] = hsv_to_rgb_255(base_h, cell_sat, gv);
        }
    }
}

/* Starlight Twinkle: silky sin8 fireflies blooming gently with subtle warm-white peak */
static void render_starlight_locked(int64_t now, uint8_t eff_brt, bool full_pwr) {
    uint8_t base_h = deg_to_h8(rt.hue);
    uint8_t sat = pct_to_u8(rt.saturation);
    /* In ECO, pre-budget for ~4 concurrent fireflies so new stars never dim neighboring stars */
    uint8_t peak_v = full_pwr ? pct_to_u8(eff_brt) : srgb_budget_peak_v_locked(eff_brt, sat, 4);
    int max_slots = full_pwr ? MAX_STAR_SLOTS : 6;
    uint16_t base_life = (uint16_t)(3000 - rt.speed * 380);

    for (int i = 0; i < max_slots; i++) {
        if (!rt.stars[i].active) {
            if ((srgb_rand_next() % 14U) == 0U) {
                uint32_t rnd = srgb_rand_next();
                uint8_t cand = (uint8_t)(UNDERGLOW_LED_COUNT +
                                         (rnd % (STRIP_NUM_PIXELS - UNDERGLOW_LED_COUNT)));
                rt.stars[i].active = true;
                rt.stars[i].led_idx = cand;
                rt.stars[i].hue_delta = (int8_t)((int)((rnd >> 8) % 37U) - 18);
                rt.stars[i].start_ms = now;
                rt.stars[i].life_ms = (uint16_t)(base_life + ((rnd >> 16) % 900U));
            }
            continue;
        }

        int64_t age = now - rt.stars[i].start_ms;
        if (age < 0 || age >= rt.stars[i].life_ms) {
            rt.stars[i].active = false;
            continue;
        }

        /* Exact smooth raised-cosine bell (0 -> 255 -> 0) + soft gamma (~1.5) for smooth dark fade */
        uint8_t ph = (uint8_t)(((uint64_t)age * 255ULL) / rt.stars[i].life_ms);
        uint32_t bell = (uint32_t)(255U - qmk_cos8(ph));
        uint32_t g_soft = (bell * 40U + ((bell * bell) / 255U) * 60U) / 100U;
        uint8_t gv = (uint8_t)((g_soft * peak_v + 127U) / 255U);
        if (gv > 0U && rt.stars[i].led_idx < STRIP_NUM_PIXELS) {
            uint8_t h = (uint8_t)(base_h + rt.stars[i].hue_delta);
            uint8_t star_sat = (bell > 200U) ? (uint8_t)((sat * 82U) / 100U) : sat;
            pixels[rt.stars[i].led_idx] = hsv_to_rgb_255(h, star_sat, gv);
        }
    }
}

/* ============================================================================
 * Main Render Pipeline (50 FPS, Time-Driven, Zero-Flicker Deterministic Limiter)
 * ============================================================================ */
static void srgb_render_work_fn(struct k_work *work) {
    if (!led_strip || !device_is_ready(led_strip)) {
        return;
    }

    memset(pixels, 0, sizeof(pixels));

    k_mutex_lock(&srgb_lock, K_FOREVER);

    if (!rt.awake) {
        rt.last_est_ma = 0;
        rt.last_render_ms = 0;
        k_timer_stop(&srgb_timer);
        k_mutex_unlock(&srgb_lock);
        led_strip_update_rgb(led_strip, pixels, STRIP_NUM_PIXELS);
        return;
    }

    int64_t now = k_uptime_get();
    /* Smooth elapsed-time delta (jitter-free animation phase regardless of BLE/OLED scheduling) */
    uint32_t dt_ms = (rt.last_render_ms > 0 && now > rt.last_render_ms)
                         ? (uint32_t)MIN(now - rt.last_render_ms, 100LL)
                         : TICK_PERIOD_MS;
    rt.last_render_ms = now;

    /* QMK-authentic gentle speed table (phase16 units per second; 65536 = 1 full 360°/breath cycle):
     * Speed 1: ~14.5s/cycle | Speed 2: ~9.5s | Speed 3 (default): ~6.0s | Speed 4: ~4.0s | Speed 5: ~2.6s */
    static const uint16_t phase_per_sec[5] = {4500, 6900, 10900, 16400, 25000};
    uint32_t p_rate = phase_per_sec[CLAMP(rt.speed, SPEED_MIN, SPEED_MAX) - 1];
    if (rt.effect == SOFLE_RGB_EFF_BREATHE) {
        /* Natural QMK-like breathing rhythm (~5.0s full cycle at Speed 3) */
        p_rate = (p_rate * 120U) / 100U;
    }
    rt.phase16 = (uint16_t)(rt.phase16 + ((p_rate * dt_ms) / 1000U));

    /* 30s gentle low-brightness all-36-LED boot QA window (exits early if user adjusts RGB) */
    bool boot_qa = (!rt.boot_qa_done) && (now < BOOT_ALL_LED_TEST_MS);
    bool full_pwr = is_full_density_locked() || boot_qa;

    /* Step 1: Ambient RGB Layer */
    if (rt.ambient_on) {
        uint8_t eff_brt = MIN(rt.brightness, current_brt_cap_locked());
        if (boot_qa) {
            eff_brt = MIN(eff_brt, BOOT_QA_BRT_CAP);
        }

        switch (rt.effect) {
        case SOFLE_RGB_EFF_RIPPLE:
            render_ripple_locked(now, eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_CROSS:
            render_cross_locked(now, eff_brt, full_pwr);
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
            render_aurora_locked(eff_brt, full_pwr, boot_qa);
            break;
        case SOFLE_RGB_EFF_SWIRL:
            render_spiral_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_RAIN:
            render_digital_rain_locked(eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_STAR:
            render_starlight_locked(now, eff_brt, full_pwr);
            break;
        case SOFLE_RGB_EFF_BREATHE: {
            /* Ultra-smooth zero-flicker QMK breathing:
             * 1) 16-bit interpolated raised-cosine + blended ~1.5 perceptual gamma (no flat low-end)
             * 2) Average-power-matched ECO crest (36 mA brief crest -> ~15 mA avg < 20 mA ECO!)
             * 3) Pure STATIC spatial sub-stepping ((i * 11) & 15, NEVER changes in time):
             *    100% monotonic per LED (0 Hz flicker) yet 16x finer global brightness smoothness! */
            uint8_t h8 = deg_to_h8(rt.hue);
            uint8_t sat = pct_to_u8(rt.saturation);
            int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
            uint32_t breath_ma = current_max_ma_locked();
            if (boot_qa && breath_ma > BOOT_QA_MAX_MA) {
                breath_ma = BOOT_QA_MAX_MA;
            } else if (!is_full_density_locked() && breath_ma < 36U) {
                /* Brief crest allowance: breathing duty factor ~42% -> average ~15 mA (< 20 mA ECO) */
                breath_ma = 36U;
            }
            uint8_t peak_v = srgb_budget_peak_v_for_ma(eff_brt, sat, active_n, breath_ma);
            struct led_rgb base = hsv_to_rgb_255(h8, sat, peak_v);

            uint32_t w16 = qmk_raised_cos16(rt.phase16);
            /* Blended gamma ~1.5 (40% linear + 60% quadratic) keeps low-end fluid & organic */
            uint32_t g16 = (w16 * 40U + ((w16 * w16) / 65535U) * 60U) / 100U;
            /* Gentle ~3% floor so LEDs don't dead-stop at 0 */
            uint32_t lvl16 = 1966U + (g16 * (65535U - 1966U)) / 65535U;

            /* 1/16th-unit fractional RGB targets (0 .. peak * 16) */
            uint32_t r16 = ((uint32_t)base.r * 16U * lvl16) / 65535U;
            uint32_t g16_ch = ((uint32_t)base.g * 16U * lvl16) / 65535U;
            uint32_t b16 = ((uint32_t)base.b * 16U * lvl16) / 65535U;

            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                if (full_pwr || led_allowed_in_eco(i)) {
                    /* Time-invariant golden-ratio spatial threshold (0..15): ZERO temporal flicker! */
                    uint32_t sp = ((uint32_t)i * 11U) & 15U;
                    pixels[i].r = (uint8_t)MIN(255U, (r16 + sp) >> 4);
                    pixels[i].g = (uint8_t)MIN(255U, (g16_ch + sp) >> 4);
                    pixels[i].b = (uint8_t)MIN(255U, (b16 + sp) >> 4);
                }
            }
            break;
        }
        case SOFLE_RGB_EFF_SOLID: {
            uint8_t h8 = deg_to_h8(rt.hue);
            uint8_t sat = pct_to_u8(rt.saturation);
            int active_n = full_pwr ? STRIP_NUM_PIXELS : 14;
            uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);
            struct led_rgb c = hsv_to_rgb_255(h8, sat, v);
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                if (full_pwr || led_allowed_in_eco(i)) {
                    pixels[i] = c;
                }
            }
            break;
        }
        case SOFLE_RGB_EFF_UNDERGLOW: {
            uint8_t h8 = deg_to_h8(rt.hue);
            uint8_t sat = pct_to_u8(rt.saturation);
            int limit = MIN(UNDERGLOW_LED_COUNT, STRIP_NUM_PIXELS);
            int active_n = full_pwr ? limit : ((limit + 1) / 2);
            uint8_t v = srgb_budget_peak_v_locked(eff_brt, sat, active_n);
            struct led_rgb c = hsv_to_rgb_255(h8, sat, v);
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

        /* 3-tier hardware safety current limiter (pure deterministic rounding, ZERO temporal flicker!) */
        uint32_t sum_rgb = 0;
        for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
            sum_rgb += (uint32_t)pixels[i].r + pixels[i].g + pixels[i].b;
        }

        uint32_t max_ma = current_max_ma_locked();
        if (boot_qa && max_ma > BOOT_QA_MAX_MA) {
            max_ma = BOOT_QA_MAX_MA;
        } else if (rt.effect == SOFLE_RGB_EFF_BREATHE && !is_full_density_locked() && max_ma < 36U) {
            max_ma = 36U;
        } else if (rt.effect == SOFLE_RGB_EFF_AURORA && !is_full_density_locked() && max_ma < 28U) {
            max_ma = 28U;
        }
        uint32_t max_sum = (max_ma * 765U) / 50U;

        if (sum_rgb > max_sum && sum_rgb > 0) {
            uint32_t half = sum_rgb >> 1;
            for (int i = 0; i < STRIP_NUM_PIXELS; i++) {
                pixels[i].r = (uint8_t)MIN(255U, ((uint32_t)pixels[i].r * max_sum + half) / sum_rgb);
                pixels[i].g = (uint8_t)MIN(255U, ((uint32_t)pixels[i].g * max_sum + half) / sum_rgb);
                pixels[i].b = (uint8_t)MIN(255U, ((uint32_t)pixels[i].b * max_sum + half) / sum_rgb);
            }
        }
    }

    /* Step 2: Independent Status Indicator Overlay (works even when ambient RGB is OFF) */
    if (rt.indicators_on) {
        bool caps_on = (rt.hid_indicators & HID_INDICATOR_CAPS_LOCK) != 0;
        bool num_on = (rt.hid_indicators & HID_INDICATOR_NUM_LOCK) != 0;

        if (caps_on) {
            /* Symmetric Caps Lock indicator on BOTH halves (adaptive gentle glow):
             * - RGB OFF / ECO: soft rose-red (~4.4 mA/half) — zero glare at night
             * - Bright USB+/BST! ambient: slightly lifted (~7.4 mA/half) to stand out clearly
             * - LED index 9: Left = CAPS key (SW18), Right = mirrored outer pinky key (')
             * - Underglow: D37 (inner status) + D33 & D36 (outer pinky underglow below CAPS / ') */
            bool bright_ambient = rt.ambient_on && is_full_density_locked() && (rt.brightness >= 50);
            struct led_rgb caps_key_c = bright_ambient ? (struct led_rgb){.r = 28, .g = 3, .b = 5}
                                                       : (struct led_rgb){.r = 18, .g = 2, .b = 3};
            struct led_rgb caps_ug_c = bright_ambient ? (struct led_rgb){.r = 20, .g = 2, .b = 4}
                                                      : (struct led_rgb){.r = 12, .g = 1, .b = 2};
            if (CAPS_LED_IDX < STRIP_NUM_PIXELS) {
                pixels[CAPS_LED_IDX] = caps_key_c;
            }
            if (STATUS_LED_IDX < STRIP_NUM_PIXELS) {
                pixels[STATUS_LED_IDX] = caps_ug_c;
            }
            if (1 < STRIP_NUM_PIXELS) {
                pixels[1] = caps_ug_c; /* D33 outer-top underglow */
            }
            if (6 < STRIP_NUM_PIXELS) {
                pixels[6] = caps_ug_c; /* D36 outer-bot underglow */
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

#if IS_CENTRAL_HALF
        /* Device / Bluetooth Profile Pairing Status Overlay on Top Row (ESC + Keys 1..5 + D37) */
        if (now < rt.dev_ind_until_ms) {
            static const uint8_t top_row_leds[6] = {11, 12, 21, 22, 31, 32}; /* ESC, 1..5 */
            /* Gently dim top row backdrop so the active device slot pops clearly */
            for (int i = 0; i < 6; i++) {
                if (top_row_leds[i] < STRIP_NUM_PIXELS) {
                    pixels[top_row_leds[i]] = (struct led_rgb){.r = 2, .g = 2, .b = 3};
                }
            }
            uint8_t target_idx = (rt.dev_ind_mode == 0)
                                     ? top_row_leds[0] /* ESC = USB */
                                     : top_row_leds[1 + (rt.dev_ind_slot % 5)]; /* Keys 1..5 = BT1..5 */
            struct led_rgb ind_c = {0, 0, 0};
            if (rt.dev_ind_mode == 0) {
                /* USB output: solid warm white */
                ind_c = (struct led_rgb){.r = 38, .g = 34, .b = 24};
            } else if (rt.dev_ind_mode == 1) {
                /* BT Connected: solid emerald green */
                ind_c = (struct led_rgb){.r = 0, .g = 44, .b = 12};
            } else if (rt.dev_ind_mode == 2) {
                /* BT Bonded (reconnecting): slow ice-blue blink */
                if (((now / 350) % 2) == 0) {
                    ind_c = (struct led_rgb){.r = 0, .g = 18, .b = 46};
                }
            } else {
                /* BT Open / Advertising (waiting to pair): fast cyan <-> magenta blink */
                ind_c = (((now / 150) % 2) == 0)
                            ? (struct led_rgb){.r = 0, .g = 42, .b = 46}
                            : (struct led_rgb){.r = 42, .g = 0, .b = 36};
            }
            if (target_idx < STRIP_NUM_PIXELS) {
                pixels[target_idx] = ind_c;
            }
            if (STATUS_LED_IDX < STRIP_NUM_PIXELS) {
                pixels[STATUS_LED_IDX] = ind_c;
            }
        }
#endif
    }

    /* Step 3: On-Demand Battery Gauge:
     *   - Top number row 1..5 (Left) + 6..0 (Right): 10-step color-gradient progress bar (10%/key)
     *   - Bottom 6 underglow LEDs (D31..D36): each half's own local battery level */
    if (now < rt.batt_bar_until_ms && STRIP_NUM_PIXELS >= UNDERGLOW_LED_COUNT) {
        static const struct led_rgb batt_grad[10] = {
            {.r = 34, .g = 2,  .b = 2},  /* 1 (10%): coral red */
            {.r = 34, .g = 8,  .b = 0},  /* 2 (20%): red-orange */
            {.r = 32, .g = 14, .b = 0},  /* 3 (30%): warm orange */
            {.r = 30, .g = 20, .b = 0},  /* 4 (40%): amber */
            {.r = 26, .g = 24, .b = 0},  /* 5 (50%): gold yellow */
            {.r = 18, .g = 28, .b = 0},  /* 6 (60%): lime */
            {.r = 10, .g = 30, .b = 2},  /* 7 (70%): yellow-green */
            {.r = 2,  .g = 32, .b = 4},  /* 8 (80%): bright green */
            {.r = 0,  .g = 32, .b = 8},  /* 9 (90%): emerald */
            {.r = 0,  .g = 32, .b = 14}, /* 0 (100%): jade mint */
        };
#if IS_CENTRAL_HALF
        /* Left half physical keys 1, 2, 3, 4, 5 (left -> right) */
        static const uint8_t num_leds[5] = {12, 21, 22, 31, 32};
        const uint8_t slot_base = 0;
#else
        /* Right half physical keys 6, 7, 8, 9, 0 (left -> right, mirrored PCB) */
        static const uint8_t num_leds[5] = {32, 31, 22, 21, 12};
        const uint8_t slot_base = 5;
#endif
        uint8_t bar_pct = rt.batt_bar_pct;
        uint8_t lit10 = (uint8_t)CLAMP((bar_pct + 5U) / 10U, 1U, 10U);
        bool crit_off = (bar_pct <= 10U) && (((now / 250) % 2) != 0);

        for (uint8_t i = 0; i < 5; i++) {
            uint8_t idx = num_leds[i];
            if (idx >= STRIP_NUM_PIXELS) {
                continue;
            }
            uint8_t slot = slot_base + i; /* 0..9 -> keys 1..0 */
            if (slot < lit10 && !(slot == 0 && crit_off)) {
                pixels[idx] = batt_grad[slot];
            } else {
                /* Subtle track dot on unlit number keys so 1..0 scale stays legible in the dark */
                pixels[idx] = (struct led_rgb){.r = 1, .g = 1, .b = 1};
            }
        }

        uint8_t lit6 = (uint8_t)((rt.battery_pct * 6U + 99U) / 100U);
        lit6 = CLAMP(lit6, 1, 6);

        struct led_rgb bar_c;
        if (rt.battery_pct > 60) {
            bar_c = (struct led_rgb){.r = 0, .g = 24, .b = 7};
        } else if (rt.battery_pct > 25) {
            bar_c = (struct led_rgb){.r = 24, .g = 15, .b = 0};
        } else {
            bar_c = (struct led_rgb){.r = 28, .g = 2, .b = 2};
        }

        for (int i = 1; i <= 6; i++) {
            pixels[i] = (i <= lit6) ? bar_c : (struct led_rgb){0, 0, 0};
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

bool sofle_split_is_connected(void) {
    bool c;
    k_mutex_lock(&srgb_lock, K_FOREVER);
    c = rt.split_connected;
    k_mutex_unlock(&srgb_lock);
    return c;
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
    bool connected = rt.split_connected;
    uint32_t packed = srgb_pack_state();
    k_mutex_unlock(&srgb_lock);

    if (!connected) {
        return;
    }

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

static void srgb_push_layer_fn(struct k_work *work) {
#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)
    k_mutex_lock(&srgb_lock, K_FOREVER);
    bool connected = rt.split_connected;
    uint8_t layer = rt.active_layer;
    k_mutex_unlock(&srgb_lock);

    if (!connected) {
        return;
    }

    struct zmk_behavior_binding binding = {
        .behavior_dev = DEVICE_DT_NAME(DT_DRV_INST(0)),
        .param1 = SRGB_SYNC_LAYER,
        .param2 = layer,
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
static K_WORK_DEFINE(srgb_push_layer_work, srgb_push_layer_fn);

static void srgb_queue_push_layer(void) {
    /* Submit to fast system workq so Right half layer indicator lights up with <15ms latency */
    k_work_submit(&srgb_push_layer_work);
}

static void srgb_push_wake_fn(struct k_work *work) {
#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)
    k_mutex_lock(&srgb_lock, K_FOREVER);
    bool connected = rt.split_connected;
    k_mutex_unlock(&srgb_lock);

    if (!connected) {
        return;
    }

    struct zmk_behavior_binding binding = {
        .behavior_dev = DEVICE_DT_NAME(DT_DRV_INST(0)),
        .param1 = SRGB_SYNC_WAKE,
        .param2 = 0,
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
static K_WORK_DEFINE(srgb_push_wake_work, srgb_push_wake_fn);

static void srgb_queue_push_wake(void) {
    /* Wake Peripheral from shallow sleep (IDLE) & sync idle countdown in <15ms */
    k_work_submit(&srgb_push_wake_work);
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
        srgb_queue_push_layer();
        sofle_oled_sync_peer();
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
    k_mutex_lock(&srgb_lock, K_FOREVER);
    rt.split_connected = true;
    rt.unified_usb_ok = is_unified_usb_locked();
    srgb_schedule_locked();
    k_mutex_unlock(&srgb_lock);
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
    k_mutex_lock(&srgb_lock, K_FOREVER);
    rt.split_connected = false;
    k_mutex_unlock(&srgb_lock);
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
        bool push_wake = false;
        int64_t now = k_uptime_get();
        if (pos->state && rt.awake && rt.ambient_on && is_reactive_effect(rt.effect)) {
            int8_t r, c;
            if (pos_to_local_rc(pos->position, &r, &c)) {
                struct ripple_wave *slot = &rt.waves[rt.wave_cursor];
                rt.wave_cursor = (rt.wave_cursor + 1) % MAX_RIPPLE_WAVES;
                slot->active = true;
                slot->r = r;
                slot->c = c;
                int8_t key_led = key_rc_to_led[r][c];
                if (key_led >= 0 && key_led < STRIP_NUM_PIXELS) {
                    slot->x = led_xy[key_led][0];
                    slot->y = led_xy[key_led][1];
                } else {
                    slot->x = 105;
                    slot->y = 48;
                }
                slot->start_ms = now;
                srgb_schedule_locked();
            }
        }
#if IS_CENTRAL_HALF && IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
        /* Keep Peripheral awake & sync its 5-min idle countdown while typing on Central (max once/45s) */
        if (pos->state && rt.split_connected && (now - rt.last_wake_sync_ms) >= 45000) {
            rt.last_wake_sync_ms = now;
            push_wake = true;
        }
#endif
        k_mutex_unlock(&srgb_lock);
#if IS_CENTRAL_HALF && IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
        if (push_wake) {
            srgb_queue_push_wake();
        }
#else
        ARG_UNUSED(push_wake);
#endif
        return 0;
    }

    const struct zmk_activity_state_changed *act = as_zmk_activity_state_changed(eh);
    if (act) {
        bool was_awake = rt.awake;
        rt.awake = (act->state == ZMK_ACTIVITY_ACTIVE);
        bool woke_up = (!was_awake && rt.awake);
        if (woke_up) {
            rt.last_wake_sync_ms = k_uptime_get();
        }
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
#if IS_ENABLED(CONFIG_SETTINGS)
        if (!rt.awake && k_work_delayable_is_pending(&srgb_save_work)) {
            k_work_reschedule(&srgb_save_work, K_NO_WAIT);
        }
#endif
#if IS_CENTRAL_HALF && IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
        if (woke_up) {
            srgb_queue_push_wake();
        }
#else
        ARG_UNUSED(woke_up);
#endif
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
        rt.split_connected = pstat->connected;
        if (!pstat->connected) {
            rt.unified_usb_ok = false;
            rt.active_layer = 0;
        }
        srgb_schedule_locked();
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
    const struct zmk_peripheral_battery_state_changed *pbatt =
        as_zmk_peripheral_battery_state_changed(eh);
    if (pbatt) {
        rt.peer_battery_pct = pbatt->state_of_charge;
        rt.peer_battery_valid = true;
        k_mutex_unlock(&srgb_lock);
        return 0;
    }

    const struct zmk_layer_state_changed *layer = as_zmk_layer_state_changed(eh);
    if (layer) {
        uint8_t new_layer = zmk_keymap_highest_layer_active();
        bool changed = (new_layer != rt.active_layer);
        rt.active_layer = new_layer;
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
        if (changed) {
            srgb_queue_push_layer();
        }
#else
        ARG_UNUSED(changed);
#endif
        return 0;
    }

    const struct zmk_endpoint_changed *ep = as_zmk_endpoint_changed(eh);
    const struct zmk_ble_active_profile_changed *ble = as_zmk_ble_active_profile_changed(eh);
    if (ep || ble) {
        struct zmk_endpoint_instance inst = zmk_endpoint_get_selected();
        uint8_t slot = (uint8_t)zmk_ble_active_profile_index();
        rt.dev_ind_slot = slot % 5;
        if (inst.transport == ZMK_TRANSPORT_USB) {
            rt.dev_ind_mode = 0; /* USB: warm white on ESC + D37 */
            rt.flash_color = (struct led_rgb){.r = 28, .g = 26, .b = 20};
        } else if (zmk_ble_active_profile_is_connected()) {
            rt.dev_ind_mode = 1; /* BT Connected: emerald green on Key 1..5 */
            rt.flash_color = (struct led_rgb){.r = 0, .g = 32, .b = 10};
        } else if (zmk_ble_active_profile_is_open()) {
            rt.dev_ind_mode = 3; /* BT Open / Pairing: fast cyan-magenta blink on Key 1..5 */
            rt.flash_color = (struct led_rgb){.r = 0, .g = 30, .b = 34};
        } else {
            rt.dev_ind_mode = 2; /* BT Bonded / Reconnecting: slow blue blink on Key 1..5 */
            rt.flash_color = (struct led_rgb){.r = 0, .g = 14, .b = 34};
        }
        int64_t now = k_uptime_get();
        rt.dev_ind_until_ms = now + DEV_IND_DURATION_MS;
        rt.flash_until_ms = now + FLASH_DURATION_MS;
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
ZMK_SUBSCRIPTION(sofle_rgb_engine, zmk_peripheral_battery_state_changed);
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

static void srgb_apply_command_to(struct srgb_runtime *s, bool uni_usb, uint32_t cmd,
                                  char *toast1, size_t t1_sz, char *toast2, size_t t2_sz) {
    switch (cmd) {
    case SRGB_TOG:
        s->ambient_on = !s->ambient_on;
        if (toast1) {
            snprintf(toast1, t1_sz, "RGB");
            snprintf(toast2, t2_sz, "%s", s->ambient_on ? effect_short_name(s->effect) : "OFF");
        }
        break;
    case SRGB_ON:
        s->ambient_on = true;
        if (toast1) {
            snprintf(toast1, t1_sz, "RGB");
            snprintf(toast2, t2_sz, "%s", effect_short_name(s->effect));
        }
        break;
    case SRGB_OFF:
        s->ambient_on = false;
        if (toast1) {
            snprintf(toast1, t1_sz, "RGB");
            snprintf(toast2, t2_sz, "OFF");
        }
        break;
    case SRGB_EFF:
        s->effect = (s->effect + 1) % SOFLE_RGB_EFF_COUNT;
        s->ambient_on = true;
        if (toast1) {
            snprintf(toast1, t1_sz, "EFF");
            snprintf(toast2, t2_sz, "%s", effect_short_name(s->effect));
        }
        break;
    case SRGB_EFR:
        s->effect = (s->effect + SOFLE_RGB_EFF_COUNT - 1) % SOFLE_RGB_EFF_COUNT;
        s->ambient_on = true;
        if (toast1) {
            snprintf(toast1, t1_sz, "EFF");
            snprintf(toast2, t2_sz, "%s", effect_short_name(s->effect));
        }
        break;
    case SRGB_HUI:
        s->hue = (s->hue + HUE_STEP) % 360;
        if (toast1) {
            snprintf(toast1, t1_sz, "HUE");
            snprintf(toast2, t2_sz, "%u", s->hue);
        }
        break;
    case SRGB_HUD:
        s->hue = (s->hue + 360 - HUE_STEP) % 360;
        if (toast1) {
            snprintf(toast1, t1_sz, "HUE");
            snprintf(toast2, t2_sz, "%u", s->hue);
        }
        break;
    case SRGB_SAI:
        s->saturation = MIN(100, s->saturation + SAT_STEP);
        if (toast1) {
            snprintf(toast1, t1_sz, "SAT");
            snprintf(toast2, t2_sz, "%u%%", s->saturation);
        }
        break;
    case SRGB_SAD:
        s->saturation = (s->saturation >= SAT_STEP) ? (s->saturation - SAT_STEP) : 0;
        if (toast1) {
            snprintf(toast1, t1_sz, "SAT");
            snprintf(toast2, t2_sz, "%u%%", s->saturation);
        }
        break;
    case SRGB_BRI: {
        uint8_t cap = uni_usb ? 100
                              : (s->battery_boost ? CONFIG_SOFLE_RGB_BATTERY_BOOST_BRT_CAP
                                                  : CONFIG_SOFLE_RGB_BATTERY_BRT_CAP);
        s->brightness = MIN(cap, s->brightness + BRT_STEP);
        if (toast1) {
            snprintf(toast1, t1_sz, "BRT");
            snprintf(toast2, t2_sz, "%u%%", s->brightness);
        }
        break;
    }
    case SRGB_BRD:
        s->brightness = (s->brightness > BRT_MIN + BRT_STEP) ? (s->brightness - BRT_STEP) : BRT_MIN;
        if (toast1) {
            snprintf(toast1, t1_sz, "BRT");
            snprintf(toast2, t2_sz, "%u%%", s->brightness);
        }
        break;
    case SRGB_SPI:
        s->speed = MIN(SPEED_MAX, s->speed + 1);
        if (toast1) {
            snprintf(toast1, t1_sz, "SPD");
            snprintf(toast2, t2_sz, "LV %u", s->speed);
        }
        break;
    case SRGB_SPD:
        s->speed = (s->speed > SPEED_MIN) ? (s->speed - 1) : SPEED_MIN;
        if (toast1) {
            snprintf(toast1, t1_sz, "SPD");
            snprintf(toast2, t2_sz, "LV %u", s->speed);
        }
        break;
    case SRGB_DEC:
        s->decay = (s->decay + 1) % DECAY_COUNT;
        if (toast1) {
            snprintf(toast1, t1_sz, "DECAY");
            snprintf(toast2, t2_sz, "%s", decay_short_name(s->decay));
        }
        break;
    case SRGB_BOOST:
        s->battery_boost = !s->battery_boost;
        if (toast1) {
            snprintf(toast1, t1_sz, "LIMIT");
            snprintf(toast2, t2_sz, "%s", s->battery_boost ? "BST!" : "ECO");
        }
        break;
    case SRGB_IND:
        s->indicators_on = !s->indicators_on;
        if (toast1) {
            snprintf(toast1, t1_sz, "IND");
            snprintf(toast2, t2_sz, "%s", s->indicators_on ? "ON" : "OFF");
        }
        break;
    default:
        break;
    }
}

/* PURE read-only conversion (ZMK calls this on BOTH press AND release! Never mutate rt here!) */
static int srgb_convert_central_params(struct zmk_behavior_binding *binding,
                                       struct zmk_behavior_binding_event event) {
    ARG_UNUSED(event);
    if (binding->param1 == SRGB_SYNC_STATE || binding->param1 == SRGB_SYNC_LAYER ||
        binding->param1 == SRGB_SYNC_WAKE) {
        return 0;
    }

    if (binding->param1 == SRGB_BATT) {
        uint8_t local_pct = zmk_battery_state_of_charge();
        k_mutex_lock(&srgb_lock, K_FOREVER);
        uint8_t bar_pct = local_pct;
#if IS_CENTRAL_HALF
        if (rt.split_connected && rt.peer_battery_valid && rt.peer_battery_pct < bar_pct) {
            bar_pct = rt.peer_battery_pct;
        }
#endif
        k_mutex_unlock(&srgb_lock);
        binding->param2 = bar_pct;
        return 0;
    }

    k_mutex_lock(&srgb_lock, K_FOREVER);
    struct srgb_runtime tmp = rt;
    bool uni_usb = is_unified_usb_locked();
    srgb_apply_command_to(&tmp, uni_usb, binding->param1, NULL, 0, NULL, 0);
    uint32_t packed = srgb_pack_state_from(&tmp, uni_usb);
    k_mutex_unlock(&srgb_lock);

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

    if (binding->param1 == SRGB_SYNC_WAKE) {
        /* Unlock BEFORE invoking ZMK activity listener (raises zmk_activity_state_changed synchronously!) */
        k_mutex_unlock(&srgb_lock);
#if !IS_CENTRAL_HALF
        extern const struct zmk_listener zmk_listener_activity;
        zmk_listener_activity.callback(NULL);
        sofle_oled_note_peer_activity();
#endif
        return ZMK_BEHAVIOR_OPAQUE;
    }

    if (binding->param1 == SRGB_SYNC_LAYER) {
        rt.active_layer = (uint8_t)(binding->param2 & 0xFFU);
        srgb_schedule_locked();
        k_mutex_unlock(&srgb_lock);
        return ZMK_BEHAVIOR_OPAQUE;
    }

    if (binding->param1 == SRGB_BATT) {
        rt.battery_pct = zmk_battery_state_of_charge();
        rt.batt_bar_pct = (binding->param2 <= 100U) ? (uint8_t)binding->param2 : rt.battery_pct;
        rt.batt_bar_until_ms = k_uptime_get() + BATT_BAR_DURATION_MS;
        snprintf(t1, sizeof(t1), "BATT");
        snprintf(t2, sizeof(t2), "%u%%",
#if IS_CENTRAL_HALF
                 rt.batt_bar_pct
#else
                 rt.battery_pct
#endif
        );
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
        /* Persist actual user preference changes to Flash (excluding USB plug/unplug) */
        should_save = (prev_on != rt.ambient_on) || (prev_eff != rt.effect) ||
                      (prev_brt != rt.brightness) || (prev_sat != rt.saturation) ||
                      (prev_hue != rt.hue) || (prev_spd != rt.speed) ||
                      (prev_dec != rt.decay) || (prev_ind != rt.indicators_on);
        if (should_save || (prev_bst != rt.battery_boost)) {
            rt.boot_qa_done = true;
        }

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
        } else if (prev_hue != rt.hue) {
            snprintf(t1, sizeof(t1), "HUE");
            snprintf(t2, sizeof(t2), "%u", rt.hue);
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
        } else if (prev_ind != rt.indicators_on) {
            snprintf(t1, sizeof(t1), "IND");
            snprintf(t2, sizeof(t2), "%s", rt.indicators_on ? "ON" : "OFF");
        }
    } else {
        srgb_apply_command_to(&rt, is_unified_usb_locked(), binding->param1, t1, sizeof(t1), t2,
                              sizeof(t2));
        rt.boot_qa_done = true;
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
    rt.split_connected = (sofle_peer_conn != NULL);
#else
    rt.hid_indicators = 0;
#if IS_ENABLED(CONFIG_ZMK_SPLIT_BLE)
    rt.split_connected = zmk_split_bt_peripheral_is_connected();
#endif
#endif
    rt.awake = (zmk_activity_get_state() == ZMK_ACTIVITY_ACTIVE);
    srgb_schedule_locked();
    k_mutex_unlock(&srgb_lock);

    return 0;
}

SYS_INIT(srgb_sys_init, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);
