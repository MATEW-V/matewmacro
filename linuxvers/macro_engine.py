import os
import json
import time
import subprocess
import keyboard
### WINDOW TARGETTING / SETUP
TARGET_GAME_CLASS = "org.vinegarhq.Sober"
is_typing = False

# 1. Dynamically find your actual user ID to target the right session paths
REAL_UID = os.getlogin() if os.getlogin() != "root" else os.getenv("SUDO_USER", "1000")
try:
    USER_ID = subprocess.check_output(["id", "-u", REAL_UID]).decode().strip()
except Exception:
    USER_ID = "1000"
# 2. Hardcode the environmental maps so sudo can reach Hyprland and ydotool
ENV_MAP = {
    "YDOTOOL_SOCKET": f"/run/user/{USER_ID}/.ydotool_socket",
    "HYPRLAND_INSTANCE_SIGNATURE": os.getenv("HYPRLAND_INSTANCE_SIGNATURE", ""),
    "XDG_RUNTIME_DIR": f"/run/user/{USER_ID}"
}
# If the script was run directly from a root shell, look for the signature in the run directory
if not ENV_MAP["HYPRLAND_INSTANCE_SIGNATURE"]:
    try:
        hypr_dir = f"/run/user/{USER_ID}/hypr"
        if os.path.exists(hypr_dir):
            sigs = [d for d in os.listdir(hypr_dir) if os.path.isdir(os.path.join(hypr_dir, d))]
            if sigs:
                ENV_MAP["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0]
    except Exception:
        pass

def is_game_focused():
    """Queries Hyprland safely from root to check if Roblox is currently focused."""
    try:
        result = subprocess.run(
            ['hyprctl', 'activewindow', '-j'], 
            capture_output=True, text=True, env=ENV_MAP, check=True
        )
        data = json.loads(result.stdout)
        return data.get('class', '').lower() == TARGET_GAME_CLASS.lower()
    except Exception:
        return False


#Macro Scripts
def autoRollCancel(e):
    global is_typing
    if is_typing or not is_game_focused():
        return
    is_typing = True
    try:
        #delay for right click timing on roll
        time.sleep(0.08)
        subprocess.run(["ydotool", "click", "0xC1"], env=ENV_MAP, check=True)
    except Exception as err:
        print(f"Macro Execution Error: {err}")
        
    time.sleep(0.2) # macro cd
    is_typing = False


    

#Keybindings (8 and 9 to sidebuttons on hyprland conf)
keyboard.on_press_key("q", autoRollCancel)


print(f"Engine Armed! Macro active exclusively inside focused '{TARGET_GAME_CLASS}' window.")
keyboard.wait()
