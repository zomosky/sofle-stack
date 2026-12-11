#!/usr/bin/env python3
"""
1:1 Pixel-Accurate Preview Renderer for firmware/module/src/sofle_oled_screen.c (6 Pages)
Renders all 6 switchable modes (Bongo Pet, WPM Graph, Dashboard, Luna Dog,
Matrix Rain, Doppler Weather Radar) + key interaction states on 0.91" SSD1306.
"""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

VIRT_W = 32
VIRT_H = 128

G_SPACE = [0x00, 0x00, 0x00, 0x00, 0x00]
G_DIGITS = [
    [0x3E, 0x51, 0x49, 0x45, 0x3E],  # 0
    [0x00, 0x42, 0x7F, 0x40, 0x00],  # 1
    [0x42, 0x61, 0x51, 0x49, 0x46],  # 2
    [0x21, 0x41, 0x45, 0x4B, 0x31],  # 3
    [0x18, 0x14, 0x12, 0x7F, 0x10],  # 4
    [0x27, 0x45, 0x45, 0x45, 0x39],  # 5
    [0x3C, 0x4A, 0x49, 0x49, 0x30],  # 6
    [0x01, 0x71, 0x09, 0x05, 0x03],  # 7
    [0x36, 0x49, 0x49, 0x49, 0x36],  # 8
    [0x06, 0x49, 0x49, 0x29, 0x1E],  # 9
]
G_ALPHA = [
    [0x7E, 0x11, 0x11, 0x11, 0x7E],  # A
    [0x7F, 0x49, 0x49, 0x49, 0x36],  # B
    [0x3E, 0x41, 0x41, 0x41, 0x22],  # C
    [0x7F, 0x41, 0x41, 0x22, 0x1C],  # D
    [0x7F, 0x49, 0x49, 0x49, 0x41],  # E
    [0x7F, 0x09, 0x09, 0x09, 0x01],  # F
    [0x3E, 0x41, 0x49, 0x49, 0x7A],  # G
    [0x7F, 0x08, 0x08, 0x08, 0x7F],  # H
    [0x00, 0x41, 0x7F, 0x41, 0x00],  # I
    [0x20, 0x40, 0x41, 0x3F, 0x01],  # J
    [0x7F, 0x08, 0x14, 0x22, 0x41],  # K
    [0x7F, 0x40, 0x40, 0x40, 0x40],  # L
    [0x7F, 0x02, 0x0C, 0x02, 0x7F],  # M
    [0x7F, 0x04, 0x08, 0x10, 0x7F],  # N
    [0x3E, 0x41, 0x41, 0x41, 0x3E],  # O
    [0x7F, 0x09, 0x09, 0x09, 0x06],  # P
    [0x3E, 0x41, 0x51, 0x21, 0x5E],  # Q
    [0x7F, 0x09, 0x19, 0x29, 0x46],  # R
    [0x46, 0x49, 0x49, 0x49, 0x31],  # S
    [0x01, 0x01, 0x7F, 0x01, 0x01],  # T
    [0x3F, 0x40, 0x40, 0x40, 0x3F],  # U
    [0x1F, 0x20, 0x40, 0x20, 0x1F],  # V
    [0x3F, 0x40, 0x38, 0x40, 0x3F],  # W
    [0x63, 0x14, 0x08, 0x14, 0x63],  # X
    [0x07, 0x08, 0x70, 0x08, 0x07],  # Y
    [0x61, 0x51, 0x49, 0x45, 0x43],  # Z
]
G_SYM = {
    ":": [0x00, 0x36, 0x36, 0x00, 0x00],
    "%": [0x23, 0x13, 0x08, 0x64, 0x62],
    "-": [0x08, 0x08, 0x08, 0x08, 0x08],
    "+": [0x08, 0x08, 0x3E, 0x08, 0x08],
    ".": [0x00, 0x60, 0x60, 0x00, 0x00],
    "/": [0x20, 0x10, 0x08, 0x04, 0x02],
    "!": [0x00, 0x00, 0x5F, 0x00, 0x00],
    "?": [0x02, 0x01, 0x51, 0x09, 0x06],
    "<": [0x08, 0x14, 0x22, 0x41, 0x00],
    ">": [0x41, 0x22, 0x14, 0x08, 0x00],
}


def get_glyph(c: str):
    c = c.upper()
    if "0" <= c <= "9":
        return G_DIGITS[ord(c) - ord("0")]
    if "A" <= c <= "Z":
        return G_ALPHA[ord(c) - ord("A")]
    return G_SYM.get(c, G_SPACE)


class VFB:
    def __init__(self):
        self.buf = [[0] * VIRT_W for _ in range(VIRT_H)]

    def px(self, x, y, on=1):
        if 0 <= x < VIRT_W and 0 <= y < VIRT_H:
            self.buf[y][x] = 1 if on else 0

    def hline(self, x, y, w, on=1):
        for i in range(w):
            self.px(x + i, y, on)

    def vline(self, x, y, h, on=1):
        for i in range(h):
            self.px(x, y + i, on)

    def line(self, x0, y0, x1, y1, on=1):
        dx = abs(x1 - x0)
        sx = 1 if x0 < x1 else -1
        dy = -abs(y1 - y0)
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.px(x0, y0, on)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, r, on=1):
        x, y, err = r, 0, 1 - r
        while x >= y:
            for px, py in [
                (cx + x, cy + y), (cx + y, cy + x), (cx - y, cy + x), (cx - x, cy + y),
                (cx - x, cy - y), (cx - y, cy - x), (cx + y, cy - x), (cx + x, cy - y),
            ]:
                self.px(px, py, on)
            y += 1
            if err < 0:
                err += 2 * y + 1
            else:
                x -= 1
                err += 2 * (y - x + 1)

    def rect_fill(self, x, y, w, h, on=1):
        for j in range(h):
            for i in range(w):
                self.px(x + i, y + j, on)

    def rect_outline(self, x, y, w, h, on=1):
        self.hline(x, y, w, on)
        self.hline(x, y + h - 1, w, on)
        self.vline(x, y, h, on)
        self.vline(x + w - 1, y, h, on)

    def char(self, x, y, c, on=1):
        g = get_glyph(c)
        for col in range(5):
            bits = g[col]
            for row in range(7):
                if bits & (1 << row):
                    self.px(x + col, y + row, on)

    def text(self, x, y, s, on=1):
        cx = x
        for ch in s:
            self.char(cx, y, ch, on)
            cx += 6

    def text_center(self, y, s, on=1):
        w = len(s) * 6 - 1 if s else 0
        self.text((VIRT_W - w) // 2, y, s, on)

    def text_2x_center(self, y, s, on=1):
        w = len(s) * 11 - 1 if s else 0
        cx = (VIRT_W - w) // 2
        for ch in s:
            g = get_glyph(ch)
            for col in range(5):
                bits = g[col]
                for row in range(7):
                    if bits & (1 << row):
                        self.rect_fill(cx + col * 2, y + row * 2, 2, 2, on)
            cx += 11


def draw_bongo_cat(fb: VFB, ox: int, oy: int, state: int, frame: int):
    head_awake = [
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
    ]
    head_blink = [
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
    ]
    body_idle = [
        "..#....................#....",
        ".#......................#...",
        ".#..###............###..#...",
        ".#.#...#..........#...#.#...",
        "####...############...####..",
        "............................",
        "############################",
        "............................",
    ]
    body_left_tap = [
        "..#....................#....",
        ".#......................#...",
        ".#................###...#...",
        ".#..####.........#...#..#...",
        "##.#....##########...####...",
        "...#####....................",
        "############################",
        "...#...#....................",
    ]
    body_right_tap = [
        "..#....................#....",
        ".#......................#...",
        ".#..###.................#...",
        ".#.#...#.........####...#...",
        "####...##########....#.##...",
        "...................#####....",
        "############################",
        "...................#...#....",
    ]
    body_sleep = [
        "..#....................#....",
        ".#......................#...",
        ".#...####........####...#...",
        ".#..#....#......#....#..#...",
        "############################",
        "............................",
        "############################",
        "............................",
    ]
    head = head_blink if state == 3 else head_awake
    body = [body_idle, body_left_tap, body_right_tap, body_sleep][state]
    y_bob = -1 if state in (1, 2) else 0
    for r in range(10):
        for c in range(28):
            if head[r][c] == "#":
                fb.px(ox + c, oy + r + y_bob, 1)
    for r in range(8):
        for c in range(28):
            if body[r][c] == "#":
                fb.px(ox + c, oy + 10 + r, 1)
    if state == 3:
        z_phase = (frame // 4) % 4
        fb.text(ox + 18, oy - 7 - (z_phase % 2), "Z", 1)
        if z_phase >= 1:
            fb.px(ox + 24, oy - 9, 1)
            fb.px(ox + 25, oy - 9, 1)
            fb.px(ox + 24, oy - 8, 1)
            fb.px(ox + 24, oy - 7, 1)
            fb.px(ox + 25, oy - 7, 1)
    elif state == 1:
        fb.px(ox + 2, oy - 4, 1)
        fb.px(ox + 4, oy - 6, 1)
        fb.px(ox + 6, oy - 4, 1)
    elif state == 2:
        fb.vline(ox + 23, oy - 7, 5, 1)
        fb.px(ox + 24, oy - 7, 1)
        fb.px(ox + 25, oy - 6, 1)
        fb.rect_fill(ox + 21, oy - 3, 2, 2, 1)


def draw_luna_dog(fb: VFB, ox: int, oy: int, mode: int, frame: int):
    dog_sit = [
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
    ]
    dog_walk1 = [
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
    ]
    dog_run1 = [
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
    ]
    dog_bark = [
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
    ]
    spr = [dog_sit, dog_walk1, dog_run1, dog_bark][mode]
    for r in range(16):
        for c in range(28):
            if spr[r][c] == "#":
                fb.px(ox + c, oy + r, 1)
    gy = oy + 16
    fb.hline(1, gy, 30, 1)
    if mode in (1, 2):
        spd = 3 if mode == 2 else 1
        for i in range(4):
            gx = 30 - ((frame * spd + i * 8) % 29)
            fb.px(gx, gy + 2, 1)
    if mode == 3:
        fb.text(ox + 22, oy - 8, "!", 1)
        fb.px(ox + 26, oy + 2, 1)
        fb.px(ox + 27, oy + 4, 1)
        fb.px(ox + 26, oy + 6, 1)
    elif mode == 2:
        fb.px(ox + (frame % 3), oy + 12, 1)
        fb.px(ox + 2 + (frame % 2), oy + 14, 1)
    elif mode == 0:
        fb.px(ox + 4, oy + 7, 1)
        fb.px(ox + 3, oy + 6, 1)


def draw_batt_row(fb: VFB, y, prefix, pct, valid=True, charging=False):
    fb.char(1, y, prefix, 1)
    if not valid:
        fb.text(8, y, "--", 1)
        return
    s = "100" if pct >= 100 else f"{pct:2d}{'+' if charging else '%'}"
    fb.text(8, y, s, 1)
    fb.rect_outline(27, y, 4, 7, 1)
    fill = min(5, (pct * 5 + 50) // 100)
    if fill > 0:
        fb.rect_fill(28, y + 6 - fill, 2, fill, 1)


def draw_screen(
    *,
    is_central=True,
    page=0,
    transport="BT",
    bt_profile=1,
    batt_l=96,
    batt_r=92,
    usb=False,
    layer="BASE",
    caps=False,
    rgb_on=False,
    rgb_eff="UDG",
    rgb_ma=18,
    cat_state=1,
    luna_mode=2,
    wpm=78,
    peak=108,
    keys=4218,
    radar_weather="storm",
    eye_mood=0,
    eye_gaze=0,
    pet_world_x=24,
    pet_dir_left=False,
    pet_dash=False,
    toast=None,
    frame=15,
    sleep_frac=0.72,
    cycle_frac=0.58,
):
    fb = VFB()
    if is_central:
        fb.text(1, 1, "USB" if transport == "USB" else f"BT{bt_profile}", 1)
        fb.rect_fill(24, 2, 5, 5, 1)
        draw_batt_row(fb, 10, "L", batt_l, True, usb)
        draw_batt_row(fb, 19, "R", batt_r, True, False)
        if caps:
            fb.rect_fill(1, 28, 30, 9, 1)
            fb.text_center(29, "CAPS", 0)
        else:
            fb.rect_fill(1, 28, 25, 9, 1)
            fb.text(2, 29, layer, 0)
            if rgb_on:
                fb.rect_fill(28, 30, 3, 5, 1)
            else:
                fb.rect_outline(28, 30, 3, 5, 1)
    else:
        fb.text_center(1, "R-LNK", 1)
        draw_batt_row(fb, 11, "R", batt_r, True, usb)
        if caps:
            fb.rect_fill(1, 22, 30, 9, 1)
            fb.text_center(23, "CAPS", 0)
        else:
            fb.text_center(23, "RGB+" if rgb_on else "SOFLE", 1)

    for tx in range(1, 31, 6):
        fb.px(tx, 38, 1)
    fb.px(30, 38, 1)
    sleep_w = max(0, min(30, int(round(sleep_frac * 30))))
    if sleep_w > 0:
        fb.hline(1, 38, sleep_w, 1)

    if page == 0:
        draw_bongo_cat(fb, 2, 50, cat_state, frame)
        if is_central:
            fb.text_center(76, "WPM", 1)
            fb.text_2x_center(86, str(wpm), 1)
            fb.text_center(105, "ZZZ.." if cat_state == 3 else ("FAST!" if wpm >= 60 else "BONGO"), 1)
        else:
            fb.text_center(76, "TAPS", 1)
            fb.text_center(89, str(keys), 1)
            fb.text_center(105, "ZZZ.." if cat_state == 3 else "MEOW", 1)
    elif page == 1:
        fb.rect_outline(1, 42, 30, 34, 1)
        hist = [
            12, 18, 24, 35, 52, 68, 74, 62, 58, 71, 88, 95, 108, 92,
            84, 76, 65, 70, 82, 91, 86, 78, 72, 68, 75, 84, 80, 82,
        ]
        max_v = max(20, max(hist))
        for i, val in enumerate(hist):
            bar_h = min(30, (val * 30) // max_v)
            x = 2 + i
            if bar_h > 0:
                fb.px(x, 74 - bar_h, 1)
                for y in range(74 - bar_h + 1, 75):
                    if ((y + i) & 1) == 0 or y == 74:
                        fb.px(x, y, 1)
        fb.text(1, 79, f"W:{wpm:3d}", 1)
        fb.text(1, 89, f"P:{peak:3d}", 1)
        fb.hline(3, 98, 26, 1)
        fb.text_center(100, "KEYS", 1)
        fb.text_center(109, f"{keys:05d}", 1)
    elif page == 2:
        fb.text(1, 42, f"R:{rgb_eff if rgb_on else 'OFF'}", 1)
        fb.text(1, 51, f"{rgb_ma:2d}MA", 1)
        fb.text(1, 60, "USB+" if usb else "BAT!", 1)
        fb.text(1, 69, "01:24", 1)
        fb.rect_outline(1, 80, 30, 35, 1)
        star_y = [84, 90, 96, 102, 108, 112]
        star_spd = [1, 2, 1, 3, 2, 1]
        for i in range(6):
            fb.px(2 + (frame * star_spd[i] + i * 7) % 28, star_y[i], 1)
        bx_c = frame % 48
        bx = bx_c if bx_c < 24 else 48 - bx_c
        by_c = (frame * 2) % 56
        by = by_c if by_c < 28 else 56 - by_c
        fb.rect_fill(3 + bx, 82 + by, 3, 3, 1)
    elif page == 3:
        draw_luna_dog(fb, 2, 52, luna_mode, frame)
        mood_lbl = ["SIT", "WALK", "RUN!", "BARK!"]
        fb.text_center(76, "LUNA", 1)
        if luna_mode == 3:
            fb.rect_fill(0, 88, 32, 11, 1)
            fb.text_center(90, "WOOF!", 0)
        else:
            fb.text_2x_center(86, str(wpm), 1)
        fb.text_center(105, mood_lbl[luna_mode], 1)
    elif page == 4:
        fb.rect_outline(1, 41, 30, 61, 1)
        col_x = [3, 8, 13, 18, 23, 27]
        col_spd = [2, 3, 1, 2, 3, 2]
        col_len = [14, 18, 12, 16, 20, 13]
        col_off = [0, 17, 35, 9, 28, 46]
        for c in range(6):
            step = frame * col_spd[c] + col_off[c] + keys * (c + 1)
            head_y = 42 + (step % 76) - 10
            for t in range(col_len[c]):
                y = head_y - t * 2
                if y < 42 or y > 100:
                    continue
                if t == 0:
                    fb.rect_fill(col_x[c], y, 2, 2, 1)
                elif t < 4:
                    h = (y * 13 + c * 7 + frame) & 3
                    fb.px(col_x[c] + (h & 1), y, 1)
                    if h != 0:
                        fb.px(col_x[c] + ((h >> 1) & 1), y + 1, 1)
                else:
                    if ((y + frame + c) % 3) == 0:
                        fb.px(col_x[c] + ((y + c) & 1), y, 1)
        fb.text_center(105, f"{keys & 0xFFFF:04X}", 1)
    elif page == 5:
        sweep_dx = [0, 5, 9, 12, 13, 12, 9, 5, 0, -5, -9, -12, -13, -12, -9, -5]
        sweep_dy = [-13, -12, -9, -5, 0, 5, 9, 12, 13, 12, 9, 5, 0, -5, -9, -12]
        cx, cy = 16, 56
        fb.circle(cx, cy, 14, 1)
        for i in range(0, 16, 2):
            fb.px(cx + sweep_dx[i] // 2, cy + sweep_dy[i] // 2, 1)
        for d in range(-12, 13, 3):
            fb.px(cx + d, cy, 1)
            fb.px(cx, cy + d, 1)
        angle = (frame // 2) % 16
        fb.line(cx, cy, cx + sweep_dx[angle], cy + sweep_dy[angle], 1)
        echo_x = [-6, 5, 7, -4]
        echo_y = [-5, -6, 4, 7]
        echo_ang = [14, 2, 6, 10]
        for i in range(4):
            age = (angle + 16 - echo_ang[i]) % 16
            if age < 7:
                ex = cx + echo_x[i] + ((keys + i) % 3) - 1
                ey = cy + echo_y[i]
                fb.px(ex, ey, 1)
                if age < 3:
                    fb.px(ex + 1, ey, 1)
                    fb.px(ex, ey + 1, 1)
        if radar_weather == "clear":
            sx, sy = 16, 87
            fb.circle(sx, sy, 4, 1)
            fb.rect_fill(sx - 2, sy - 2, 5, 5, 1)
            fb.vline(sx, sy - 9, 3, 1)
            fb.vline(sx, sy + 7, 3, 1)
            fb.hline(sx - 9, sy, 3, 1)
            fb.hline(sx + 7, sy, 3, 1)
            fb.text_center(105, "CLEAR", 1)
        else:
            cloud = [
                "......####..........",
                "....########........",
                "...##########.###...",
                ".##################.",
                "####################",
                "####################",
                ".##################.",
                "....................",
            ]
            clx, cly = 6, 80
            for r in range(8):
                for c in range(20):
                    if cloud[r][c] == "#":
                        fb.px(clx + c, cly + r, 1)
            if radar_weather == "storm":
                fb.line(16, 88, 13, 93, 1)
                fb.hline(13, 93, 5, 1)
                fb.line(17, 93, 13, 100, 1)
                for i in range(4):
                    fb.vline(6 + i * 6, 89 + (frame * 2 + i * 3) % 10, 2, 1)
                fb.text_center(105, "STORM", 1)
            else:
                for i in range(3):
                    fb.vline(9 + i * 6, 89 + (frame + i * 4) % 9, 2, 1)
                fb.text_center(105, "CLOUD", 1)
    elif page == 6:
        # Page 7: Dual-Screen Linked Cyber Eyes (1:1 mirror of sofle_oled_screen.c)
        def draw_rounded_eye_fill(x, y, w, h, color):
            fb.rect_fill(x + 2, y, w - 4, h, color)
            fb.rect_fill(x + 1, y + 1, w - 2, h - 2, color)
            fb.rect_fill(x, y + 3, w, h - 6, color)

        is_left = is_central
        mood = eye_mood
        gaze = eye_gaze
        if mood == 4:
            for i in range(3):
                fb.hline(4, 72 + i, 24, 1)
            fb.rect_fill(3, 70, 3, 3, 1)
            fb.rect_fill(26, 70, 3, 3, 1)
            fb.rect_fill(6, 75, 20, 2, 1)
            z_bob = (frame // 4) % 5
            fb.text(18 if is_left else 6, 46 + z_bob, "Z", 1)
            fb.text(10 if is_left else 18, 56 - (z_bob // 2), "z", 1)
            fb.text_center(105, "ZZZ..", 1)
        elif mood == 1:
            fb.hline(7, 42, 18, 1)
            for t in range(4):
                fb.line(4, 74 + t, 15, 58 + t, 1)
                fb.line(16, 58 + t, 27, 74 + t, 1)
            for i in range(3):
                bx = 6 + i * 7
                fb.line(bx, 86, bx + 2, 83, 1)
            fb.text_center(105, "HAPPY", 1)
        elif mood == 5 and is_left:
            fb.hline(6, 44, 18, 1)
            for t in range(3):
                fb.line(6, 58 + t, 24, 68 + t, 1)
                fb.line(24, 70 + t, 6, 80 + t, 1)
            fb.text_center(105, "WINK!", 1)
        else:
            draw_rounded_eye_fill(2, 50, 28, 42, 1)
            dx, dy = 0, 0
            if mood == 2:
                dx = 4 if is_left else -4
                dy = 2
            elif mood == 5 and not is_left:
                dx = -4
            else:
                if gaze == 1:
                    dx = -5
                elif gaze == 2:
                    dx = 5
                elif gaze == 3:
                    dy = -6
                elif gaze == 4:
                    dy = 6
                elif gaze == 5:
                    dx = 5 if is_left else -5
            px, py = 10 + dx, 62 + dy
            draw_rounded_eye_fill(px, py, 12, 18, 0)
            if mood == 3:
                cx, cy = px + 6, py + 9
                arm = 5
                fb.hline(cx - arm, cy, arm * 2 + 1, 1)
                fb.vline(cx, cy - arm, arm * 2 + 1, 1)
                fb.rect_fill(cx - 1, cy - 1, 3, 3, 1)
                fb.px(4, 43, 1)
                fb.px(27, 43, 1)
                fb.px(27 if is_left else 4, 96, 1)
            else:
                fb.rect_fill(px + 2, py + 3, 3, 3, 1)
                fb.rect_fill(px + 8, py + 12, 2, 2, 1)
            if mood == 2:
                for x in range(2, 30):
                    cut_y = 49 + (x * 11) // 28 if is_left else 49 + ((29 - x) * 11) // 28
                    for y in range(49, cut_y + 1):
                        fb.px(x, y, 0)
                for t in range(2):
                    if is_left:
                        fb.line(3, 42 + t, 28, 52 + t, 1)
                    else:
                        fb.line(28, 42 + t, 3, 52 + t, 1)
                fb.text_center(105, "CAPS!", 1)
            else:
                fb.hline(6, 44, 20, 1)
                fb.px(5, 45, 1)
                fb.px(26, 45, 1)
                lbl = (
                    "HYPED" if mood == 3 else
                    "WINK!" if mood == 5 else
                    "<- L" if gaze == 1 else
                    "R ->" if gaze == 2 else
                    "PEEK!" if gaze == 5 else
                    ("EYE-L" if is_left else "EYE-R")
                )
                fb.text_center(105, lbl, 1)
    elif page == 7:
        # Page 8: Cross-Screen Walking Pet (1:1 mirror of sofle_oled_screen.c)
        is_left = is_central
        view_x0 = 0 if is_left else 36

        def draw_sprite_world(spr, wx, y0, flip_x=False):
            h, w = len(spr), len(spr[0])
            for r in range(h):
                for c in range(w):
                    sc = (w - 1 - c) if flip_x else c
                    if spr[r][sc] == "#":
                        sx = (wx + c) - view_x0
                        if 0 <= sx < VIRT_W:
                            fb.px(sx, y0 + r, 1)

        mini_cloud = [
            "...####.....",
            ".########...",
            "###########.",
            ".#########..",
            "............",
        ]
        c1_wx = ((frame // 3) % 84) - 12
        c2_wx = ((c1_wx + 42 + 12) % 84) - 12
        draw_sprite_world(mini_cloud, c1_wx, 43)
        draw_sprite_world(mini_cloud, c2_wx, 52)
        fb.px(5 if is_left else 26, 42, 1)
        fb.hline(0, 92, 32, 1)
        for g in range(3, 30, 9):
            fb.px(g, 91, 1)
            fb.px(g + 1, 90, 1)

        cat_walk1 = [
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
        ]
        px = pet_world_x
        pet_visible = (px + 18 > view_x0) and (px < view_x0 + VIRT_W)
        if pet_visible:
            draw_sprite_world(cat_walk1, px, 78, pet_dir_left)
            if pet_dash:
                trail_wx = (px + 19) if pet_dir_left else (px - 5)
                for l in range(3):
                    sx = trail_wx - view_x0
                    if 0 <= sx and sx + 3 < VIRT_W:
                        fb.hline(sx, 81 + l * 3, 4, 1)
                fb.text_center(105, "DASH!", 1)
            else:
                fb.text_center(105, "MEOW!", 1)
        else:
            coming_here = pet_dir_left if is_left else (not pet_dir_left)
            if coming_here:
                fish = [
                    ".....###...",
                    "...######.#",
                    ".########.#",
                    "##.#######.",
                    ".########.#",
                    "...######.#",
                    ".....###...",
                ]
                fx = 10 if is_left else 11
                draw_sprite_world(fish, view_x0 + fx, 76, not is_left)
                fb.text_center(105, "FISH!", 1)
            else:
                for p in range(3):
                    pwx = 5 + p * 8
                    fb.rect_fill(pwx, 87, 2, 2, 1)
                    fb.px(pwx + 2, 85, 1)
                fb.text_center(70, ">>>" if is_left else "<<<", 1)
                fb.text_center(105, "-> R" if is_left else "<- L", 1)

    fb.hline(1, 118, 30, 1)
    for i in range(8):
        dx = 1 + i * 4
        if i == page:
            fb.rect_fill(dx, 120, 3, 4, 1)
        else:
            fb.rect_fill(dx, 122, 2, 2, 1)
    if cycle_frac > 0:
        cw = max(1, min(30, int(round(cycle_frac * 30))))
        fb.hline(1, 126, cw, 1)

    if toast:
        l1, l2 = toast
        fb.rect_fill(0, 43, 32, 33, 0)
        fb.rect_outline(0, 44, 32, 30, 1)
        fb.rect_fill(1, 45, 30, 11, 1)
        fb.text_center(47, l1, 0)
        fb.text_center(60, l2, 1)

    return fb


def render_panel(fb: VFB, scale=4, pixel_color=(215, 245, 255)):
    pad = 10
    w = VIRT_W * scale + pad * 2
    h = VIRT_H * scale + pad * 2
    img = Image.new("RGB", (w, h), (14, 16, 20))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=8, fill=(8, 10, 13), outline=(55, 62, 74), width=2)
    d.rectangle([pad - 3, pad - 3, pad + VIRT_W * scale + 2, pad + VIRT_H * scale + 2], fill=(3, 5, 8), outline=(28, 34, 44))
    for y in range(VIRT_H):
        for x in range(VIRT_W):
            px0 = pad + x * scale
            py0 = pad + y * scale
            color = pixel_color if fb.buf[y][x] else (11, 14, 19)
            d.rectangle([px0, py0, px0 + scale - 2, py0 + scale - 2], fill=color)
    return img


def load_font(size):
    for path in [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
    ]:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def main():
    # Showcase all 8 modes, highlighting paired L+R Dual-Screen Linked Modes on Row 2 & Row 3!
    screens = [
        # Row 1: Classic 6 Modes (Left Half)
        ("P1 · Bongo Cat\nLeft Default", draw_screen(is_central=True, page=0, cat_state=1, wpm=78, rgb_on=True)),
        ("P2 · WPM Graph\nLive Wave+Keys", draw_screen(is_central=True, page=1, wpm=82, peak=108, keys=4218, layer="LOW")),
        ("P3 · Dashboard\nRGB/mA + Stars", draw_screen(is_central=True, page=2, rgb_on=True, rgb_eff="SPL", rgb_ma=18, frame=19)),
        ("P4 · Luna Dog\nSprint 68 WPM", draw_screen(is_central=True, page=3, luna_mode=2, wpm=68, frame=15)),
        ("P5 · Matrix Rain\nDigital + Hex", draw_screen(is_central=True, page=4, keys=0x107A, frame=23)),
        ("P6 · Meteo Radar\nConvective Storm", draw_screen(is_central=True, page=5, radar_weather="storm", frame=12)),
        # Row 2: P7 Dual-Screen Linked Cyber Eyes (3 Paired L+R Expressions!)
        ("P7 · Eyes [L]\nLook Right ->", draw_screen(is_central=True, page=6, eye_mood=0, eye_gaze=2, rgb_on=True)),
        ("P7 · Eyes [R]\nSynced Gaze ->", draw_screen(is_central=False, page=6, eye_mood=0, eye_gaze=2, rgb_on=True)),
        ("P7 · CAPS! [L]\nFierce Brow \\", draw_screen(is_central=True, page=6, eye_mood=2, caps=True)),
        ("P7 · CAPS! [R]\nFierce Brow /", draw_screen(is_central=False, page=6, eye_mood=2, caps=True)),
        ("P7 · Hyped [L]\nFast WPM ★", draw_screen(is_central=True, page=6, eye_mood=3, wpm=72)),
        ("P7 · Hyped [R]\nFast WPM ★", draw_screen(is_central=False, page=6, eye_mood=3, wpm=72)),
        # Row 3: P7 Wink + P8 Cross-Screen Walking Pet (L+R Paired!)
        ("P7 · Wink [L]\nEaster Egg >", draw_screen(is_central=True, page=6, eye_mood=5)),
        ("P7 · Wink [R]\nPeek Left O", draw_screen(is_central=False, page=6, eye_mood=5)),
        ("P8 · Walk [L]\nCat Leaves ->", draw_screen(is_central=True, page=7, pet_world_x=8, pet_dir_left=False, frame=24)),
        ("P8 · Walk [R]\nFish Lure!", draw_screen(is_central=False, page=7, pet_world_x=8, pet_dir_left=False, frame=24)),
        ("P8 · Crossing [L]\nTail Exits ->", draw_screen(is_central=True, page=7, pet_world_x=25, pet_dir_left=False, pet_dash=True, frame=39)),
        ("P8 · Crossing [R]\nHead Enters!", draw_screen(is_central=False, page=7, pet_world_x=25, pet_dir_left=False, pet_dash=True, frame=39)),
    ]

    scale = 4
    panels = [render_panel(fb, scale=scale) for _, fb in screens]
    pw, ph = panels[0].size

    cols = 6
    rows = 3
    gap_x = 24
    gap_y = 64
    margin_x = 28
    header_h = 80
    margin_b = 34

    total_w = margin_x * 2 + cols * pw + (cols - 1) * gap_x
    total_h = header_h + rows * ph + (rows - 1) * gap_y + margin_b + 36

    canvas = Image.new("RGB", (total_w, total_h), (24, 27, 34))
    draw = ImageDraw.Draw(canvas)

    f_title = load_font(20)
    f_sub = load_font(13)
    f_cap = load_font(12)

    draw.text((margin_x, 16), "Sofle RGB v2.1 — 8-Mode OLED (32×128 Vertical) w/ Dual-Screen Linked EYES & Cross-Screen WALK", fill=(238, 242, 248), font=f_title)
    draw.text((margin_x, 46), "Row 1: P1..P6 Individual Modes   |   Row 2: P7 Linked Cyber Eyes (L+R Paired)   |   Row 3: P7 Wink + P8 Cross-Screen Walking Cat (L+R Stage)", fill=(150, 162, 180), font=f_sub)

    for idx, ((label, _), pimg) in enumerate(zip(screens, panels)):
        r = idx // cols
        c = idx % cols
        x = margin_x + c * (pw + gap_x)
        y = header_h + r * (ph + gap_y)
        canvas.paste(pimg, (x, y))
        lines = label.split("\n")
        draw.text((x, y + ph + 8), lines[0], fill=(225, 234, 246), font=f_cap)
        if len(lines) > 1:
            draw.text((x, y + ph + 26), lines[1], fill=(140, 155, 175), font=f_cap)

    out_path = Path(__file__).resolve().parent.parent / "oled_preview.png"
    canvas.save(out_path)
    print(f"Saved {out_path} ({total_w}x{total_h})")


if __name__ == "__main__":
    main()
