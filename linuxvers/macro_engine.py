import os
import json
import time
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

if __name__ == "__main__":
    load_templates()
    
    threading.Thread(target=check_game_focus_loop, daemon=True).start()
    threading.Thread(target=run_letter_macro_loop, daemon=True).start()
    threading.Thread(target=listen_to_q_key, daemon=True).start()
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass