#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0

import os
import sys
import json
import time
import math
import uuid
import random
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

# --- HP BAR CONFIG ---
HP_BAR_LOCATION = {"top": 895, "left": 725, "width": 470, "height": 26}
HP_CONFIG_PATH = os.path.join(SCRIPT_DIR, "hp_config.json")
HP_TEMPLATE_PATH = os.path.join(SCRIPT_DIR, "hp_template.png")
HP_CALIBRATE_DELAY = 10.0
HP_MATCH_THRESHOLD = 0.70
HP_MATCH_SCALES = np.arange(0.50, 2.05, 0.05)
HP_CALIBRATE_LOG = os.path.join(SCRIPT_DIR, "hp_calibrate.log")

HP_POLL_INTERVAL = 2.0
HP_VERBOSE = True

# --- MQTT SHARING ---
SHARE_ENABLED = True
SHARE_TOPIC_PREFIX = "hp-sharing/Kx6mZ9rw20yG"
PLAYER_NAME = "MATEW"
MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
SHARE_MIN_DELTA = 0.5
SHARE_HEARTBEAT = 2.0

# --- OVERLAY CONFIG ---
OVERLAY_ENABLED = True
OVERLAY_HIDE_WHEN_UNFOCUSED = True
OVERLAY_BAR_WIDTH = 230
OVERLAY_BAR_HEIGHT = 14
OVERLAY_SEGMENT_GAP = 2
OVERLAY_NAME_HEIGHT = 16
OVERLAY_NAME_GAP = 4
OVERLAY_ROW_GAP = 8
OVERLAY_PADDING = 10  
OVERLAY_MARGIN_LEFT = 16
OVERLAY_STALE_SEC = 15.0
OVERLAY_PANEL_ALPHA = 0.45
OVERLAY_PANEL_RADIUS = 8   
OVERLAY_BAR_ALPHA = 0.75 
OVERLAY_BAR_RADIUS = 0    
OVERLAY_PCT_GAP = 8
OVERLAY_PCT_WIDTH = 50
OVERLAY_COLOR_HIGH = (240, 240, 240)
OVERLAY_COLOR_MID  = (245, 220, 66)
OVERLAY_COLOR_LOW  = (230,  46,  46)
OVERLAY_MID_THRESHOLD = 50
OVERLAY_LOW_THRESHOLD = 30

DETECTION_THRESHOLD = 0.85
MIN_BRIGHTNESS = 10
FAST_POLL = 0.25
KEY_DELAY = 0.10

is_typing = False
game_is_focused = False
templates = []

### --- UTILITIES ---
def notify(title, msg):
    try:
        subprocess.run(
            ["notify-send", str(title), str(msg)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
    except Exception:
        pass

def cal_log(msg):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {msg}"
    print(line, flush=True)
    try:
        with open(HP_CALIBRATE_LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass

def _default_config():
    return {
        "top": HP_BAR_LOCATION["top"],
        "left": HP_BAR_LOCATION["left"],
        "width": HP_BAR_LOCATION["width"],
        "height": HP_BAR_LOCATION["height"],
        "player": PLAYER_NAME,
    }

def load_hp_config():
    cfg = _default_config()
    try:
        if os.path.exists(HP_CONFIG_PATH):
            with open(HP_CONFIG_PATH, "r") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in ("top", "left", "width", "height"):
                    if k in data:
                        try:
                            cfg[k] = int(data[k])
                        except Exception:
                            pass
                if isinstance(data.get("player"), str) and data["player"].strip():
                    cfg["player"] = data["player"].strip()
    except Exception:
        pass
    return cfg

def save_hp_config(cfg):
    with open(HP_CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)

def load_hp_location():
    cfg = load_hp_config()
    return {k: cfg[k] for k in ("top", "left", "width", "height")}

def save_hp_location(loc, player_name=None):
    cfg = load_hp_config()
    cfg["top"] = int(loc["top"])
    cfg["left"] = int(loc["left"])
    cfg["width"] = int(loc["width"])
    cfg["height"] = int(loc["height"])
    if player_name is not None and str(player_name).strip():
        cfg["player"] = str(player_name).strip()
    save_hp_config(cfg)
    return cfg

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
                capture_output=True, text=True, check=True)
            data = json.loads(result.stdout)
            current_class = data.get('class', '').lower()
            game_is_focused = (TARGET_GAME_CLASS.lower() in current_class) or ("sober" in current_class)
        except Exception:
            game_is_focused = False
        time.sleep(1.0)

### --- MACRO 1: MANUAL KEY INTERCEPT ---
def listen_to_keys():
    global is_typing, game_is_focused, hp_toggled_off

    dev = find_hardware_keyboard()
    if not dev:
        return

    for event in dev.read_loop():
        if event.type == ecodes.EV_KEY and event.value == 1:
            if event.code == ecodes.KEY_Q:
                if is_typing or not game_is_focused:
                    continue
                is_typing = True
                try:
                    time.sleep(0.07)
                    subprocess.run(["ydotool", "click", "0xC1"], check=True)
                except Exception:
                    pass
                time.sleep(0.15)
                is_typing = False
            elif event.code == ecodes.KEY_MINUS:
                if not game_is_focused:
                    continue
                try:
                    hp_toggled_off = not hp_toggled_off
                    state = "OFF (paused)" if hp_toggled_off else "ON (active)"
                    print(f"[hp] '-' key -> HP {state}", flush=True)
                    if overlay_app is not None:
                        overlay_app.apply_visibility()
                except Exception as e:
                    print(f"[hp] '-' toggle error: {e}", flush=True)
                    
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

#hp reader 
class Pixels:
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

def hp_analyze(pixels):
    width, height, rgb = pixels.width, pixels.height, pixels.rgb
    if not (30 <= width <= 4096 and 4 <= height <= 300
            and len(rgb) == width * height * 3):
        return {"percent": None, "status": "Invalid health image."}

    live = live_fill(width, height, rgb)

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

def hp_format_sample(sample, verbose=False, sender=None):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    prefix = f"[{sender}] " if sender else ""
    if sample["percent"] is None:
        return f"{stamp}  {prefix}{sample['status']}"
    if verbose:
        extras = []
        if sample.get("temporary"):
            extras.append(f"temp={_fmt_pct(sample['temporary'])}%")
        if sample.get("wither"):
            extras.append(f"wither={_fmt_pct(sample['wither'])}%")
        if extras:
            return (f"{stamp}  {prefix}Health {_fmt_pct(sample['percent'])}%  "
                    f"({', '.join(extras)})")
    return f"{stamp}  {prefix}Health {_fmt_pct(sample['percent'])}%"

def hp_capture_region(x, y, w, h):
    geom = f"{x},{y} {w}x{h}"
    result = subprocess.run(['grim', '-g', geom, '-'], capture_output=True)
    if result.returncode != 0:
        return None
    file_bytes = np.frombuffer(result.stdout, dtype=np.uint8)
    img = cv2.imdecode(file_bytes, cv2.IMREAD_COLOR)
    if img is None:
        return None
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).tobytes()
    return Pixels(img.shape[1], img.shape[0], rgb)

#calibration
def capture_full_screen_bgr():
    result = subprocess.run(["grim", "-"], capture_output=True)
    if result.returncode != 0:
        raise RuntimeError("grim failed: " + result.stderr.decode(errors="replace"))
    arr = np.frombuffer(result.stdout, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("failed to decode grim screenshot")
    return img

def match_template_multiscale(screen_bgr, template_bgr, scales=None):
    if scales is None:
        scales = HP_MATCH_SCALES
    screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_bgr, cv2.COLOR_BGR2GRAY)
    sh, sw = screen_gray.shape[:2]
    th0, tw0 = template_gray.shape[:2]

    best = {"score": -1.0, "scale": 1.0,
            "x": 0, "y": 0, "w": tw0, "h": th0}

    for scale in scales:
        tw = max(1, int(round(tw0 * scale)))
        th = max(1, int(round(th0 * scale)))
        if tw > sw or th > sh:
            continue
        if abs(scale - 1.0) < 1e-6:
            tmpl = template_gray
        else:
            interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
            tmpl = cv2.resize(template_gray, (tw, th), interpolation=interp)
        res = cv2.matchTemplate(screen_gray, tmpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val > best["score"]:
            best = {"score": float(max_val), "scale": float(scale),
                    "x": int(max_loc[0]), "y": int(max_loc[1]),
                    "w": int(tw), "h": int(th)}
    return best

def calibrate_from_template(template_path=None, delay=None, player_name=None):
    tpath = template_path or HP_TEMPLATE_PATH
    if not os.path.exists(tpath):
        cal_log(f"[calibrate] ERROR: template not found: {tpath}")
        notify("HP Calibrate", "hp_template.png not found")
        return 1

    template_bgr = cv2.imread(tpath, cv2.IMREAD_COLOR)
    if template_bgr is None:
        cal_log(f"[calibrate] ERROR: cannot read template: {tpath}")
        notify("HP Calibrate", "cannot read template")
        return 1

    if player_name:
        cal_log(f"[calibrate] setting player name: {player_name}")

    if delay is None:
        delay = HP_CALIBRATE_DELAY

    notify("HP Calibrate",
           f"Switch to game (100% HP). Capturing in {int(delay)}s...")
    cal_log(f"[calibrate] waiting {delay:.0f}s "
            f"(switch to game window at 100% HP)...")
    for remaining in range(int(round(delay)), 0, -1):
        cal_log(f"[calibrate] {remaining}...")
        time.sleep(1.0)

    notify("HP Calibrate", "Capturing screen...")
    try:
        screen_bgr = capture_full_screen_bgr()
    except Exception as e:
        cal_log(f"[calibrate] screenshot error: {e}")
        notify("HP Calibrate", "Screenshot failed")
        return 1

    match = match_template_multiscale(screen_bgr, template_bgr)
    cal_log(
        f"[calibrate] match score={match['score']:.4f} "
        f"scale={match['scale']:.2f} "
        f"at x={match['x']} y={match['y']} "
        f"w={match['w']} h={match['h']}"
    )

    if match["score"] < HP_MATCH_THRESHOLD:
        cal_log(f"[calibrate] score below {HP_MATCH_THRESHOLD}; aborting")
        notify("HP Calibrate", f"Low score: {match['score']:.2f}")
        return 1

    mx, my, mw, mh = match["x"], match["y"], match["w"], match["h"]
    crop_bgr = screen_bgr[my:my + mh, mx:mx + mw]
    crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB).tobytes()
    px = Pixels(mw, mh, crop_rgb)

    rect = hp_find_interior(px)
    if rect is not None:
        il, it, iw, ih = rect
        cal_log(f"[calibrate] interior via hp_find_interior: "
                f"+{il},+{it} {iw}x{ih}")
    else:
        rect = hp_bbox_interior(px)
        if rect is not None:
            il, it, iw, ih = rect
            cal_log(f"[calibrate] interior via hp_bbox_interior: "
                    f"+{il},+{it} {iw}x{ih}")
        else:
            direct = hp_analyze(px)
            if direct["percent"] is not None and direct["percent"] >= 90:
                il, it, iw, ih = 0, 0, mw, mh
                cal_log("[calibrate] matched rect used directly "
                        "(interior template)")
            else:
                cal_log(f"[calibrate] could not find interior: {direct}")
                notify("HP Calibrate", "Could not find interior")
                return 1

    abs_x = mx + il
    abs_y = my + it

    final_bgr = screen_bgr[abs_y:abs_y + ih, abs_x:abs_x + iw]
    final_rgb = cv2.cvtColor(final_bgr, cv2.COLOR_BGR2RGB).tobytes()
    final_sample = hp_analyze(Pixels(iw, ih, final_rgb))
    cal_log(f"[calibrate] final read: "
            f"{hp_format_sample(final_sample, verbose=True)}")
    if final_sample["percent"] is None or final_sample["percent"] < 90:
        cal_log("[calibrate] warning: final read not ~100% "
                "(make sure bar is full health)")

    loc = {"top": abs_y, "left": abs_x, "width": iw, "height": ih}
    try:
        cfg = save_hp_location(loc, player_name=player_name)
        cal_log(f"[calibrate] saved {HP_CONFIG_PATH}: {cfg}")
    except Exception as e:
        cal_log(f"[calibrate] save error: {e}")
        return 1

    notify("HP Calibrate",
           f"OK {iw}x{ih} @ ({abs_x},{abs_y}) "
           f"name={cfg.get('player')} score {match['score']:.2f}")
    return 0

def parse_geom(text):
    pos, size = text.strip().split()
    x, y = map(int, pos.split(','))
    w, h = map(int, size.split('x'))
    return x, y, w, h

def hp_calibrate(geom_text=None, player_name=None):
    if geom_text:
        x, y, w, h = parse_geom(geom_text)
    else:
        loc = load_hp_location()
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
            note = ("\n(note: used bright-fill bbox fallback; VERIFY with --once)")
    if rect is None:
        print("calibrate: could not find the interior "
              "(bar must be at full health).")
        return 1

    l, t, iw, ih = rect
    loc = {"top": y + t, "left": x + l, "width": iw, "height": ih}
    cfg = save_hp_location(loc, player_name=player_name)
    print(f"Interior relative to capture: x={l} y={t} width={iw} height={ih}")
    print(f"Saved {HP_CONFIG_PATH}: {cfg}")
    if note:
        print(note)
    return 0

#MQTT shares
class ChangeGate:
    def __init__(self, min_delta=SHARE_MIN_DELTA, heartbeat=SHARE_HEARTBEAT):
        self.min_delta = min_delta
        self.heartbeat = heartbeat
        self.last_pct = None
        self.last_status = None
        self.last_ts = 0.0

    def should_send(self, sample):
        now = time.time()
        pct = sample.get("percent")
        status = sample.get("status", "")
        if self.last_ts == 0.0:
            return True
        if (pct is None) != (self.last_pct is None):
            return True
        if pct is not None and self.last_pct is not None:
            if abs(pct - self.last_pct) >= self.min_delta:
                return True
        if status != self.last_status:
            return True
        if now - self.last_ts >= self.heartbeat:
            return True
        return False

    def mark_sent(self, sample):
        self.last_pct = sample.get("percent")
        self.last_status = sample.get("status", "")
        self.last_ts = time.time()

class HPSharer:
    def __init__(self, topic_prefix, player_name,
                 broker=MQTT_BROKER, port=MQTT_PORT):
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            raise RuntimeError("paho-mqtt required: pip install paho-mqtt")
        self.topic_prefix = topic_prefix
        self.player_name = player_name
        self.broker = broker
        self.port = port
        self._on_remote = None
        self._connected = threading.Event()

        client_id = f"hp-{player_name}-{uuid.uuid4().hex[:8]}"

        if hasattr(mqtt, "CallbackAPIVersion"):
            self.client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                protocol=mqtt.MQTTv311,
            )
        else:
            self.client = mqtt.Client(client_id=client_id,
                                      protocol=mqtt.MQTTv311)

        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def set_on_remote(self, cb):
        self._on_remote = cb

    def start(self):
        try:
            self.client.connect_async(self.broker, self.port, 60)
            self.client.loop_start()
            # Print a slow-connect warning without blocking the UI thread.
            def _warn_if_slow():
                if not self._connected.wait(timeout=10):
                    print(f"[hp-share] warning: not connected after 10s to "
                        f"{self.broker}", flush=True)
            threading.Thread(target=_warn_if_slow, daemon=True).start()
        except Exception as e:
            print(f"[hp-share] start error: {e}", flush=True)

    def stop(self):
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        try:
            ok = (int(reason_code) == 0)
        except Exception:
            ok = (reason_code == 0)
        if ok:
            topic = f"{self.topic_prefix}/+"
            client.subscribe(topic, qos=0)
            self._connected.set()
            print(f"[hp-share] connected to {self.broker}, "
                  f"subscribed to {topic}", flush=True)
        else:
            print(f"[hp-share] connect failed rc={reason_code}", flush=True)

    def _on_message(self, client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return
        if data.get("id") == self.player_name:
            return
        if self._on_remote:
            try:
                self._on_remote(data.get("id", "?"), data)
            except Exception:
                pass

    def publish(self, sample):
        topic = f"{self.topic_prefix}/{self.player_name}"
        payload = {
            "id": self.player_name,
            "pct": sample.get("percent"),
            "temp": sample.get("temporary"),
            "wither": sample.get("wither"),
            "status": sample.get("status", ""),
            "ts": time.time(),
        }
        try:
            self.client.publish(topic, json.dumps(payload), qos=0)
        except Exception:
            pass

def run_fake_publisher(name, group, broker=MQTT_BROKER, port=MQTT_PORT):
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        print("paho-mqtt required: pip install paho-mqtt")
        return 1

    client_id = f"fake-{name}-{uuid.uuid4().hex[:8]}"
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
    else:
        client = mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311)

    try:
        client.connect(broker, port, 60)
    except Exception as e:
        print(f"[fake {name}] connect error: {e}", flush=True)
        return 1

    client.loop_start()
    topic = f"{group}/{name}"
    print(f"[fake {name}] publishing to {topic} via {broker}", flush=True)

    hp = 100.0
    try:
        while True:
            hp -= random.uniform(2.0, 8.0)
            if hp < 5.0:
                hp = 100.0
            hp = round(hp, 1)
            payload = {
                "id": name, "pct": hp, "temp": 0, "wither": 0,
                "status": f"Health {hp}%", "ts": time.time(),
            }
            client.publish(topic, json.dumps(payload), qos=0)
            print(f"[fake {name}] {hp}%", flush=True)
            time.sleep(2.0)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass
    return 0

#Overlay
overlay_players = {}   # name -> {"pct", "status", "ts"}
overlay_lock = threading.Lock()
overlay_app = None     # HPOverlay instance once created
hp_toggled_off = False   # toggled by '-' key: pauses HP read + publish + overlay + prints

def overlay_update_player(name, data):
    if not name:
        return
    with overlay_lock:
        overlay_players[name] = {
            "pct": data.get("pct"),
            "status": data.get("status", ""),
            "ts": time.time(),
        }
    if overlay_app is not None:
        overlay_app.schedule_redraw()
        overlay_app.apply_visibility()   # NEW — show immediately on first message


def overlay_prune_stale():
    """Remove players not seen for OVERLAY_STALE_SEC seconds."""
    now = time.time()
    removed = False
    with overlay_lock:
        stale = [n for n, d in overlay_players.items()
                 if now - d.get("ts", 0) > OVERLAY_STALE_SEC]
        for n in stale:
            del overlay_players[n]
            removed = True
    if removed and overlay_app is not None:
        overlay_app.schedule_redraw()

def _rgb(rgb255, alpha):
    """Convert an (R, G, B) 0-255 tuple + alpha (0-1) to Cairo's 0-1 RGBA."""
    return (rgb255[0] / 255.0, rgb255[1] / 255.0, rgb255[2] / 255.0, alpha)

def _overlay_pct_text(pct):
    """Format HP for the overlay: '100%', '83.6%', or '—' when unknown."""
    if pct is None:
        return "—"
    s = f"{pct:.1f}"
    if s.endswith(".0"):
        s = s[:-2]
    return s + "%"

class HPOverlay:
    def __init__(self):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import Gtk, Gdk, GLib, GtkLayerShell
        import cairo

        self.Gtk = Gtk
        self.Gdk = Gdk
        self.GLib = GLib
        self.GtkLayerShell = GtkLayerShell
        self.cairo = cairo

        self.window = Gtk.Window()
        self.window.set_decorated(False)
        self.window.set_resizable(False)
        self.window.set_accept_focus(False)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)

        screen = self.window.get_screen()
        visual = screen.get_rgba_visual()
        if visual:
            self.window.set_visual(visual)
        self.window.set_app_paintable(True)

        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_namespace(self.window, "hp-overlay")
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.TOP)
        # LEFT + TOP only — no BOTTOM anchor. Surface shrinks to content.
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.LEFT,
                                 OVERLAY_MARGIN_LEFT)
        GtkLayerShell.set_keyboard_mode(self.window,
                                        GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_exclusive_zone(self.window, 0)

        self.panel_w = (OVERLAY_BAR_WIDTH + OVERLAY_PCT_GAP + OVERLAY_PCT_WIDTH
                        + OVERLAY_PADDING * 2)
        self._last_panel_h = -1
        self._monitor_h = self._get_monitor_height()

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self.panel_w, 1)
        self.area.connect("draw", self._on_draw)
        self.window.add(self.area)

        self.window.connect("realize", self._on_realize)
        self.window.show_all()

        self._visible = True
        self.GLib.timeout_add(500, self._focus_poll)

    def _get_monitor_height(self):
        try:
            display = self.Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            return monitor.get_geometry().height
        except Exception:
            return 1080

    def _on_realize(self, widget):
        try:
            gdk_window = self.window.get_window()
            if gdk_window:
                empty = self.cairo.Region()
                gdk_window.input_shape_combine_region(empty, 0, 0)
        except Exception as e:
            print(f"[overlay] clickthrough setup failed: {e}", flush=True)

    def _focus_poll(self):
        try:
            self._apply_visibility()
        except Exception:
            pass
        return True

    def apply_visibility(self):
        """Thread-safe public wrapper — call from any thread."""
        try:
            self.GLib.idle_add(self._idle_visibility)
        except Exception:
            pass

    def _idle_visibility(self):
        try:
            self._apply_visibility()
        except Exception:
            pass
        return False

    def _apply_visibility(self):
        want = (not OVERLAY_HIDE_WHEN_UNFOCUSED) or bool(game_is_focused)
        want = want and (not hp_toggled_off)
        with overlay_lock:
            want = want and bool(overlay_players)
        if want != self._visible:
            self._visible = want
            if want:
                self.window.show_all()
                self.area.queue_draw()
            else:
                self.window.hide()

    def schedule_redraw(self):
        try:
            self.GLib.idle_add(self._do_redraw)
        except Exception:
            pass

    def _do_redraw(self):
        try:
            self.area.queue_draw()
        except Exception:
            pass
        return False

    def _on_draw(self, widget, cr):
        try:
            self._draw(widget, cr)
        except Exception as e:
            print(f"[overlay] draw error: {e}", flush=True)
        return False

    def _rounded_rect(self, cr, x, y, w, h, r):
        r = min(r, w / 2.0, h / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def _draw(self, widget, cr):
        if hp_toggled_off:
            return
        if OVERLAY_HIDE_WHEN_UNFOCUSED and not game_is_focused:
            return

        with overlay_lock:
            players = dict(overlay_players)

        if not players:
            return

        sorted_players = sorted(players.items(), key=lambda x: x[0])
        num = len(sorted_players)

        row_h = OVERLAY_NAME_HEIGHT + OVERLAY_NAME_GAP + OVERLAY_BAR_HEIGHT
        content_h = num * row_h + max(0, num - 1) * OVERLAY_ROW_GAP
        panel_w = self.panel_w
        panel_h = content_h + OVERLAY_PADDING * 2

        # Resize surface to content; centre vertically via TOP margin
        if panel_h != self._last_panel_h:
            self._last_panel_h = panel_h
            self.area.set_size_request(panel_w, panel_h)
            if self._monitor_h:
                top_margin = max(0, (self._monitor_h - panel_h) // 2)
                self.GtkLayerShell.set_margin(
                    self.window, self.GtkLayerShell.Edge.TOP, top_margin)

        # Panel background at y=0 (no y_offset — surface is content-sized)
        cr.set_source_rgba(0.08, 0.08, 0.10, OVERLAY_PANEL_ALPHA)
        self._rounded_rect(cr, 0, 0, panel_w, panel_h, OVERLAY_PANEL_RADIUS)
        cr.fill()

        seg_total = OVERLAY_BAR_WIDTH - 4 * OVERLAY_SEGMENT_GAP
        seg_w = seg_total / 5.0
        cairo = self.cairo

        for idx, (name, data) in enumerate(sorted_players):
            row_y = OVERLAY_PADDING + idx * (row_h + OVERLAY_ROW_GAP)

            cr.set_source_rgba(1, 1, 1, 1)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                                cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12)
            cr.move_to(OVERLAY_PADDING, row_y + OVERLAY_NAME_HEIGHT - 3)
            cr.show_text(name)

            bar_y = row_y + OVERLAY_NAME_HEIGHT + OVERLAY_NAME_GAP
            pct = data.get("pct")

            if pct is None:
                fill_rgb = OVERLAY_COLOR_HIGH
            elif pct <= OVERLAY_LOW_THRESHOLD:
                fill_rgb = OVERLAY_COLOR_LOW
            elif pct <= OVERLAY_MID_THRESHOLD:
                fill_rgb = OVERLAY_COLOR_MID
            else:
                fill_rgb = OVERLAY_COLOR_HIGH
            fill_color = _rgb(fill_rgb, OVERLAY_BAR_ALPHA)

            for i in range(5):
                seg_x = OVERLAY_PADDING + i * (seg_w + OVERLAY_SEGMENT_GAP)

                cr.set_source_rgba(0.32, 0.32, 0.35, OVERLAY_BAR_ALPHA)
                self._rounded_rect(cr, seg_x, bar_y, seg_w, OVERLAY_BAR_HEIGHT,
                                   OVERLAY_BAR_RADIUS)
                cr.fill()

                filled_frac = 0.0
                if pct is not None:
                    seg_start_pct = i * 20
                    seg_end_pct = (i + 1) * 20
                    if pct >= seg_end_pct:
                        filled_frac = 1.0
                    elif pct > seg_start_pct:
                        filled_frac = (pct - seg_start_pct) / 20.0

                if filled_frac > 0:
                    cr.set_source_rgba(*fill_color)
                    self._rounded_rect(cr, seg_x, bar_y,
                                       seg_w * filled_frac,
                                       OVERLAY_BAR_HEIGHT, OVERLAY_BAR_RADIUS)
                    cr.fill()

            pct_text = _overlay_pct_text(pct)
            cr.set_source_rgba(1, 1, 1, 1)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                                cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12)
            ext = cr.text_extents(pct_text)
            text_x = OVERLAY_PADDING + OVERLAY_BAR_WIDTH + OVERLAY_PCT_GAP
            text_y = (bar_y + (OVERLAY_BAR_HEIGHT - ext.height) / 2
                      - ext.y_bearing)
            cr.move_to(text_x, text_y)
            cr.show_text(pct_text)

    def run(self):
        self.Gtk.main()

def _overlay_prune_loop():
    while True:
        time.sleep(2.0)
        try:
            overlay_prune_stale()
        except Exception:
            pass

### --- HP MONITOR LOOP ---
def run_health_monitor_loop(sharer=None, gate=None):
    global game_is_focused
    loc = load_hp_location()
    print(f"[hp] interior monitor: ({loc['left']},{loc['top']}) "
          f"{loc['width']}x{loc['height']} every {HP_POLL_INTERVAL}s", flush=True)

    next_time = time.monotonic()
    was_paused = False
    while True:
        new_loc = load_hp_location()
        if new_loc != loc:
            loc = new_loc
            print(f"[hp] location updated: {loc}", flush=True)

        try:
            if hp_toggled_off:
                if not was_paused:
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                          f"HP paused (press - to resume)", flush=True)
                    was_paused = True
                # skip capture/publish entirely
            elif game_is_focused:
                if was_paused:
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                          f"HP resumed", flush=True)
                    was_paused = False
                pixels = hp_capture_region(
                    loc['left'], loc['top'], loc['width'], loc['height'])
                if pixels is not None:
                    if pixels.width != loc['width'] or pixels.height != loc['height']:
                        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                              f"capture size {pixels.width}x{pixels.height} "
                              f"!= region {loc['width']}x{loc['height']}",
                              flush=True)
                    else:
                        sample = hp_analyze(pixels)
                        print(hp_format_sample(sample, verbose=HP_VERBOSE),
                              flush=True)
                        if sharer and gate and gate.should_send(sample):
                            sharer.publish(sample)
                            gate.mark_sent(sample)
                else:
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                          f"grim capture failed", flush=True)
            else:
                if was_paused:
                    was_paused = False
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

### --- ARG PARSING & MAIN ---
def _get_flag(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return default

if __name__ == "__main__":
    args = sys.argv[1:]

    cfg_now = load_hp_config()

    player = _get_flag(args, "--player", cfg_now.get("player") or PLAYER_NAME)
    group = _get_flag(args, "--group", SHARE_TOPIC_PREFIX)
    broker = _get_flag(args, "--broker", MQTT_BROKER)
    no_share = "--no-share" in args
    no_overlay = "--no-overlay" in args
    calibrate_name = _get_flag(args, "--name")

    if "--calibrate-match" in args:
        tpath = _get_flag(args, "--template")
        sys.exit(calibrate_from_template(tpath, player_name=calibrate_name))

    if "--calibrate" in args:
        i = args.index("--calibrate")
        geom = None
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            geom = args[i + 1]
        sys.exit(hp_calibrate(geom, player_name=calibrate_name))

    if "--once" in args:
        loc = load_hp_location()
        pixels = hp_capture_region(
            loc['left'], loc['top'], loc['width'], loc['height']
        )
        if pixels is None:
            print("capture failed")
            sys.exit(1)
        sample = hp_analyze(pixels)
        print(hp_format_sample(sample, verbose=True))
        sys.exit(0)

    if "--fake" in args:
        i = args.index("--fake")
        fake_name = "FakePlayer"
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            fake_name = args[i + 1]
        sys.exit(run_fake_publisher(fake_name, group, broker, MQTT_PORT))

    load_templates()

    # Overlay (before MQTT so state exists when messages arrive)
    overlay_app_instance = None
    if OVERLAY_ENABLED and not no_overlay and not no_share:
        try:
            overlay_app_instance = HPOverlay()
            overlay_app = overlay_app_instance
            print("[overlay] initialized (GTK + gtk-layer-shell)", flush=True)
            threading.Thread(target=_overlay_prune_loop, daemon=True).start()
        except Exception as e:
            print(f"[overlay] disabled: {e}", flush=True)
            overlay_app_instance = None

    sharer = None
    gate = ChangeGate()
    if SHARE_ENABLED and not no_share:
        try:
            sharer = HPSharer(group, player, broker=broker, port=MQTT_PORT)

            def on_remote(sender_id, data):
                if overlay_app_instance is not None:
                    overlay_update_player(sender_id, data)
                if hp_toggled_off:
                    return
                sample = {
                    "percent": data.get("pct"),
                    "status": data.get("status", ""),
                    "temporary": data.get("temp"),
                    "wither": data.get("wither"),
                }
                print(hp_format_sample(sample, verbose=HP_VERBOSE,
                                       sender=sender_id), flush=True)

            sharer.set_on_remote(on_remote)
            sharer.start()
        except Exception as e:
            print(f"[hp-share] disabled: {e}", flush=True)
            sharer = None

    threading.Thread(target=check_game_focus_loop, daemon=True).start()
    threading.Thread(target=run_letter_macro_loop, daemon=True).start()
    threading.Thread(target=listen_to_keys, daemon=True).start()
    threading.Thread(target=run_health_monitor_loop,
                     args=(sharer, gate), daemon=True).start()

    try:
        if overlay_app_instance is not None:
            overlay_app_instance.run()   # Gtk.main()
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if sharer:
            sharer.stop()