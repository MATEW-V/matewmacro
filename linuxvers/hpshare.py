#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Windows HP bar reader + MQTT sharing + draggable HP overlay.

Deps: pip install opencv-python paho-mqtt pillow

Calibrate once (100% HP, hp_template.png next to this file):
    python thisfile.py --calibrate-match --name Alice

Run normally:
    python thisfile.py
    python thisfile.py --no-overlay
    python thisfile.py --fake Bob

Overlay controls:
    Left-drag       move (position saved to hp_config.json)
    Right-click     toggle click-through
    Hidden when Roblox is not the active window
"""

import os
import sys
import json
import time
import math
import uuid
import random
import ctypes
from ctypes import wintypes
import threading

import cv2
import numpy as np

try:
    import tkinter as tk
except ImportError:
    print("ERROR: tkinter not available.")
    sys.exit(1)

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("ERROR: Pillow not installed. Run: pip install pillow")
    sys.exit(1)


# DPI awareness for correct screen coordinates
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


### --- CONFIG ---
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

HP_BAR_LOCATION = {"top": 400, "left": 500, "width": 470, "height": 26}
HP_CONFIG_PATH = os.path.join(SCRIPT_DIR, "hp_config.json")
HP_TEMPLATE_PATH = os.path.join(SCRIPT_DIR, "hp_template.png")
HP_CALIBRATE_DELAY = 10.0
HP_MATCH_THRESHOLD = 0.70
HP_MATCH_SCALES = np.arange(0.50, 2.05, 0.05)

HP_POLL_INTERVAL = 2.0
HP_VERBOSE = True

SHARE_ENABLED = True
SHARE_TOPIC_PREFIX = "hp-sharing/Kx6mZ9rw20yG"
PLAYER_NAME = "MATEW"
MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
SHARE_MIN_DELTA = 0.5
SHARE_HEARTBEAT = 2.0

OVERLAY_ENABLED = True
OVERLAY_HIDE_WHEN_UNFOCUSED = True

OVERLAY_BAR_WIDTH = 230
OVERLAY_BAR_HEIGHT = 14
OVERLAY_SEGMENT_GAP = 2
OVERLAY_NAME_HEIGHT = 16
OVERLAY_NAME_GAP = 4
OVERLAY_ROW_GAP = 8
OVERLAY_PADDING = 10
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

# Fixed window size — content drawn top-left, rest fully transparent
OVERLAY_WINDOW_W = 400
OVERLAY_WINDOW_H = 600

game_is_focused = False
overlay_players = {}
overlay_lock = threading.Lock()
overlay_app = None


### --- WIN32 ---
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

class _BMIH(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]

class _BMI(ctypes.Structure):
    _fields_ = [("bmiHeader", _BMIH), ("bmiColors", wintypes.DWORD * 3)]

class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC,
    ctypes.POINTER(_POINT), ctypes.POINTER(_SIZE),
    wintypes.HDC, ctypes.POINTER(_POINT),
    wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.GdiFlush.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(_BMI), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP


### --- CONFIG I/O ---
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
                if "overlay_pos" in data:
                    cfg["overlay_pos"] = data["overlay_pos"]
    except Exception:
        pass
    return cfg


def save_hp_config(cfg):
    try:
        with open(HP_CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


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


### --- SCREEN CAPTURE ---
class Pixels:
    __slots__ = ("width", "height", "rgb")
    def __init__(self, width, height, rgb):
        self.width = width
        self.height = height
        self.rgb = rgb


def capture_bgra(x, y, w, h):
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        return None
    mem_dc = dib = old = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not mem_dc:
            return None
        bmi = _BMI()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(
            screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0
        )
        if not dib or not bits.value:
            return None
        old = gdi32.SelectObject(mem_dc, dib)
        if not old or old == ctypes.c_void_p(-1).value:
            return None
        if not gdi32.BitBlt(mem_dc, 0, 0, w, h, screen_dc, x, y,
                            0x00CC0020 | 0x40000000):
            return None
        gdi32.GdiFlush()
        buf = (ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)
        bgra = bytes(buf)
        return (w, h, bgra)
    except Exception:
        return None
    finally:
        if old and old != ctypes.c_void_p(-1).value:
            gdi32.SelectObject(mem_dc, old)
        if dib:
            gdi32.DeleteObject(dib)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)


def capture_region_rgb(x, y, w, h):
    res = capture_bgra(x, y, w, h)
    if res is None:
        return None
    w, h, bgra = res
    rgb = bytearray(w * h * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    return Pixels(w, h, bytes(rgb))


def capture_full_screen_bgr():
    vx = user32.GetSystemMetrics(76)
    vy = user32.GetSystemMetrics(77)
    vw = user32.GetSystemMetrics(78)
    vh = user32.GetSystemMetrics(79)
    res = capture_bgra(vx, vy, vw, vh)
    if res is None:
        return None
    w, h, bgra = res
    arr = np.frombuffer(bgra, dtype=np.uint8).reshape(h, w, 4)
    bgr = arr[:, :, :3].copy()
    return (vx, vy, bgr)


### --- FOCUS ---
def is_roblox_focused():
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if "roblox" in buf.value.lower():
            return True
        user32.GetClassNameW(hwnd, buf, 256)
        cls = buf.value.lower()
        if "roblox" in cls or cls == "windowsclient":
            return True
        return False
    except Exception:
        return False


def focus_monitor_loop():
    global game_is_focused
    while True:
        try:
            game_is_focused = is_roblox_focused()
        except Exception:
            game_is_focused = False
        time.sleep(1.0)


### --- HP ANALYZER (identical port from C#) ---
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


HP_UNKNOWN = {"percent": None, "status": "Health bar hidden or not detected."}


def _fmt_pct(percent):
    text = f"{percent:.1f}"
    return text[:-2] if text.endswith(".0") else text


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


### --- CALIBRATION ---
def match_template_multiscale(screen_bgr, template_bgr, scales=None):
    if scales is None:
        scales = HP_MATCH_SCALES
    screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_bgr, cv2.COLOR_BGR2GRAY)
    sh, sw = screen_gray.shape[:2]
    th0, tw0 = template_gray.shape[:2]
    best = {"score": -1.0, "scale": 1.0, "x": 0, "y": 0, "w": tw0, "h": th0}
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
        print(f"[calibrate] ERROR: template not found: {tpath}")
        return 1
    template_bgr = cv2.imread(tpath, cv2.IMREAD_COLOR)
    if template_bgr is None:
        print(f"[calibrate] ERROR: cannot read template: {tpath}")
        return 1
    if player_name:
        print(f"[calibrate] setting player name: {player_name}")
    if delay is None:
        delay = HP_CALIBRATE_DELAY
    print(f"[calibrate] waiting {delay:.0f}s "
          f"(switch to Roblox at 100% HP)...")
    for remaining in range(int(round(delay)), 0, -1):
        print(f"[calibrate] {remaining}...")
        time.sleep(1.0)
    print("[calibrate] capturing screen...")
    cap = capture_full_screen_bgr()
    if cap is None:
        print("[calibrate] screenshot failed")
        return 1
    vx, vy, screen_bgr = cap
    print(f"[calibrate] captured {screen_bgr.shape[1]}x{screen_bgr.shape[0]} "
          f"at ({vx},{vy})")
    match = match_template_multiscale(screen_bgr, template_bgr)
    print(f"[calibrate] match score={match['score']:.4f} "
          f"scale={match['scale']:.2f} "
          f"at x={match['x']} y={match['y']} "
          f"w={match['w']} h={match['h']}")
    if match["score"] < HP_MATCH_THRESHOLD:
        print(f"[calibrate] score below {HP_MATCH_THRESHOLD}; aborting")
        return 1
    mx, my, mw, mh = match["x"], match["y"], match["w"], match["h"]
    crop_bgr = screen_bgr[my:my + mh, mx:mx + mw]
    crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB).tobytes()
    px = Pixels(mw, mh, crop_rgb)
    rect = hp_find_interior(px)
    if rect is not None:
        il, it, iw, ih = rect
        print(f"[calibrate] interior: +{il},+{it} {iw}x{ih}")
    else:
        rect = hp_bbox_interior(px)
        if rect is not None:
            il, it, iw, ih = rect
            print(f"[calibrate] interior (bbox): +{il},+{it} {iw}x{ih}")
        else:
            direct = hp_analyze(px)
            if direct["percent"] is not None and direct["percent"] >= 90:
                il, it, iw, ih = 0, 0, mw, mh
                print("[calibrate] matched rect used directly")
            else:
                print(f"[calibrate] could not find interior: {direct}")
                return 1
    abs_x = vx + mx + il
    abs_y = vy + my + it
    final_bgr = screen_bgr[my + it:my + it + ih, mx + il:mx + il + iw]
    final_rgb = cv2.cvtColor(final_bgr, cv2.COLOR_BGR2RGB).tobytes()
    final_sample = hp_analyze(Pixels(iw, ih, final_rgb))
    print(f"[calibrate] final read: "
          f"{hp_format_sample(final_sample, verbose=True)}")
    if final_sample["percent"] is None or final_sample["percent"] < 90:
        print("[calibrate] warning: final read not ~100% "
              "(make sure bar is full health)")
    loc = {"top": abs_y, "left": abs_x, "width": iw, "height": ih}
    cfg = save_hp_location(loc, player_name=player_name)
    print(f"[calibrate] saved {HP_CONFIG_PATH}: {cfg}")
    return 0


### --- MQTT ---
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
                client_id=client_id, protocol=mqtt.MQTTv311)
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
            def _warn():
                if not self._connected.wait(timeout=10):
                    print(f"[hp-share] warning: not connected after 10s "
                          f"to {self.broker}", flush=True)
            threading.Thread(target=_warn, daemon=True).start()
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
            client_id=client_id, protocol=mqtt.MQTTv311)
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


### --- OVERLAY ---
def _overlay_pct_text(pct):
    if pct is None:
        return "—"
    s = f"{pct:.1f}"
    if s.endswith(".0"):
        s = s[:-2]
    return s + "%"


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


def overlay_prune_stale():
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


class HPOverlay:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("HP Overlay")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)

        self.panel_w = (OVERLAY_BAR_WIDTH + OVERLAY_PCT_GAP
                        + OVERLAY_PCT_WIDTH + OVERLAY_PADDING * 2)
        init_pos = self._initial_pos()
        self.root.geometry(
            f"{OVERLAY_WINDOW_W}x{OVERLAY_WINDOW_H}+{init_pos[0]}+{init_pos[1]}"
        )

        self.canvas = tk.Canvas(self.root, bg="black",
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.root.update_idletasks()
        self.hwnd = self._get_hwnd()

        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x80000
        WS_EX_TOOLWINDOW = 0x80
        WS_EX_NOACTIVATE = 0x08000000
        ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex)

        self.clickthrough = False
        self.drag_start = None
        self.window_start = None
        self._visible = True
        self._dirty = True

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_right_click)

        self._draw_font = self._load_fonts()
        self.root.after(100, self._redraw_tick)
        self.root.after(500, self._focus_tick)
        self.root.after(2000, self._prune_tick)
        self._render()

    def _load_fonts(self):
        for name in ("segoeuib.ttf", "arialbd.ttf"):
            try:
                return ImageFont.truetype(name, 12)
            except Exception:
                continue
        return ImageFont.load_default()

    def _get_hwnd(self):
        hwnd = self.root.winfo_id()
        parent = user32.GetAncestor(hwnd, 2)
        return parent or hwnd

    def _initial_pos(self):
        cfg = load_hp_config()
        pos = cfg.get("overlay_pos")
        if isinstance(pos, list) and len(pos) == 2:
            try:
                return (int(pos[0]), int(pos[1]))
            except Exception:
                pass
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        return (16, sh // 2 - 100)

    def _on_press(self, event):
        self.drag_start = (event.x_root, event.y_root)
        self.window_start = (self.root.winfo_rootx(), self.root.winfo_rooty())

    def _on_drag(self, event):
        if self.drag_start is None:
            return
        dx = event.x_root - self.drag_start[0]
        dy = event.y_root - self.drag_start[1]
        self.root.geometry(f"+{self.window_start[0] + dx}+{self.window_start[1] + dy}")

    def _on_release(self, event):
        if self.drag_start is None:
            return
        pos = (self.root.winfo_rootx(), self.root.winfo_rooty())
        self.drag_start = None
        try:
            cfg = load_hp_config()
            cfg["overlay_pos"] = list(pos)
            save_hp_config(cfg)
        except Exception:
            pass

    def _on_right_click(self, event):
        self._toggle_clickthrough()

    def _toggle_clickthrough(self):
        if not self.hwnd:
            return
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x80000
        WS_EX_TRANSPARENT = 0x20
        ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        if self.clickthrough:
            ex &= ~WS_EX_TRANSPARENT
            self.clickthrough = False
            print("[overlay] unlocked (draggable)", flush=True)
        else:
            ex |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            self.clickthrough = True
            print("[overlay] locked (click-through)", flush=True)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex)

    def _focus_tick(self):
        try:
            want = (not OVERLAY_HIDE_WHEN_UNFOCUSED) or bool(game_is_focused)
            if want != self._visible:
                self._visible = want
                if want:
                    self.root.deiconify()
                else:
                    self.root.withdraw()
        except Exception:
            pass
        self.root.after(500, self._focus_tick)

    def _redraw_tick(self):
        if self._dirty:
            self._dirty = False
            try:
                self._render()
            except Exception as e:
                print(f"[overlay] draw error: {e}", flush=True)
        self.root.after(100, self._redraw_tick)

    def _prune_tick(self):
        overlay_prune_stale()
        self.root.after(2000, self._prune_tick)

    def schedule_redraw(self):
        self._dirty = True

    def _render(self):
        with overlay_lock:
            players = dict(overlay_players)

        W, H = OVERLAY_WINDOW_W, OVERLAY_WINDOW_H
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        if not players:
            self._update_layered(img)
            return

        sorted_players = sorted(players.items(), key=lambda x: x[0])
        num = len(sorted_players)

        row_h = OVERLAY_NAME_HEIGHT + OVERLAY_NAME_GAP + OVERLAY_BAR_HEIGHT
        content_h = num * row_h + max(0, num - 1) * OVERLAY_ROW_GAP
        panel_w = self.panel_w
        panel_h = content_h + OVERLAY_PADDING * 2

        panel_alpha = int(OVERLAY_PANEL_ALPHA * 255)
        draw.rounded_rectangle(
            (0, 0, panel_w, panel_h),
            radius=OVERLAY_PANEL_RADIUS,
            fill=(20, 20, 26, panel_alpha)
        )

        font = self._draw_font
        seg_total = OVERLAY_BAR_WIDTH - 4 * OVERLAY_SEGMENT_GAP
        seg_w = seg_total / 5.0
        bar_alpha = int(OVERLAY_BAR_ALPHA * 255)
        grey = (82, 82, 90, bar_alpha)

        for idx, (name, data) in enumerate(sorted_players):
            row_y = OVERLAY_PADDING + idx * (row_h + OVERLAY_ROW_GAP)
            draw.text((OVERLAY_PADDING, row_y), name,
                      fill=(255, 255, 255, 255), font=font)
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
            fill_color = (fill_rgb[0], fill_rgb[1], fill_rgb[2], bar_alpha)

            for i in range(5):
                seg_x = OVERLAY_PADDING + i * (seg_w + OVERLAY_SEGMENT_GAP)
                draw.rectangle(
                    (seg_x, bar_y, seg_x + seg_w, bar_y + OVERLAY_BAR_HEIGHT),
                    fill=grey)
                filled_frac = 0.0
                if pct is not None:
                    seg_start = i * 20
                    seg_end = (i + 1) * 20
                    if pct >= seg_end:
                        filled_frac = 1.0
                    elif pct > seg_start:
                        filled_frac = (pct - seg_start) / 20.0
                if filled_frac > 0:
                    fw = seg_w * filled_frac
                    draw.rectangle(
                        (seg_x, bar_y,
                         seg_x + fw, bar_y + OVERLAY_BAR_HEIGHT),
                        fill=fill_color)

            pct_text = _overlay_pct_text(pct)
            draw.text(
                (OVERLAY_PADDING + OVERLAY_BAR_WIDTH + OVERLAY_PCT_GAP,
                 bar_y + (OVERLAY_BAR_HEIGHT - 12) // 2),
                pct_text, fill=(255, 255, 255, 255), font=font)

        self._update_layered(img)

    def _update_layered(self, img):
        w, h = img.size
        rgba = np.array(img)
        alpha = rgba[:, :, 3].astype(np.float32) / 255.0
        bgra = np.empty_like(rgba)
        bgra[:, :, 0] = (rgba[:, :, 2] * alpha).astype(np.uint8)
        bgra[:, :, 1] = (rgba[:, :, 1] * alpha).astype(np.uint8)
        bgra[:, :, 2] = (rgba[:, :, 0] * alpha).astype(np.uint8)
        bgra[:, :, 3] = rgba[:, :, 3]
        bgra_bytes = bgra.tobytes()

        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = _BMI()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(
            screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, bgra_bytes, len(bgra_bytes))
        old = gdi32.SelectObject(mem_dc, dib)

        pt_src = _POINT(0, 0)
        size = _SIZE(w, h)
        blend = ctypes.create_string_buffer(4)
        blend[0] = 0
        blend[1] = 0
        blend[2] = 255
        blend[3] = 1
        user32.UpdateLayeredWindow(
            self.hwnd, screen_dc, None, ctypes.byref(size),
            mem_dc, ctypes.byref(pt_src), 0, blend, 0x02)

        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(dib)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)

    def run(self):
        self.root.mainloop()


### --- HP MONITOR LOOP ---
def run_health_monitor_loop(sharer=None, gate=None):
    loc = load_hp_location()
    print(f"[hp] monitor: ({loc['left']},{loc['top']}) "
          f"{loc['width']}x{loc['height']} every {HP_POLL_INTERVAL}s", flush=True)
    next_time = time.monotonic()
    while True:
        new_loc = load_hp_location()
        if new_loc != loc:
            loc = new_loc
            print(f"[hp] location updated: {loc}", flush=True)
        try:
            if game_is_focused:
                pixels = capture_region_rgb(
                    loc['left'], loc['top'], loc['width'], loc['height'])
                if pixels is not None:
                    if (pixels.width != loc['width']
                            or pixels.height != loc['height']):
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
                          f"capture failed", flush=True)
            else:
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                      f"Waiting for Roblox...", flush=True)
        except Exception as exc:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  HP error: {exc}",
                  flush=True)
        next_time += HP_POLL_INTERVAL
        now = time.monotonic()
        if next_time < now:
            next_time = now + HP_POLL_INTERVAL
        time.sleep(max(0.0, next_time - now))


### --- MAIN ---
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

    if "--once" in args:
        loc = load_hp_location()
        pixels = capture_region_rgb(
            loc['left'], loc['top'], loc['width'], loc['height'])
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

    overlay_instance = None
    if OVERLAY_ENABLED and not no_overlay and not no_share:
        try:
            overlay_instance = HPOverlay()
            overlay_app = overlay_instance
            print("[overlay] initialized", flush=True)
        except Exception as e:
            print(f"[overlay] disabled: {e}", flush=True)
            overlay_instance = None

    sharer = None
    gate = ChangeGate()
    if SHARE_ENABLED and not no_share:
        try:
            sharer = HPSharer(group, player, broker=broker, port=MQTT_PORT)

            def on_remote(sender_id, data):
                if overlay_instance is not None:
                    overlay_update_player(sender_id, data)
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

    threading.Thread(target=focus_monitor_loop, daemon=True).start()
    threading.Thread(target=run_health_monitor_loop,
                     args=(sharer, gate), daemon=True).start()

    try:
        if overlay_instance is not None:
            overlay_instance.run()
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if sharer:
            sharer.stop()