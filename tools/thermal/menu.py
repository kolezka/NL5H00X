"""Guided front end for the same thermal commands as the launcher."""
import os

import zythermal as z


def menu():
    target = os.environ.get("NL5H00X_ADB", z.DEFAULT_TARGET)
    profiles = {name.lower(): str(n) for n, name in z.POLICIES.items()}
    profile_names = ", ".join("%s=%d" % (name, n) for n, name in z.POLICIES.items())
    settings = {
        "3": ("policy", "Fan profile (%s, or default)" % profile_names),
        "4": ("brightness", "Brightness (%d..%d)" % (z.BRIGHTNESS_MIN, z.BRIGHTNESS_MAX)),
        "5": ("poll", "Polling interval (%d..%d ms, or default; longer = slower response)"
              % (z.POLL_MIN, z.POLL_MAX)),
        "6": ("protect", "Thermal protection at 80 °C (1: light off, 2: shutdown, default: log only)"),
    }
    while True:
        print("\nThermal | ADB target: %s" % target)
        print("[1] Status   [2] Watch (Ctrl-C to stop)   [3] Fan profile\n"
              "[4] Brightness   [5] Polling interval   [6] Thermal protection   [q] Back")
        choice = input("> ").strip().lower()
        if choice == "q":
            return
        if choice in ("1", "2"):
            z.main(["--target", target, "status" if choice == "1" else "watch"])
            continue
        if choice not in settings:
            print("Choose 1..6 or q.")
            continue
        cmd, prompt = settings[choice]
        value = input(prompt + ", blank to cancel: ").strip().lower()
        if not value:
            continue
        if cmd == "policy":
            value = profiles.get(value, value)
        if not (value == "default" and cmd != "brightness"):
            try:
                value = str(int(value))
            except ValueError:
                print("Invalid value. Nothing written.")
                continue
        if input("Apply %s %s to %s? [y/N] " % (cmd, value, target)).strip().lower() == "y":
            z.main(["--target", target, cmd, value])


if __name__ == "__main__":
    try:
        menu()
    except (EOFError, KeyboardInterrupt):
        print()
