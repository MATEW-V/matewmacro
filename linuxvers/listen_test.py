import asyncio
from evdev import InputDevice, ecodes, list_devices

async def print_events(device):
    try:
        async for event in device.async_read_loop():
            if event.type == ecodes.EV_KEY and event.value == 1: # 1 means Key Down
                # Look up the human-readable string for the key code
                key_name = ecodes.KEY.get(event.code, f"UNKNOWN({event.code})")
                print(f"[HIT] Device: '{device.name}' ({device.path}) -> Pressed key: {key_name}")
    except Exception:
        pass

async def main():
    devices = [InputDevice(path) for path in list_devices()]
    print("\n=== LIVE HARDWARE LISTENER STARTED ===")
    print(f"Listening to {len(devices)} input devices simultaneously...")
    print("Press your physical 'Q' key now (or any key) to reveal its target stream...\n")
    
    # Create background listening tasks for every single connected device
    tasks = [asyncio.create_task(print_events(dev)) for dev in devices]
    await asyncio.gather(*tasks)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nListener stopped.")