import math
import random
import statistics
import string
import time
from dataclasses import dataclass, field
from itertools import accumulate


TEXT = """Lorem Ipsum"""
TARGET_DURATION = 1900.0  # seconds
START_DELAY = 5.0
PAUSE_THRESHOLD = 0.3

ROWS = ("qwertyuiop", "asdfghjkl;", "zxcvbnm,./")
FINGERS = (0, 1, 2, 3, 3, 6, 6, 7, 8, 9)
FINGER_MAP = {char: finger for row in ROWS for char, finger in zip(row, FINGERS)}
SHIFTED = '~!@#$%^&*()_+{}|:"<>?'
BACKSPACE = "backspace"


@dataclass
class TypingProfile:
    mu: float = -2.3
    sigma: float = 0.32

    same_finger_penalty: float = 1.55
    same_hand_penalty: float = 1.18
    alternate_hand_bonus: float = 0.88

    word_boundary_pause: float = 0.15
    comma_pause: float = 0.40
    sentence_pause: float = 0.80
    paragraph_pause: float = 2.0
    backspace_pause: float = 0.5

    typo_rate: float = 0.045
    distraction_chance: float = 0.035

    p_burst_to_hesitate: float = 0.018
    p_hesitate_to_burst: float = 0.55
    hesitation_multiplier: float = 3.4

    seed: int | None = None
    rng: random.Random = field(init=False, repr=False)

    def __post_init__(self):
        self.rng = random.Random(self.seed)


def validate_text(text: str) -> None:
    if not text:
        raise ValueError("Text is empty.")

    unsupported = sorted({char for char in text if not (" " <= char <= "~" or char in "\t\n")})
    if unsupported:
        raise ValueError(f"Unsupported characters: {', '.join(map(repr, unsupported))}")


def build_actions(text: str, profile: TypingProfile) -> list[str]:
    validate_text(text)
    actions = []

    for char in text:
        if char.isalpha() and profile.rng.random() < profile.typo_rate:
            choices = string.ascii_lowercase.replace(char.lower(), "")
            mistake = profile.rng.choice(choices)
            actions.extend((mistake.upper() if char.isupper() else mistake, BACKSPACE))
        actions.append(char)

    return actions


def generate_intervals(actions: list[str], profile: TypingProfile) -> list[float]:
    rng = profile.rng
    intervals = []
    hesitating = False
    previous = ""

    for action in actions:
        if hesitating:
            hesitating = rng.random() >= profile.p_hesitate_to_burst
        else:
            hesitating = rng.random() < profile.p_burst_to_hesitate

        if action == BACKSPACE:
            interval = max(0.01, rng.gauss(profile.backspace_pause, 0.1))
        else:
            scale = 1.0
            a = FINGER_MAP.get(previous.lower())
            b = FINGER_MAP.get(action.lower())

            if a is not None and b is not None:
                if a == b:
                    scale *= profile.same_finger_penalty
                elif (a < 5) == (b < 5):
                    scale *= profile.same_hand_penalty
                else:
                    scale *= profile.alternate_hand_bonus

            if action.isupper() or action in SHIFTED:
                scale *= 1.3

            interval = math.exp(rng.gauss(profile.mu, profile.sigma)) * scale

        if hesitating:
            interval *= profile.hesitation_multiplier

        if previous == " ":
            interval += rng.expovariate(1 / profile.word_boundary_pause)
            if rng.random() < profile.distraction_chance:
                interval += rng.uniform(10.0, 30.0)
        elif previous in (",", ";", ":"):
            interval += rng.expovariate(1 / profile.comma_pause)
        elif previous in (".", "!", "?"):
            interval += rng.expovariate(1 / profile.sentence_pause)
        elif previous == "\n":
            interval += rng.expovariate(1 / profile.paragraph_pause)

        intervals.append(interval)
        previous = action

    return intervals


def fit_duration(intervals: list[float], target: float) -> list[float]:
    if not math.isfinite(target) or target <= 0:
        raise ValueError("Target duration must be positive and finite.")
    if not intervals or any(not math.isfinite(i) or i <= 0 for i in intervals):
        raise ValueError("Intervals must be positive and finite.")

    total = math.fsum(intervals)
    pause_total = math.fsum(i for i in intervals if i > PAUSE_THRESHOLD)

    if total >= target:
        return [i / total * target for i in intervals]

    extra = target - total
    if not pause_total:
        result = intervals.copy()
        result[max(range(len(result)), key=result.__getitem__)] += extra
        return result

    return [
        i + extra * (i / pause_total) if i > PAUSE_THRESHOLD else i
        for i in intervals
    ]


def wait_until(deadline: float, gui) -> None:
    while True:
        gui.failSafeCheck()
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.1))


def run(actions: list[str], intervals: list[float], start_delay: float = START_DELAY):
    if not actions or len(actions) != len(intervals):
        raise ValueError("Each action needs an interval.")
    if not math.isfinite(start_delay) or start_delay < 0:
        raise ValueError("Start delay must be nonnegative and finite.")

    import pyautogui

    deadlines = list(accumulate(intervals))
    target = math.fsum(intervals)
    deadlines[-1] = target
    emit_times = []
    actual_intervals = []
    start = None
    original_pause = pyautogui.PAUSE

    print(f"{len(actions)} keystrokes | {target:.1f}s")
    print("Move the mouse to the top-left corner to stop.")

    try:
        countdown_end = time.perf_counter() + start_delay
        while (remaining := countdown_end - time.perf_counter()) > 0:
            print(f"Starting in {math.ceil(remaining)}s...", end="\r", flush=True)
            time.sleep(min(1.0, remaining))

        print("Typing...                ")
        pyautogui.PAUSE = 0
        start = last = time.perf_counter()

        for index, (action, deadline) in enumerate(zip(actions, deadlines), 1):
            wait_until(start + deadline, pyautogui)

            before = time.perf_counter()
            if action == BACKSPACE:
                pyautogui.press("backspace")
            elif action == "\n":
                pyautogui.press("enter")
            elif action == "\t":
                pyautogui.press("tab")
            else:
                pyautogui.write(action)
            now = time.perf_counter()

            emit_times.append(now - before)
            actual_intervals.append(now - last)
            last = now

            if index % 15 == 0 or index == len(actions):
                print(
                    f"\r{index}/{len(actions)} | {now - start:.1f}s / {target:.1f}s",
                    end="",
                    flush=True,
                )

        print()
        return {
            "target": target,
            "elapsed": last - start,
            "emit_times": emit_times,
            "actual_intervals": actual_intervals,
            "planned_intervals": intervals,
        }

    except (KeyboardInterrupt, pyautogui.FailSafeException):
        elapsed = time.perf_counter() - start if start is not None else 0
        print(f"\nStopped after {elapsed:.1f}s.")
        return None

    finally:
        pyautogui.PAUSE = original_pause


def histogram(values: list[float], bins: int = 12, width: int = 30) -> str:
    if not values:
        return "(no intervals)"

    lo, hi = min(values), max(values)
    if lo == hi:
        return f"{lo:7.2f}s | {'#' * width} {len(values)}"

    step = (hi - lo) / bins
    counts = [0] * bins

    for value in values:
        counts[min(int((value - lo) / step), bins - 1)] += 1

    peak = max(counts)
    return "\n".join(
        f"{lo + index * step:7.2f}s | {'#' * round(width * count / peak)} {count}"
        for index, count in enumerate(counts)
    )


def report(result: dict | None, chars: int) -> None:
    if result is None:
        return

    elapsed = result["elapsed"]
    planned = result["planned_intervals"]
    emits = result["emit_times"]
    wpm = chars / 5 * 60 / elapsed if elapsed else 0
    std = statistics.stdev(planned) if len(planned) > 1 else 0

    print(f"Target: {result['target']:.3f}s")
    print(f"Elapsed: {elapsed:.3f}s")
    print(f"Difference: {(elapsed - result['target']) * 1000:+.1f}ms")
    print(f"Speed: {wpm:.1f} WPM")
    print(f"Key press time: {statistics.mean(emits) * 1000:.2f}ms avg, {max(emits) * 1000:.2f}ms max")
    print(f"Planned intervals: {statistics.mean(planned):.2f}s avg, "
          f"{statistics.median(planned):.2f}s median, {std:.2f}s stdev")
    print(histogram(planned))


def main() -> None:
    profile = TypingProfile()

    try:
        actions = build_actions(TEXT, profile)
        intervals = fit_duration(generate_intervals(actions, profile), TARGET_DURATION)
        report(run(actions, intervals), len(TEXT))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except ModuleNotFoundError as error:
        if error.name != "pyautogui":
            raise
        raise SystemExit("Install PyAutoGUI: python -m pip install pyautogui") from None


if __name__ == "__main__":
    main()
