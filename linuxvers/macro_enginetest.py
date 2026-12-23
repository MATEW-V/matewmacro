import os
import json
import time
import atexit
import traceback
import subprocess
import threading
from collections import deque
import cv2
import numpy as np
from evdev import InputDevice, UInput, ecodes, list_devices

### --- CONFIGURATION & PATHS ---
TARGET_GAME_CLASS = "org.vinegarhq.Sober"
TARGET_KEYBOARD_NAME = "Gamakay TK75"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_FOLDER = os.path.join(SCRIPT_DIR, "letter_templates")
TINT_DEBUG_FOLDER = os.path.join(SCRIPT_DIR, "tint_debug")

SLOT1_LOCATION = {"top": 260, "left": 865, "width": 35, "height": 80}

DETECTION_THRESHOLD = 0.85
MIN_BRIGHTNESS = 10
FAST_POLL = 0.05
KEY_DELAY = 0.10
is_typing = False
game_is_focused = False
miss_requested = False
templates = []

### --- TINT DETECTOR CONFIG ---
TINT_SCAN_REGION = {"left": 830, "top": 350, "width": 250, "height": 250}

LAG = 3              # compare against the mask N frames ago
CONFIRM = 1          # consecutive frames over a threshold (use 2 if misfires return)
REARM_DELAY = 0.3    # after firing, re-arm once things are quiet and this long has passed
REARM_TIMEOUT = 2.0  # re-arm anyway after this many seconds
TINT_COOLDOWN = 1.0
PRESS_GAP = 0.01     # seconds between right-click down/up, up -> F, F down/up. Try 0.005 to shave ~10 ms.

TINT_DRY_RUN = False         # True = log "WOULD FIRE" but press nothing
TINT_DEBUG = True            # print rise values / suppressions while playing
TINT_SAVE_FRAMES = True      # save a folder (before / now / mask / times / history) every time it fires
TINT_SAVE_MAX = 200          # stop saving after this many fires
TINT_SAVE_HISTORY = 12       # frames of history saved per fire (<= LAG+1 turns it off)
MISS_KEY = ecodes.KEY_F9     # press when it SHOULD have fired and didn't: saves the last ~1.5 s of frames + per-frame scores
MISS_BUFFER_FRAMES = 150     # frames kept for that capture (~1.5 s at ~100 fps, ~28 MB of RAM)

# ctag: template match of ctag.png in a fixed screen region (background thread, same system as the letter macro)
CTAG_LOCATION = {"left": 938, "top": 106, "width": 45, "height": 49}   # absolute screen coords, >= ctag.png size
CTAG_TEMPLATE = os.path.join(TEMPLATE_FOLDER, "ctag.png")
CTAG_ENABLED = True          # compute + log the score on every fire
CTAG_REQUIRE = True          # block the fire if ctag isn't found (False = log only)
CTAG_THRESHOLD = 0.70        # min shape score (placeholder, tune from datasets)
CTAG_MAX_COLOR_DIFF = 35     # max mean colour difference (real tag ~18, teal skull ~59)
CTAG_MAX_AGE = 1.0           # a ctag result older than this counts as "not seen"
CTAG_POLL = FAST_POLL        # seconds between ctag grabs

# Onset detection (HSV, OpenCV scale: H 0-179, S/V 0-255). One path, two ways to confirm it:
#   "clothing": small solid patch of saturated royal blue appearing (own character / opponent clothing).
#   "body":     big, detailed, blue-purple wash over a whole character (opponent / boss turning blue).
#   "faint":    same idea for a muted / pale tint that the strict body colour range barely sees.
# Everything is a RISE = pixels that are on now but were off LAG frames ago, after a morphological open.

# clothing (narrow colour)
ONSET_LO = np.array([112, 190, 65], np.uint8)
ONSET_HI = np.array([126, 255, 140], np.uint8)
ONSET_OPEN_K = np.ones((7, 7), np.uint8)
ONSET_RISE_MIN = 700
ONSET_MIN_BLOB, ONSET_MAX_AREA = 300, 3500         # biggest new blob (real 457-1525, cloud false fire 5509)
ONSET_MIN_FILL = 0.76                              # real 0.79-0.91, cone false fire 0.72
ONSET_STRONG_SAT, ONSET_MIN_FILL_STRONG = 235, 0.55  # a very saturated blob (real up to 248, cone/cloud ~194) may be ragged, e.g. half hidden by effects
ONSET_MIN_THICK, ONSET_MAX_THICK = 18, 40
ONSET_MIN_SAT, ONSET_MAX_VAL = 208, 105            # mean S/V of the new blob: real S 222-232 V 72-95, cone/cloud S ~194 V 113-122

# body (wide colour)
BODY_LO = np.array([108, 100, 65], np.uint8)
BODY_HI = np.array([128, 255, 230], np.uint8)
BODY_OPEN_K = np.ones((5, 5), np.uint8)
BODY_RISE_MIN = 2800
BODY_MIN_BLOB = 2500                               # real 3036-10334, false fires <= 1561 (cloud is bigger but smooth)
BODY_MAX_SOLID = 0.85                              # blob area / convex hull: real 0.43-0.75, cloud 0.98
BODY_MIN_TEX = 9.0                                 # mean |Laplacian| inside the blob: real 12-23, false fires 3.5-3.6
BODY_MIN_RING_SAT_DIFF = 18                        # |mean S of blob - mean S of the ring around it|: real 30-89, blue floors 3-25, others <= 11
BODY_PURPLE_H, BODY_MIN_PURPLE_FRAC = 114, 0.30   # share of blob pixels with hue >= 114: real tints 64-76%, blue terrain tiles 0-5%
BODY_MAX_OLD_ADJ = 0.25                            # share of the blob's border that touched already-blue pixels LAG frames ago: real 0-0.18, blue floors 0.35-0.44

# target circle (body + faint): nearby new-pixel pieces are merged into clusters, the biggest cluster is wrapped in
# a circle, and it must look like ONE character: small enough and solid enough (not a scatter of particles)
TARGET_MERGE = 15            # px: pieces closer than this count as the same cluster
TARGET_MAX_RADIUS = 90       # circle radius: real targets 14-85, big terrain / effect clusters 92-111
TARGET_MIN_DENSITY = 0.25    # new px / circle area: real 0.29-0.44, particle clouds 0.12-0.16
TARGET_MAX_SPREAD = 105      # radius of ONE circle around ALL new pieces (>= TARGET_MIN_PIECE px): real 41-101, spread-out misfires 110-159
TARGET_MIN_PIECE = 40        # px: smaller specks don't count towards the spread circle

# faint body (muted tint, e.g. a pale-lavender armour turning dull blue on a bright floor): same gates as "body",
# but a lower-saturation colour range, a small noise filter and smaller size minimums.
FAINT_LO = np.array([104, 60, 65], np.uint8)
FAINT_HI = np.array([136, 255, 230], np.uint8)
FAINT_OPEN_K = np.ones((3, 3), np.uint8)
FAINT_RISE_MIN = 1200
FAINT_MIN_BLOB = 500

tint_last_action = 0.0

### --- VIRTUAL INPUT DEVICE (fast, no process spawn) ---
# Needs write access to /dev/uinput (input group + udev rule). Falls back to ydotool.
ui = None

def init_uinput():
    global ui
    try:
        ui = UInput({
            ecodes.EV_KEY: [ecodes.KEY_F, ecodes.BTN_RIGHT],
            ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y],
        }, name="tint-virtual-input")
        atexit.register(ui.close)
    except Exception as e:
        ui = None
        print(f"[tint] uinput unavailable ({e}); falling back to ydotool (slower)")

def press_sequence():
    """Right-click, then F."""
    if ui is not None:
        try:
            ui.write(ecodes.EV_KEY, ecodes.BTN_RIGHT, 1); ui.syn()
            time.sleep(PRESS_GAP)
            ui.write(ecodes.EV_KEY, ecodes.BTN_RIGHT, 0); ui.syn()
            time.sleep(PRESS_GAP)
            ui.write(ecodes.EV_KEY, ecodes.KEY_F, 1); ui.syn()
            time.sleep(PRESS_GAP)
            ui.write(ecodes.EV_KEY, ecodes.KEY_F, 0); ui.syn()
            return
        except Exception:
            pass
    try:
        subprocess.run(["ydotool", "click", "0xC1"], check=True)
        time.sleep(0.01)
        subprocess.run(["ydotool", "key", f"{ecodes.KEY_F}:1", f"{ecodes.KEY_F}:0"], check=True)
    except Exception:
        pass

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
    global is_typing, game_is_focused, miss_requested

    dev = find_hardware_keyboard()
    if not dev:
        return

    for event in dev.read_loop():
        if event.type == ecodes.EV_KEY:
            if event.code == MISS_KEY and event.value == 1:
                miss_requested = True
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
        if not f.lower().endswith('.png') or f.lower() == 'ctag.png':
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

### --- MACRO 3: TINT DETECTOR ---
class FrameStream:
    """Runs wf-recorder once and keeps only the newest frame (BGR)."""
    def __init__(self, left, top, width, height):
        self.w, self.h = width, height
        self.frame_bytes = width * height * 4          # bgr0
        self.cmd = [
            "wf-recorder",
            "-g", f"{left},{top} {width}x{height}",
            "-c", "rawvideo", "-m", "rawvideo", "-x", "bgr0",
            "-f", "/dev/stdout", "-y", "--no-dmabuf",
        ]
        self.proc = None
        self.cond = threading.Condition()
        self.seq = 0
        self.frame = None
        threading.Thread(target=self._reader, daemon=True).start()
        atexit.register(self.stop)

    def _start(self):
        self.proc = subprocess.Popen(
            self.cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=self.frame_bytes * 4)

    def _reader(self):
        while True:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self._start()
                buf = self.proc.stdout.read(self.frame_bytes)
                if len(buf) < self.frame_bytes:        # stream died, restart
                    self.proc.kill()
                    time.sleep(0.5)
                    self.proc = None
                    continue
                arr = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 4)
                bgr = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
                with self.cond:
                    self.frame = bgr
                    self.seq += 1
                    self.cond.notify_all()
            except Exception:
                time.sleep(0.5)
                self.proc = None

    def wait_frame(self, last_seq, timeout=0.05):
        """Returns (seq, frame). seq == last_seq means no new frame arrived."""
        with self.cond:
            if self.seq == last_seq:
                self.cond.wait(timeout)
            return self.seq, self.frame

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

# --- ctag check: grim region grab in a background thread + template match ---
ctag_template, ctag_mask, ctag_sel, ctag_warned = None, None, None, False
ctag_state = {"score": 0.0, "diff": 999.0, "crop": None, "t": 0.0}      # latest result, read at fire time

def load_ctag():
    """Load ctag.png once at startup. Transparent pixels are masked out so only the icon itself is compared."""
    global ctag_template, ctag_mask, ctag_sel
    img = cv2.imread(CTAG_TEMPLATE, cv2.IMREAD_UNCHANGED)
    if img is None:
        print(f"[ctag] could not load {CTAG_TEMPLATE}; ctag check disabled")
        return
    if img.ndim == 3 and img.shape[2] == 4:
        ctag_template = img[..., :3].copy()
        ctag_mask = cv2.merge([(img[..., 3] > 0).astype(np.uint8) * 255] * 3)
        ctag_sel = img[..., 3] > 0
    else:
        ctag_template = img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        ctag_mask, ctag_sel = None, None

def match_ctag(crop):
    """-> (score, color_diff). score = best masked normalized correlation (0..1), which only measures SHAPE
    (a recoloured skull scores almost the same). color_diff = mean absolute BGR difference between the icon and the
    best-matching patch (real tag ~18, a teal skull ~59), which catches the wrong colour."""
    global ctag_warned
    th, tw = ctag_template.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        if not ctag_warned:
            ctag_warned = True
            print(f"[ctag] CTAG_LOCATION is smaller than ctag.png; make it at least {tw}x{th}")
        return 0.0, 999.0
    res = (cv2.matchTemplate(crop, ctag_template, cv2.TM_CCOEFF_NORMED, mask=ctag_mask) if ctag_mask is not None
           else cv2.matchTemplate(crop, ctag_template, cv2.TM_CCOEFF_NORMED))
    res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
    y, x = np.unravel_index(int(res.argmax()), res.shape)
    diff = np.abs(crop[y:y + th, x:x + tw].astype(np.int16) - ctag_template.astype(np.int16))
    diff = float((diff[ctag_sel] if ctag_sel is not None else diff).mean())
    return float(res[y, x]), diff

def run_ctag_loop():
    """Background thread, like run_letter_macro_loop: grab the region with grim, match, store the latest result."""
    if not CTAG_ENABLED:
        return
    L = CTAG_LOCATION
    geom = f"{L['left']},{L['top']} {L['width']}x{L['height']}"
    while True:
        if game_is_focused and ctag_template is not None:
            try:
                result = subprocess.run(['grim', '-g', geom, '-'], capture_output=True)
                if result.returncode == 0:
                    img = cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        score, diff = match_ctag(img)
                        ctag_state.update(score=score, diff=diff, crop=img, t=time.time())
            except Exception:
                pass
        time.sleep(CTAG_POLL)

def check_ctag():
    """-> (present, score, diff, crop) from the latest background result. present needs the right shape AND colour."""
    if time.time() - ctag_state["t"] > CTAG_MAX_AGE:
        return False, 0.0, 999.0, ctag_state["crop"]
    sc, df = ctag_state["score"], ctag_state["diff"]
    return (sc >= CTAG_THRESHOLD and df <= CTAG_MAX_COLOR_DIFF), sc, df, ctag_state["crop"]

# --- onset detection ---
MINS = (ONSET_RISE_MIN, BODY_RISE_MIN, FAINT_RISE_MIN)
DBG = tuple(m / 10 for m in MINS)

def range_masks(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, ONSET_LO, ONSET_HI), cv2.inRange(hsv, BODY_LO, BODY_HI), cv2.inRange(hsv, FAINT_LO, FAINT_HI)

def new_pixels(now, old, kernel, rise_min):
    new = cv2.subtract(now, old)                        # == now & ~old for 0/255 masks
    if cv2.countNonZero(new) * 10 <= rise_min:          # opening can only shrink it: can't matter
        return 0
    return cv2.countNonZero(cv2.morphologyEx(new, cv2.MORPH_OPEN, kernel))

def flash_scores(now_m, old_m):
    return (new_pixels(now_m[0], old_m[0], ONSET_OPEN_K, ONSET_RISE_MIN),
            new_pixels(now_m[1], old_m[1], BODY_OPEN_K, BODY_RISE_MIN),
            new_pixels(now_m[2], old_m[2], FAINT_OPEN_K, FAINT_RISE_MIN))

def is_flash(scores): return any(s >= t for s, t in zip(scores, MINS))
def is_quiet(scores): return all(s < t / 4 for s, t in zip(scores, MINS))

def new_blob(now, old, kernel):
    """Biggest connected blob of new pixels -> dict(area, fill, solid, thick, mask) or None."""
    new = cv2.morphologyEx(cv2.subtract(now, old), cv2.MORPH_OPEN, kernel)
    n, lab, st, _ = cv2.connectedComponentsWithStats(new, connectivity=8)
    if n <= 1:
        return None
    j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    m = lab == j
    cnts, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cnt = max(cnts, key=cv2.contourArea)
    (_, _), (w, h), _ = cv2.minAreaRect(cnt)
    area = int(st[j, cv2.CC_STAT_AREA])
    return dict(area=area, fill=area / max(w * h, 1.0), solid=area / max(cv2.contourArea(cv2.convexHull(cnt)), 1.0),
                thick=int(min(w, h)), mask=m)

def blob_texture(frame, mask):
    """Mean |Laplacian| of the frame inside the (eroded) blob: flat effects ~3, detailed characters 10+."""
    inner = cv2.erode(mask.astype(np.uint8), np.ones((5, 5), np.uint8))
    if not cv2.countNonZero(inner):
        return 0.0
    lap = np.abs(cv2.Laplacian(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_32F))
    return float(lap[inner > 0].mean())

def ring_sat_diff(frame, mask):
    """How much more (or less) saturated the blob is than the band of pixels around it.
    A tinted character stands out from its surroundings; a blue floor/wall blends into them (~0).
    Returns 0 when there is no surrounding band (blob fills the crop), which is never a character."""
    m = mask.astype(np.uint8)
    ring = (cv2.dilate(m, np.ones((21, 21), np.uint8)) > 0) & ~(cv2.dilate(m, np.ones((5, 5), np.uint8)) > 0)
    if ring.sum() < 50:
        return 0.0
    sat = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[..., 1]
    return abs(float(sat[mask].mean()) - float(sat[ring].mean()))

def purple_frac(frame, mask):
    """Share of blob pixels leaning purple (hue >= BODY_PURPLE_H). Tinted characters are blue-purple;
    the blue stone terrain sits at hue 110-112 and almost never reaches 114."""
    return float((cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[..., 0][mask] >= BODY_PURPLE_H).mean())

def old_adjacency(old_mask, mask):
    """Share of the pixels just outside the blob that were ALREADY in the colour range LAG frames ago.
    New pixels growing out of an existing blue area are scenery shifting as you move (high);
    a tint appearing on a character is a fresh patch (low)."""
    m = mask.astype(np.uint8)
    band = (cv2.dilate(m, np.ones((9, 9), np.uint8)) > 0) & ~(m > 0)
    return float((old_mask[band] > 0).mean()) if band.any() else 0.0

def target_circle(now, old, kernel):
    """Merge nearby new-pixel pieces into clusters and wrap the biggest one in a circle.
    -> dict(r, dens, px, cx, cy) or None. dens = new pixels / circle area (low = scattered particles)."""
    new = cv2.morphologyEx(cv2.subtract(now, old), cv2.MORPH_OPEN, kernel)
    if not cv2.countNonZero(new):
        return None
    n, lab, st, _ = cv2.connectedComponentsWithStats(
        cv2.dilate(new, np.ones((TARGET_MERGE, TARGET_MERGE), np.uint8)), connectivity=8)
    counts = [int(((lab == j) & (new > 0)).sum()) for j in range(1, n)]
    j = 1 + int(np.argmax(counts))
    ys, xs = np.nonzero((lab == j) & (new > 0))
    (cx, cy), r = cv2.minEnclosingCircle(np.column_stack([xs, ys]).astype(np.float32))
    # ONE circle around every piece of new pixels (ignoring tiny specks): how spread out is it overall?
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(new, connectivity=8)
    keep = [k for k in range(1, n2) if st2[k, cv2.CC_STAT_AREA] >= TARGET_MIN_PIECE] or [1 + int(np.argmax(st2[1:, cv2.CC_STAT_AREA]))]
    ays, axs = np.nonzero(np.isin(lab2, keep))
    (acx, acy), ar = cv2.minEnclosingCircle(np.column_stack([axs, ays]).astype(np.float32))
    return dict(r=float(r), dens=len(xs) / max(np.pi * r * r, 1.0), px=len(xs), cx=int(cx), cy=int(cy),
                spread=float(ar), acx=int(acx), acy=int(acy))

def _body_ok(now, old, kernel, min_blob, frame):
    """Shared gates for the body and faint variants."""
    b = new_blob(now, old, kernel)
    if not (b and b["area"] >= min_blob and b["solid"] <= BODY_MAX_SOLID):
        return False
    c = target_circle(now, old, kernel)
    if not (c and c["r"] <= TARGET_MAX_RADIUS and c["dens"] >= TARGET_MIN_DENSITY
            and c["spread"] <= TARGET_MAX_SPREAD):
        return False
    return bool(purple_frac(frame, b["mask"]) >= BODY_MIN_PURPLE_FRAC
                and old_adjacency(old, b["mask"]) <= BODY_MAX_OLD_ADJ
                and ring_sat_diff(frame, b["mask"]) >= BODY_MIN_RING_SAT_DIFF
                and blob_texture(frame, b["mask"]) >= BODY_MIN_TEX)

def flash_confirmed(now_m, old_m, scores, frame):
    """-> 'clothing', 'body', 'faint' or None."""
    r_on, r_body, r_faint = scores
    if r_on >= ONSET_RISE_MIN:
        b = new_blob(now_m[0], old_m[0], ONSET_OPEN_K)
        if (b and ONSET_MIN_BLOB <= b["area"] <= ONSET_MAX_AREA
                and ONSET_MIN_THICK <= b["thick"] <= ONSET_MAX_THICK):
            px = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[b["mask"]]
            sat = px[:, 1].mean()
            fill_min = ONSET_MIN_FILL_STRONG if sat >= ONSET_STRONG_SAT else ONSET_MIN_FILL
            if b["fill"] >= fill_min and sat >= ONSET_MIN_SAT and px[:, 2].mean() <= ONSET_MAX_VAL:
                return "clothing"
    if r_body >= BODY_RISE_MIN and _body_ok(now_m[1], old_m[1], BODY_OPEN_K, BODY_MIN_BLOB, frame):
        return "body"
    if r_faint >= FAINT_RISE_MIN and _body_ok(now_m[2], old_m[2], FAINT_OPEN_K, FAINT_MIN_BLOB, frame):
        return "faint"
    return None

def _new_fire_dir(name):
    """tint_debug/<name>, or <name>_2, <name>_3 ... if it already exists."""
    d, n = os.path.join(TINT_DEBUG_FOLDER, name), 1
    while os.path.exists(d):
        n += 1
        d = os.path.join(TINT_DEBUG_FOLDER, f"{name}_{n}")
    os.makedirs(d)
    return d

def save_fire(variant, before, now, before_m, now_m, times, scores, lat, block=None, ctag=None, history=None):
    """One folder per fire: tint_debug/onset (or onset_2 ...; onset_noctag when blocked) with
    before.png, now.png, mask.png (the new pixels that triggered it), ctag.png, times.txt, history/."""
    try:
        os.makedirs(TINT_DEBUG_FOLDER, exist_ok=True)
        d = _new_fire_dir("onset" + (f"_{block}" if block else ""))
        i, k = {"clothing": (0, ONSET_OPEN_K), "body": (1, BODY_OPEN_K), "faint": (2, FAINT_OPEN_K)}[variant]
        mask = cv2.morphologyEx(cv2.subtract(now_m[i], before_m[i]), cv2.MORPH_OPEN, k)
        cv2.imwrite(os.path.join(d, "before.png"), before)
        cv2.imwrite(os.path.join(d, "now.png"), now)
        cv2.imwrite(os.path.join(d, "mask.png"), mask)
        c = target_circle(now_m[i], before_m[i], k)             # the circle the gates measured, drawn on now.png
        if c:
            ov = now.copy()
            cv2.circle(ov, (c["acx"], c["acy"]), int(c["spread"]), (0, 255, 255), 1)     # yellow: around ALL new pieces
            cv2.circle(ov, (c["cx"], c["cy"]), int(c["r"]), (0, 255, 0), 1)             # green: the biggest cluster
            cv2.putText(ov, f"spread={c['spread']:.0f} (max {TARGET_MAX_SPREAD})  cluster r={c['r']:.0f} dens={c['dens']:.2f}",
                        (4, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 255, 0), 1)
            cv2.imwrite(os.path.join(d, "circle.png"), ov)
        if ctag is not None and ctag[1] is not None:
            cv2.imwrite(os.path.join(d, "ctag.png"), ctag[1])
        if history:                                     # older frames, oldest -> newest (last one == now.png)
            os.makedirs(os.path.join(d, "history"))
            for n, f in enumerate(history[0]):
                cv2.imwrite(os.path.join(d, "history", f"f{n:02d}.png"), f)
        with open(os.path.join(d, "times.txt"), "w") as fh:
            fh.write(f"path: onset ({variant})\n")
            if block:
                fh.write(f"blocked: {block}\n")
            if ctag is not None:
                fh.write(f"ctag score: {ctag[0]:.3f} (min {CTAG_THRESHOLD}), color diff: {ctag[2]:.1f} (max {CTAG_MAX_COLOR_DIFF}), require={CTAG_REQUIRE}\n")
            fh.write(f"scores: clothing_rise={scores[0]} body_rise={scores[1]} faint_rise={scores[2]}\n")
            fh.write(f"before -> now: {(times[-1] - times[0]) * 1000:.1f} ms ({LAG} frames)\n")
            for n, t in enumerate(times):
                fh.write(f"frame {n - len(times) + 1:+d}: {(t - times[-1]) * 1000:8.1f} ms\n")
            fh.write(f"script latency, frame received -> key press starts: {lat:.1f} ms\n")
            if history:
                fh.write("\nhistory/ frames (oldest -> newest), ms relative to now:\n")
                for n, t in enumerate(history[1]):
                    fh.write(f"f{n:02d}: {(t - history[1][-1]) * 1000:8.1f} ms\n")
    except Exception:
        pass

def save_miss(snapshot):
    """tint_debug/miss, miss_2 ...: every captured frame (f000.png = oldest) plus times.txt with each frame's
    time relative to the newest one and its clothing/body rise scores, so the whole ramp can be inspected."""
    try:
        os.makedirs(TINT_DEBUG_FOLDER, exist_ok=True)
        d = _new_fire_dir("miss")
        last_t = snapshot[-1][1]
        with open(os.path.join(d, "times.txt"), "w") as fh:
            fh.write("frame      ms_before_last  clothing_rise  body_rise  faint_rise   (rise = new pixels vs LAG frames earlier)\n")
            for n, (f, t, sc) in enumerate(snapshot):
                cv2.imwrite(os.path.join(d, f"f{n:03d}.png"), f)
                c, b, fa = sc if sc else (-1, -1, -1)
                fh.write(f"f{n:03d}   {(t - last_t) * 1000:12.1f}   {c:11d}   {b:9d}   {fa:9d}\n")
        print(f"[tint] miss capture saved: {d} ({len(snapshot)} frames)")
    except Exception:
        traceback.print_exc()

def run_tint_detector_loop():
    global tint_last_action, miss_requested
    r = TINT_SCAN_REGION
    stream = FrameStream(r['left'], r['top'], r['width'], r['height'])

    seq, err_shown = 0, False
    mask_hist = deque(maxlen=LAG + 1)          # each entry = (clothing mask, body mask)
    keep = max(LAG + 1, TINT_SAVE_HISTORY)
    frame_hist = deque(maxlen=keep)            # [-(LAG+1)] = the "before" frame, [-1] = "now"
    time_hist = deque(maxlen=keep)
    big_hist = deque(maxlen=MISS_BUFFER_FRAMES)   # (frame, time, scores) for the miss-capture hotkey
    armed, streak, disarmed_at, saved, supp = True, 0, 0.0, 0, False

    while True:
        new_seq, frame = stream.wait_frame(seq)
        if not game_is_focused:
            mask_hist.clear(); frame_hist.clear(); time_hist.clear(); big_hist.clear()
            armed, streak = True, 0
            seq = new_seq
            continue
        if frame is None or new_seq == seq:
            continue                                    # nothing new, don't pollute history
        seq = new_seq
        t_frame = time.perf_counter()

        try:
            now_m = range_masks(frame)
            mask_hist.append(now_m)
            frame_hist.append(frame)
            time_hist.append(t_frame)
            if len(mask_hist) <= LAG:
                big_hist.append((frame, t_frame, None))
                continue

            old_m = mask_hist[0]
            scores = flash_scores(now_m, old_m)
            big_hist.append((frame, t_frame, scores))
            if miss_requested:
                miss_requested = False
                threading.Thread(target=save_miss, args=(list(big_hist),), daemon=True).start()
            tag = "clothing={} body={} faint={}".format(*scores)

            if TINT_DEBUG and any(s > t for s, t in zip(scores, DBG)):
                print("[tint] clothing={:5d} body={:5d} faint={:5d} armed={}".format(*scores, armed))

            if armed:
                variant = flash_confirmed(now_m, old_m, scores, frame) if is_flash(scores) else None
                streak = streak + 1 if variant else 0
                if not variant:
                    supp = False
                elif streak >= CONFIRM and time.time() - tint_last_action < TINT_COOLDOWN and not supp:
                    supp = True
                    if TINT_DEBUG:
                        print(f"[tint] (suppressed: cooldown, {time.time() - tint_last_action:.2f}s since last fire) [{variant}] {tag}")
                if streak >= CONFIRM and time.time() - tint_last_action >= TINT_COOLDOWN:
                    lat = (time.perf_counter() - t_frame) * 1000
                    ctag, present = None, False
                    if CTAG_ENABLED:
                        present, score, diff, crop = check_ctag()
                        ctag = (score, crop, diff)
                    block = "noctag" if CTAG_ENABLED and CTAG_REQUIRE and not present else None
                    ct = f" ctag={ctag[0]:.2f}/{ctag[2]:.0f}" if ctag else ""
                    if block:
                        print(f"[tint] trigger blocked: {block} [onset/{variant}] ({tag}){ct}")
                    else:
                        if TINT_DRY_RUN:
                            print(f"[tint] >>> WOULD FIRE [onset/{variant}]  {tag}{ct}  latency={lat:.1f}ms")
                        else:
                            press_sequence()
                            print(f"[tint] >>> FIRED [onset/{variant}]  {tag}{ct}  latency={lat:.1f}ms")
                        tint_last_action = time.time()
                    armed, disarmed_at, supp = False, time.time(), False
                    if TINT_SAVE_FRAMES and saved < TINT_SAVE_MAX:
                        hist = (list(frame_hist), list(time_hist)) if TINT_SAVE_HISTORY > LAG + 1 else None
                        save_fire(variant, frame_hist[-(LAG + 1)], frame, old_m, now_m, list(time_hist)[-(LAG + 1):],
                                  scores, lat, block, ctag, hist)
                        saved += 1
            else:
                waited = time.time() - disarmed_at
                if TINT_DEBUG and not supp and is_flash(scores):
                    p = flash_confirmed(now_m, old_m, scores, frame)
                    if p:
                        supp = True
                        print(f"[tint] (suppressed: disarmed for {waited:.2f}s, not quiet yet) [{p}] {tag}")
                if (waited >= REARM_DELAY and is_quiet(scores)) or waited >= REARM_TIMEOUT:
                    armed, streak, supp = True, 0, False
        except Exception:
            if not err_shown:                           # show the first error only instead of hiding it
                err_shown = True
                traceback.print_exc()

### --- MAIN ---
if __name__ == "__main__":
    load_templates()
    init_uinput()
    load_ctag()

    threading.Thread(target=run_ctag_loop, daemon=True).start()
    threading.Thread(target=check_game_focus_loop, daemon=True).start()
    threading.Thread(target=run_letter_macro_loop, daemon=True).start()
    threading.Thread(target=listen_to_q_key, daemon=True).start()
    threading.Thread(target=run_tint_detector_loop, daemon=True).start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass