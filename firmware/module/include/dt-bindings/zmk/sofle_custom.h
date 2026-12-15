/*
 * Copyright (c) 2026 Sofle RGB v2.1 Improved
 * SPDX-License-Identifier: MIT
 */

#pragma once

/* Power-safe RGB commands (&sofle_rgb <cmd>) */
#define SRGB_TOG   0  /* Toggle ambient RGB on/off */
#define SRGB_ON    1  /* Force ambient RGB on */
#define SRGB_OFF   2  /* Force ambient RGB off */
#define SRGB_EFF   3  /* Next ambient effect (13 modes) */
#define SRGB_EFR   4  /* Previous ambient effect */
#define SRGB_HUI   5  /* Hue up (+10 deg fine step) */
#define SRGB_HUD   6  /* Hue down (-10 deg fine step) */
#define SRGB_BRI   7  /* Brightness up (+5% fine step) */
#define SRGB_BRD   8  /* Brightness down (-5% fine step) */
#define SRGB_IND   9  /* Toggle independent status indicators (Caps/Layer/BLE/Batt) */
#define SRGB_BATT  10 /* Show 6-LED underglow battery gauge bar for 2.2s */
#define SRGB_SPI   11 /* Effect speed up (1..5) */
#define SRGB_SPD   12 /* Effect speed down (1..5) */
#define SRGB_DEC   13 /* Cycle reactive afterglow decay (SHRT / MID / LONG) */
#define SRGB_SAI   14 /* Saturation up (+10% fine step, 0%=white, 100%=vivid) */
#define SRGB_SAD   15 /* Saturation down (-10% fine step) */
#define SRGB_BOOST 16 /* Toggle battery RGB full-power unlock (bypass 20mA/density cap) */

/* Internal absolute sync commands used across split halves */
#define SRGB_SYNC_STATE 17
#define SRGB_SYNC_LAYER 18
#define SRGB_SYNC_WAKE  19

/* OLED page switching commands (&sofle_oled <cmd>) */
#define OLED_NEXT     0 /* Cycle both halves to next page (keeps L/R complementary) */
#define OLED_PREV     1 /* Cycle both halves to previous page */
#define OLED_SET_PET  2 /* Jump to Page 1: Bongo Cat Pet */
#define OLED_SET_WPM  3 /* Jump to Page 2: WPM Waveform + Odometer */
#define OLED_SET_DASH 4 /* Jump to Page 3: Dashboard + Screensaver */
#define OLED_L_NEXT   5 /* Cycle ONLY Left (Central) OLED page */
#define OLED_R_NEXT   6 /* Cycle ONLY Right (Peripheral) OLED page */
#define OLED_SET_LUNA 7 /* Jump to Page 4: Luna Pixel Dog (Sit/Walk/Run/Bark) */
#define OLED_SET_MTRX 8  /* Jump to Page 5: Matrix Rain + Hex Odometer */
#define OLED_SET_RADR 9  /* Jump to Page 6: Doppler Weather Radar + Dynamic Sky */
#define OLED_SET_EYES 10 /* Jump to Page 7: Dual-Screen Linked Cyber Eyes (L+R) */
#define OLED_SET_WALK 11 /* Jump to Page 8: Cross-Screen Walking Pet (68px Stage) */

/* Internal split phase/state sync command (Central -> Peripheral) */
#define OLED_SYNC_LINK 12

/* Toggle automatic cycling across all 12 OLED effects (synced L+R) */
#define OLED_AUTO 13
#define OLED_SPI  14 /* Auto-cycle faster (shorter interval: 4h->1h->30m->15m->5m->1m) */
#define OLED_SPD  15 /* Auto-cycle slower (longer interval: 1m->5m->15m->30m->1h->4h) */
#define OLED_OS   16 /* Cycle active host device OS tag (MAC / WIN / IOS / LNX) */
#define OLED_SET_FISH 17 /* Jump to Page 9: Dual-Screen Split Aquarium */
#define OLED_SET_DUEL 18 /* Jump to Page 10: Cross-Screen Starfighter Laser Duel */
#define OLED_SET_WAVE 19 /* Jump to Page 11: Dual-Screen ECG & Energy Pulse Wave */
#define OLED_SET_STRM 20 /* Jump to Page 12: Dual-Screen Panoramic Weather Storm */
