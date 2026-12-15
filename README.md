# Replicate Human Typing

Types text into the focused window with randomized delays, pauses, and corrected typos.

Requires Python 3.10+ and a desktop session.

```bash
python -m pip install pyautogui
python humantype.py
```

Edit `TEXT` and `TARGET_DURATION` (seconds) at the top of the script. Run it, then click into your text editor before the five-second countdown ends.

Use plain ASCII text and a US keyboard layout. Move your mouse to the top-left corner to stop.

The target time excludes the countdown and may vary slightly depending on your system.

It's just an experiment, don't use it to write your essays...
