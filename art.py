"""A calm pixel landscape for the Home screen: lake, hills and pines under a sky that follows
the clock and the weather. Each character cell holds two pixels, drawn with "▀" in two colours,
so it works in any true-colour terminal, phone included.
"""

import math
from rich.style import Style
from rich.text import Text

PIXELS_HIGH = 24  # 12 rows of text

# sky top, horizon, far hills, near hills, pines, water, sun or moon
PALETTES = {
    "dawn": ["#3b4a7a", "#f5a97f", "#7a6a96", "#46406a", "#2b2a48", "#55608e", "#ffd9a0"],
    "day": ["#5f9fe6", "#cfe8f7", "#86b394", "#55846a", "#2f5c44", "#4f8bc0", "#fff4b8"],
    "dusk": ["#2d2858", "#f28c7c", "#80608a", "#4c3d62", "#2a2340", "#5c4c7c", "#ffb27a"],
    "night": ["#0a0e22", "#25315c", "#2b3552", "#1d243b", "#11162a", "#18213f", "#ece9d2"],
}


def period(hour):
    if 6 <= hour < 8:
        return "dawn"
    if 8 <= hour < 16:
        return "day"
    if 16 <= hour < 19:
        return "dusk"
    return "night"


def mix(a, b, t):
    """Blend two #rrggbb colours."""
    t = max(0.0, min(1.0, t))
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(pa, pb))


def noise(x, y):
    """A repeatable pseudo-random number in [0, 1) for a pixel."""
    n = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return (n & 0xFFFF) / 0x10000


def scene(width, hour, minute=0, weather="clear", frame=0, rows=12, cleared=False):
    """The landscape as Rich Text, `width` cells wide and `rows` lines high."""
    height = rows * 2
    sky_top, horizon, far, near, pine, water, light = PALETTES[period(hour)]
    night = period(hour) == "night"
    shore = int(height * 0.62)  # where the lake starts
    if weather in ("cloudy", "rain", "snow", "storm", "fog"):  # overcast: greyer sky
        grey = "#2a2d3e" if night else "#8d95a8"
        sky_top, horizon = mix(sky_top, grey, 0.55), mix(horizon, grey, 0.45)

    # sun by day, moon by night, crossing the sky
    t = hour + minute / 60
    if night:
        arc = ((t - 19) % 24) / 11
    else:
        arc = (t - 6) / 13
    sun_x = int(width * (0.1 + 0.8 * arc))
    sun_y = int(shore * (0.75 - 0.6 * math.sin(math.pi * max(0.0, min(1.0, arc)))))

    def far_ridge(x):
        return shore - 4 - 3 * math.sin(x / width * 5.1 + 1.3) - 1.5 * math.sin(x / width * 13 + 0.4)

    def near_ridge(x):
        return shore - 1 - 2.5 * math.sin(x / width * 7.3 + 2.2) - math.sin(x / width * 19)

    def sky(x, y):
        colour = mix(sky_top, horizon, y / shore)
        if (x - sun_x) ** 2 + ((y - sun_y) * 1.0) ** 2 <= 5:
            return light
        if (x - sun_x) ** 2 + (y - sun_y) ** 2 <= 14 and not night:
            colour = mix(colour, light, 0.35)  # glow
        if night and noise(x, y) > 0.985 and y < shore - 6:
            return "#f5f3e6" if noise(y, x) > 0.5 else "#9aa3c7"
        if weather in ("partly cloudy", "cloudy", "rain", "snow", "storm"):
            band = math.sin(x / 6 + y * 0.9) + math.sin(x / 11 - y * 0.4)
            limit = 1.2 if weather == "partly cloudy" else 0.4
            if y < shore * 0.55 and band > limit:
                cloud = "#3a3f58" if night else "#eef1f6"
                colour = mix(colour, cloud, 0.75)
        return colour

    def pixel(x, y):
        if y < shore:
            if y >= near_ridge(x):
                return mix(near, pine, 0.6) if noise(x, y) > 0.8 else near  # a little texture
            if y >= far_ridge(x):
                return far
            spot = x % 9
            tree_top = near_ridge(x) - (3 - abs(spot - 4) * 0.8)
            if noise(x // 9, 3) > 0.45 and abs(spot - 4) <= 3 and y >= tree_top:
                return pine
            return sky(x, y)
        # the lake mirrors what is above it, darker, with a slow shimmer
        mirror = shore - 1 - (y - shore)
        above = pixel(x, max(0, mirror)) if mirror >= 0 else horizon
        colour = mix(above, water, 0.55)
        if noise(x + frame * 3, y) > 0.93:
            colour = mix(colour, light if not night else "#8c97c8", 0.4)
        return colour

    grid = [[pixel(x, y) for x in range(width)] for y in range(height)]

    # weather falling over the whole scene, moving with each frame
    if weather in ("snow", "rain", "storm"):
        for x in range(width):
            for y in range(height):
                if noise(x, y - frame * (1 if weather == "snow" else 3)) > (0.95 if weather == "snow" else 0.93):
                    grid[y][x] = "#ffffff" if weather == "snow" else mix(grid[y][x], "#9ec5ff", 0.7)
    if weather == "fog":
        for y in range(height):
            for x in range(width):
                grid[y][x] = mix(grid[y][x], "#b8bcc8", 0.25 + 0.25 * (y > shore - 6))
    if cleared:  # every to-do done: a few sparkles
        for x in range(width):
            for y in range(shore):
                if noise(x * 3 + frame, y * 5) > 0.992:
                    grid[y][x] = "#f9e2af"

    lines = []
    for row in range(rows):
        line = Text()
        for x in range(width):
            line.append("▀", Style(color=grid[row * 2][x], bgcolor=grid[row * 2 + 1][x]))
        lines.append(line)
    return Text("\n").join(lines)
