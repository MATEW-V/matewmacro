#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Sober macros + HP bar reader (interior mode, fixed calibrated region).

HP reader ported from Merostrap HealthBarAnalyzer.cs. The region is the fill
interior only (frame/border excluded) and its width is the 100% health span.

Calibrate once at FULL health (no temporary shield):
    python3 thisfile.py --calibrate "$(slurp)"     # slurp the WHOLE framed bar
Paste the printed HP_BAR_LOCATION below, then verify:
    python3 thisfile.py --once
Then run normally:
    python3 thisfile.py
"""

import os
import sys
import json
import time
import math
import subprocess
import threading

import cv2
import numpy as np
from evdev import InputDevice, ecodes, list_devices

### --- CONFIGURATION & PATHS ---
TARGET_GAME_CLASS = "org.vinegarhq.Sober"
TARGET_KEYBOARD_NAME = "Gamakay TK75"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_FOLDER = os.path.join(SCRIPT_DIR, "letter_templates")

SLOT1_LOCATION = {"top": 260, "left": 865, "width": 35, "height": 80}

# --- HP BAR CONFIG (INTERIOR: fill only, no frame/border) ---
# Replace with the values printed by --calibrate.
HP_BAR_LOCATION = {"top": 895, "left": 725, "width": 470, "height": 26}
HP_POLL_INTERVAL = 2.0     # seconds between HP prints
HP_VERBOSE = True           # print temp=/wither= extras when present
HP_DEBUG = False            # dump palette + sampled pixels each reading

DETECTION_THRESHOLD = 0.85
MIN_BRIGHTNESS = 10
FAST_POLL = 0.05
KEY_DELAY = 0.10

is_typing = False
game_is_focused = False
templates = []

### --- DYNAMIC HARDWARE LOCATOR ---
def find_hardware_keyboard():
    devices = [InputDevice(path) for path in list_devices()]
    for device in devices:
        if TARGET_KEYBOARD_NAME.lower() == device.name.strip().lower():
            try:
                caps = device.capabilities()
                if ecodes.EV_KEY in caps and ecodes.KEY_Q in caps[ecodes.EV_KEY]:
                    return device
            except Exception:
                continue
    return None

### --- WINDOW FOCUS MONITOR ---
def check_game_focus_loop():
    global game_is_focused
    while True:
        try:
            result = subprocess.run(
                ['hyprctl', 'activewindow', '-j'],
                capture_output=True, text=True, check=True
            )
            data = json.loads(result.stdout)
            current_class = data.get('class', '').lower()
            game_is_focused = (TARGET_GAME_CLASS.lower() in current_class) or ("sober" in current_class)
        except Exception:
            game_is_focused = False
        time.sleep(1.0)

### --- MACRO 1: MANUAL KEY INTERCEPT ---
def listen_to_q_key():
    global is_typing, game_is_focused

    dev = find_hardware_keyboard()
    if not dev:
        return

    for event in dev.read_loop():
        if event.type == ecodes.EV_KEY:
            if event.code == ecodes.KEY_Q and event.value == 1:
                if is_typing or not game_is_focused:
                    continue

                is_typing = True
                try:
                    time.sleep(0.08)
                    subprocess.run(["ydotool", "click", "0xC1"], check=True)
                except Exception:
                    pass

                time.sleep(0.15)
                is_typing = False

### --- MACRO 2: VISUAL TEMPLATE FUNCTION ---
def load_templates():
    global templates
    if not os.path.exists(TEMPLATE_FOLDER):
        return
    for f in os.listdir(TEMPLATE_FOLDER):
        if not f.lower().endswith('.png'):
            continue
        letter = f[1].upper() if f.startswith('p') else f[0].upper()
        img = cv2.imread(os.path.join(TEMPLATE_FOLDER, f), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            templates.append((letter, img))

def detect_in_region(img):
    try:
        if len(img.shape) == 2:
            gray = img
        elif img.shape[2] == 4:
            gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        if np.mean(gray) < MIN_BRIGHTNESS:
            return None

        best_letter, best_score = None, 0
        for letter, template in templates:
            if template.shape[0] > gray.shape[0] or template.shape[1] > gray.shape[1]:
                continue
            score = cv2.minMaxLoc(cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED))[1]
            if score > 0.98:
                return letter
            if score > best_score:
                best_score, best_letter = score, letter
        return best_letter if best_score >= DETECTION_THRESHOLD else None
    except Exception:
        return None

def run_letter_macro_loop():
    global game_is_focused
    geom_str = f"{SLOT1_LOCATION['left']},{SLOT1_LOCATION['top']} {SLOT1_LOCATION['width']}x{SLOT1_LOCATION['height']}"

    while True:
        if game_is_focused:
            try:
                result = subprocess.run(['grim', '-g', geom_str, '-'], capture_output=True)
                if result.returncode != 0:
                    time.sleep(FAST_POLL)
                    continue
                file_bytes = np.frombuffer(result.stdout, dtype=np.uint8)
                img = cv2.imdecode(file_bytes, cv2.IMREAD_COLOR)

                if img is not None:
                    letter = detect_in_region(img)
                    if letter:
                        subprocess.run(["ydotool", "type", letter.lower()], check=True)
                        time.sleep(KEY_DELAY)
            except Exception:
                pass
        time.sleep(FAST_POLL)

### ====================================================================
### HP BAR READER (interior mode; ported from HealthBarAnalyzer.cs)
### ====================================================================

class Pixels:
    """Tightly packed RGB, 3 bytes per pixel."""
    __slots__ = ("width", "height", "rgb")
    def __init__(self, width, height, rgb):
        self.width = width
        self.height = height
        self.rgb = rgb


def is_orange(r, g, b):
    minimum = min(g, b)
    delta = r - minimum
    if r < 85 or r <= g or g <= b or delta < r * 0.35:
        return False
    hue = 60.0 * (g - b) / delta
    return 10.0 <= hue <= 50.0


def is_blue(r, g, b):
    return b >= 35 and b >= r + 12 and b >= g + 5


def is_temporary(r, g, b):
    return min(r, g, b) >= 115 and (max(r, g, b) - min(r, g, b)) <= 40


def is_wither(r, g, b):
    return 35 <= b <= 145 and r <= 100 and b >= r + 12 and b >= g + 5


def live_fill(width, height, rgb):
    """Orange if any column has enough orange, else blue fallback with floor."""
    required = max(3, height // 5)

    for x in range(width):
        warm = 0
        for y in range(height):
            i = (y * width + x) * 3
            if is_orange(rgb[i], rgb[i + 1], rgb[i + 2]):
                warm += 1
        if warm >= required:
            return is_orange

    for x in range(width):
        values = []
        for y in range(height):
            i = (y * width + x) * 3
            if is_blue(rgb[i], rgb[i + 1], rgb[i + 2]):
                values.append(rgb[i + 2])
        if len(values) < required:
            continue
        values.sort()
        floor = max(30.0, values[len(values) // 2] * 0.65)

        def predicate(r, g, b, _floor=floor):
            return is_blue(r, g, b) and b >= _floor
        return predicate

    return is_orange


def supported_rows(counts):
    active = [y for y, c in enumerate(counts) if c >= 3]
    if not active:
        return []
    centre = (active[0] + active[-1]) / 2.0
    tolerance = max(1, math.ceil(max(counts) * 0.02))
    best = []
    best_distance = float("inf")
    best_count = 0
    for count in sorted({counts[y] for y in active}):
        group = [y for y in active if abs(counts[y] - count) <= tolerance]
        distance = abs(sum(group) / len(group) - centre)
        if (len(group) > len(best)
                or (len(group) == len(best)
                    and (distance < best_distance - 0.01
                         or (abs(distance - best_distance) < 0.01
                             and count > best_count)))):
            best, best_distance, best_count = group, distance, count
    return best


def add_temporary_evidence(width, height, rgb, counts, live):
    max_gap = max(2, min(12, width // 100))
    band_lo = width * 0.42
    band_hi = width * 0.58
    for y in range(height):
        first = -1
        for x in range(width):
            i = (y * width + x) * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            if live(r, g, b) or is_wither(r, g, b):
                first = x
                break
        if first <= 0:
            continue
        pale = 0
        gap = 0
        for x in range(first - 1, -1, -1):
            i = (y * width + x) * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            if is_temporary(r, g, b):
                pale += 1 + gap
                gap = 0
            elif band_lo <= x <= band_hi:
                gap += 1
                if gap > max_gap:
                    break
            else:
                break
        if pale >= 3:
            counts[y] += pale


HP_UNKNOWN = {
    "percent": None,
    "status": "Health bar hidden or not detected.",
}


def _hp_debug_dump(width, height, rgb, live):
    kind = "orange" if live is is_orange else "blue (with brightness floor)"
    print(f"[hp-debug] live palette: {kind}", flush=True)
    y = height // 2
    xs = sorted({0, width // 4, width // 2, (3 * width) // 4, width - 1})
    for x in xs:
        i = (y * width + x) * 3
        r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
        print(
            f"[hp-debug] x={x:4d} rgb=({r:3d},{g:3d},{b:3d}) "
            f"orange={is_orange(r, g, b)} blue={is_blue(r, g, b)} "
            f"wither={is_wither(r, g, b)} temp={is_temporary(r, g, b)} "
            f"live={live(r, g, b)}",
            flush=True,
        )


def hp_analyze(pixels, debug=False):
    """Analyze the fixed fill-interior rectangle (region width = 100% span)."""
    width, height, rgb = pixels.width, pixels.height, pixels.rgb
    if not (30 <= width <= 4096 and 4 <= height <= 300
            and len(rgb) == width * height * 3):
        return {"percent": None, "status": "Invalid health image."}

    live = live_fill(width, height, rgb)
    if debug:
        _hp_debug_dump(width, height, rgb, live)

    counts = [0] * height
    for y in range(height):
        count = 0
        for x in range(width):
            i = (y * width + x) * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            if live(r, g, b) or is_wither(r, g, b):
                count += 1
        counts[y] = count

    maximum = max(counts)
    add_temporary_evidence(width, height, rgb, counts, live)
    if maximum == 0:
        return HP_UNKNOWN

    rows = supported_rows(counts)
    if len(rows) < max(3, height // 5):
        return HP_UNKNOWN

    row_set = set(rows)
    required = len(rows) // 2 + 1
    filled = [False] * width
    temporary = [False] * width
    wither = [False] * width
    for x in range(width):
        orange = pale = blue = 0
        for y in row_set:
            i = (y * width + x) * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            if live(r, g, b):
                orange += 1
            if is_temporary(r, g, b):
                pale += 1
            if is_wither(r, g, b):
                blue += 1
        filled[x] = orange >= required
        temporary[x] = pale >= required
        wither[x] = blue >= required

    max_gap = max(2, min(12, width // 100))

    first = next((x for x, f in enumerate(filled) if f), -1)
    if first < 0:
        return HP_UNKNOWN

    temporary_width = 0
    if first > max_gap:
        pale_columns = 0
        missing = 0
        for x in range(first):
            if temporary[x]:
                pale_columns += 1
                missing = 0
            else:
                missing += 1
                if missing > max_gap:
                    return HP_UNKNOWN
        if pale_columns < 3 or not temporary[0]:
            return HP_UNKNOWN
        temporary_width = first
        for x in range(first):
            filled[x] = temporary[x]
        first = 0

    end = first
    gap = 0
    supported_columns = 0
    for x in range(first, width):
        if filled[x]:
            end = x + 1
            gap = 0
            supported_columns += 1
        else:
            gap += 1
            if gap > max_gap:
                break

    if supported_columns < max(3, min(8, width // 40)):
        return HP_UNKNOWN

    for x in range(min(end + max_gap, width), width):
        if filled[x]:
            return {
                "percent": None,
                "status": "Health area is obstructed or contains multiple orange sections.",
            }

    percent = round(end * 100.0 / width, 1)

    wither_width = 0
    right_wither = -1
    for x in range(width - 1, -1, -1):
        if wither[x]:
            right_wither = x
            break
    if right_wither >= end and width - 1 - right_wither <= max_gap:
        missing = 0
        blue_columns = 0
        start = width
        for x in range(right_wither, end - 1, -1):
            if wither[x]:
                start = x
                blue_columns += 1
                missing = 0
            else:
                missing += 1
                if missing > max_gap:
                    break
        if blue_columns >= 3:
            wither_width = width - start

    return {
        "percent": percent,
        "status": f"Health {_fmt_pct(percent)}%",
        "wither": round(wither_width * 100.0 / width, 1),
        "temporary": round(temporary_width * 100.0 / width, 1),
    }


def hp_find_interior(pixels):
    """Find the fill-interior rect inside a near-full-health whole-bar capture.
    Returns (left, top, width, height) relative to the capture, or None.
    """
    width, height, rgb = pixels.width, pixels.height, pixels.rgb
    if not (30 <= width <= 4096 and 4 <= height <= 300
            and len(rgb) == width * height * 3):
        return None

    live = live_fill(width, height, rgb)
    counts = [0] * height
    for y in range(height):
        count = 0
        for x in range(width):
            i = (y * width + x) * 3
            if live(rgb[i], rgb[i + 1], rgb[i + 2]):
                count += 1
        counts[y] = count

    maximum = max(counts)
    if maximum < width * 0.7:
        return None

    top = bottom = -1
    for y in range(height):
        if counts[y] >= maximum * 0.5:
            if top < 0:
                top = y
            bottom = y
    if bottom - top + 1 < 4:
        return None

    left = width
    right = -1
    for x in range(width):
        votes = 0
        rows = 0
        for y in range(top, bottom + 1):
            if counts[y] < maximum * 0.98:
                continue
            rows += 1
            i = (y * width + x) * 3
            if live(rgb[i], rgb[i + 1], rgb[i + 2]):
                votes += 1
        if votes > 0 and votes > rows // 2:
            left = min(left, x)
            right = x

    if (right - left + 1 < 30
            or left > width * 0.2
            or abs(left - (width - right - 1)) > max(2, width // 100)):
        return None

    new_width = right - left + 1
    new_height = bottom - top + 1
    crop = bytearray(new_width * new_height * 3)
    for y in range(new_height):
        src = ((top + y) * width + left) * 3
        dst = y * new_width * 3
        crop[dst:dst + new_width * 3] = rgb[src:src + new_width * 3]

    sample = hp_analyze(Pixels(new_width, new_height, bytes(crop)))
    if sample["percent"] is not None and sample["percent"] >= 98:
        return (left, top, new_width, new_height)
    return None


def hp_bbox_interior(pixels):
    """Fallback calibration: bounding box of BRIGHT live fill (assumes full health).
    Ignore translucent frame edges (brightness filter). Returns rect or None.
    """
    width, height, rgb = pixels.width, pixels.height, pixels.rgb
    live = live_fill(width, height, rgb)
    left = width
    right = -1
    top = height
    bottom = -1
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            if live(r, g, b) and max(r, g, b) >= 150:
                left = min(left, x)
                right = max(right, x)
                top = min(top, y)
                bottom = max(bottom, y)
    if right < left or bottom < top:
        return None
    w = right - left + 1
    h = bottom - top + 1
    if w < 30 or h < 4:
        return None
    crop = bytearray(w * h * 3)
    for y in range(h):
        src = ((top + y) * width + left) * 3
        dst = y * w * 3
        crop[dst:dst + w * 3] = rgb[src:src + w * 3]
    sample = hp_analyze(Pixels(w, h, bytes(crop)))
    if sample["percent"] is not None and sample["percent"] >= 95:
        return (left, top, w, h)
    return None


def _fmt_pct(percent):
    text = f"{percent:.1f}"
    return text[:-2] if text.endswith(".0") else text


def hp_format_sample(sample, verbose=False):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if sample["percent"] is None:
        return f"{stamp}  {sample['status']}"
    if verbose:
        extras = []
        if sample.get("temporary"):
            extras.append(f"temp={_fmt_pct(sample['temporary'])}%")
        if sample.get("wither"):
            extras.append(f"wither={_fmt_pct(sample['wither'])}%")
        if extras:
            return (f"{stamp}  Health {_fmt_pct(sample['percent'])}%  "
                    f"({', '.join(extras)})")
    return f"{stamp}  Health {_fmt_pct(sample['percent'])}%"


def hp_capture_region(x, y, w, h):
    """Grab an RGB region with grim. Returns Pixels or None."""
    geom = f"{x},{y} {w}x{h}"
    result = subprocess.run(['grim', '-g', geom, '-'], capture_output=True)
    if result.returncode != 0:
        return None
    file_bytes = np.frombuffer(result.stdout, dtype=np.uint8)
    img = cv2.imdecode(file_bytes, cv2.IMREAD_COLOR)  # BGR
    if img is None:
        return None
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).tobytes()
    return Pixels(img.shape[1], img.shape[0], rgb)


def parse_geom(text):
    """Parse slurp-style 'x,y wxh' (e.g. '723,888 500x32')."""
    pos, size = text.strip().split()
    x, y = map(int, pos.split(','))
    w, h = map(int, size.split('x'))
    return x, y, w, h


def hp_calibrate(geom_text=None):
    """Capture the WHOLE framed bar at full health and print HP_BAR_LOCATION."""
    if geom_text:
        x, y, w, h = parse_geom(geom_text)
    else:
        loc = HP_BAR_LOCATION
        x, y, w, h = loc['left'], loc['top'], loc['width'], loc['height']

    pixels = hp_capture_region(x, y, w, h)
    if pixels is None:
        print("calibrate: grim capture failed")
        return 1

    rect = hp_find_interior(pixels)
    note = ""
    if rect is None:
        rect = hp_bbox_interior(pixels)
        if rect is not None:
            note = ("\n(note: used bright-fill bbox fallback; VERIFY with --once "
                    "that it reads ~100% at full health)")
    if rect is None:
        print("calibrate: could not find the interior.")
        print("Requirements:")
        print("  * the HP bar is at FULL health (100%), no temporary/shield prefix")
        print("  * capture includes the whole framed bar, roughly symmetric margins")
        live = live_fill(pixels.width, pixels.height, pixels.rgb)
        _hp_debug_dump(pixels.width, pixels.height, pixels.rgb, live)
        return 1

    l, t, iw, ih = rect
    print(f"Interior relative to capture: x={l} y={t} width={iw} height={ih}")
    print("Paste into the script:")
    print(f"HP_BAR_LOCATION = {{'top': {y + t}, 'left': {x + l}, 'width': {iw}, 'height': {ih}}}")
    if note:
        print(note)
    return 0


### --- HP MONITOR LOOP (fixed interior region) ---
def run_health_monitor_loop():
    global game_is_focused
    loc = HP_BAR_LOCATION
    print(f"[hp] interior monitor: ({loc['left']},{loc['top']}) "
          f"{loc['width']}x{loc['height']} every {HP_POLL_INTERVAL}s", flush=True)

    next_time = time.monotonic()
    while True:
        try:
            if game_is_focused:
                pixels = hp_capture_region(
                    loc['left'], loc['top'], loc['width'], loc['height']
                )
                if pixels is not None:
                    if pixels.width != loc['width'] or pixels.height != loc['height']:
                        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                              f"capture size {pixels.width}x{pixels.height} "
                              f"!= region {loc['width']}x{loc['height']}", flush=True)
                    else:
                        sample = hp_analyze(pixels, debug=HP_DEBUG)
                        print(hp_format_sample(sample, verbose=HP_VERBOSE), flush=True)
                else:
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                          f"grim capture failed", flush=True)
            else:
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                      f"Waiting for game...", flush=True)
        except Exception as exc:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  HP error: {exc}",
                  flush=True)

        next_time += HP_POLL_INTERVAL
        now = time.monotonic()
        if next_time < now:
            next_time = now + HP_POLL_INTERVAL
        time.sleep(max(0.0, next_time - now))


if __name__ == "__main__":
    args = sys.argv[1:]

    # Calibration: python3 thisfile.py --calibrate "x,y wxh"
    if args and args[0] == "--calibrate":
        geom = args[1] if len(args) > 1 else None
        sys.exit(hp_calibrate(geom))

    # One-shot verification of the configured interior region.
    if args and args[0] == "--once":
        loc = HP_BAR_LOCATION
        pixels = hp_capture_region(
            loc['left'], loc['top'], loc['width'], loc['height']
        )
        if pixels is None:
            print("capture failed")
            sys.exit(1)
        sample = hp_analyze(pixels, debug=True)
        print(hp_format_sample(sample, verbose=True))
        sys.exit(0)

    load_templates()

    threading.Thread(target=check_game_focus_loop, daemon=True).start()
    threading.Thread(target=run_letter_macro_loop, daemon=True).start()
    threading.Thread(target=listen_to_q_key, daemon=True).start()
    threading.Thread(target=run_health_monitor_loop, daemon=True).start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass