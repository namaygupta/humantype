#!/usr/bin/env python3
"""Typing Lab | an inspectable, local copy-typing experiment. Python 3.10+.

Run: python typing_lab.py
Paste into the page that opens, or set the two values below. No pip packages.
Headless example: python typing_lab.py --file passage.txt --analyze --seed 42
The browser UI, quantitative measures and Windows output are independent
consumers of the same Python timeline. See --help and the accompanying guide.
"""

from __future__ import annotations

DURATION = "auto"  # Seconds (e.g. 45), "90s", "2.5m", or "auto" for unpaced.
TEXT_STREAM = ""   # Optional. Paste between triple quotes here or use the page.

import argparse
import collections
import heapq
import json
import math
from pathlib import Path
import random
import re
import secrets
import statistics
import string
import sys
import time
import unicodedata as ud
from dataclasses import dataclass
from typing import Iterator

VERSION = "1.2"
US = 1_000_000
LIMIT = 200_000
BACK = "\b"
SAMPLE = ("I kept the first draft. It was only four lines long, and the third line "
          "was wrong.\n\nAt 2:17, I changed one word. The rest finally made sense.")
LETTERS = frozenset(string.ascii_letters)


def duration_us(value: str | float | None) -> int | None:
    """Quantize the target once. All public timestamps are integer microseconds."""
    s = str(value).strip().lower()
    if value is None or s == "auto":
        return None
    m = re.fullmatch(r"(\d+(?:\.\d*)?|\.\d+)\s*(s|sec|seconds?|m|min|minutes?)?", s)
    if not m:
        raise ValueError("Use a duration like 45, 45s, 1.5m or auto.")
    seconds = float(m[1]) * (60 if (m[2] or "").startswith("m") else 1)
    if not 0 < seconds <= 604800 or round(seconds * US) == 0:
        raise ValueError("Duration must be positive and at most 7 days.")
    return round(seconds * US)


def choose_seed(value: int | str | None) -> int:
    if value is None or value == "":
        return secrets.randbits(48)
    if not re.fullmatch(r"[0-9]{1,19}", str(value)):
        raise ValueError("Use a seed of 1 to 19 decimal digits or leave it blank.")
    return int(value)


def prepare(text: str) -> str:
    if not isinstance(text, str) or len(text) > LIMIT:
        raise ValueError(f"Enter at most {LIMIT:,} Unicode code points.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ValueError("Paste a passage first.")
    for c in text:
        if c not in "\n\t" and ud.category(c) in ("Cs", "Cc"):
            raise ValueError(f"Remove unsupported control or surrogate U+{ord(c):04X}.")
    return text


def units(text: str) -> list[str]:
    """Group common combining/emoji sequences without changing the source.

    A practical subset, not a complete implementation of Unicode UAX #29.
    Mistakes are confined to single, plain ASCII letters.
    """
    out = []
    start = 0
    join = False
    regional = 0
    for i, c in enumerate(text):
        n = ord(c)
        flag = 0x1F1E6 <= n <= 0x1F1FF
        extend = (ud.category(c).startswith("M") or 0x1F3FB <= n <= 0x1F3FF
                  or 0xE0020 <= n <= 0xE007F or c == "\u200d"
                  or (flag and regional % 2 == 1) or join)
        if i and (not extend or c.isspace() or text[i-1].isspace()):
            out.append(text[start:i])
            start = i
        join = c == "\u200d" or ud.combining(c) == 9
        regional = regional + 1 if flag else 0
    if text:
        out.append(text[start:])
    return out


# Coordinate units are key widths. 0..3 and 4..7 are left and right fingers.
# One thumb for space, -1 for an abstract unit with no physical key mapping.
ROWS = ("1234567890-=", "qwertyuiop[]\\", "asdfghjkl;'", "zxcvbnm,./")
SHIFTED = '~!@#$%^&*()_+{}|:"<>?'
PLAIN = "`1234567890-=[]\\;',./"
BASE = dict(zip(SHIFTED, PLAIN))
BOARD = {ch: (x + off, y, (0, 1, 2, 3, 3, 4, 4, 5, 6, 7)[min(x, 9)])
         for y, (row, off) in enumerate(zip(ROWS, (-0.5, 0, 0.25, 0.75)))
         for x, ch in enumerate(row)}
BOARD.update({" ": (4.5, 4, 8), "\n": (11.5, 2, 7), BACK: (12, 0, 7),
              "\t": (-1, 1, 0), "`": (-1.5, 0, 0)})
NEAR = {c: [b for b in string.ascii_lowercase
            if b != c and math.dist(BOARD[b][:2], BOARD[c][:2]) <= 1.30]
        for c in string.ascii_lowercase}
COMMON = set(("the of to a and in is it that for on as with was he be you at by this "
              "are or from an i not have we but his they one all would there their "
              "what so up out if about who get which go me when can like time no "
              "just him know take into your some could them more my then now do how "
              "our only other two its first new also back after use good her she").split())
PAIRS = set(("th he in er an re on at en nd ti es or te of ed is it al ar st to nt ng "
             "se ha as ou io le ve co me de hi ri ro ic ne ea ra ce li ch ll be ma si "
             "om ur qu ck sh oo ee ai wa we wh ly us un tr pr ov ie ow ss").split())


def key(c: str) -> str:
    return BASE.get(c, c.lower() if c in LETTERS else c)


def transition(previous: str, current: str) -> tuple[float, float, int]:
    """Median motor multiplier, lower bound in seconds and effector index."""
    a, b = BOARD.get(key(previous)), BOARD.get(key(current))
    if b is None:
        return 1.43, .065, -1
    factor, floor = 1., .041
    if a and a[2] == b[2]:
        dist = math.dist(a[:2], b[:2])
        factor, floor = (1.07, .079) if dist == 0 else (1.28 + .10 * math.log1p(dist), .085)
    elif a and 8 not in (a[2], b[2]):
        factor = .89 if (a[2] < 4) != (b[2] < 4) else 1.035
    if (previous + current).lower() in PAIRS and previous:
        factor *= .92
    if current in BASE or current.isupper():
        factor *= 1.19
    if current in ("\n", "\t"):
        factor *= 1.25
    if current == BACK:
        factor = .67 if previous == BACK else 1.17
    return factor, floor, b[2]


def loglogistic(rng: random.Random, shape: float) -> float:
    """Unit median, winsorized at the 0.5 and 99.5 percentiles."""
    u = min(.995, max(.005, rng.random()))
    return (u / (1 - u)) ** (1 / shape)


def chunks(seq: list[str]) -> Iterator[tuple[list[str], int]]:
    """Include trailing spaces in a chunk. Bound preview even for a long URL."""
    i, boundary = 0, 4
    while i < len(seq):
        stop = min(i + 28, len(seq))
        j = i
        while j < stop and not seq[j].isspace():
            j += 1
        while j < stop and seq[j].isspace():
            j += 1
        block = seq[i:j]
        yield block, boundary
        last = "".join(block).rstrip().rstrip("\"'”’»)]}")
        if "\n" in block:
            boundary = 3
        elif last.endswith((".", "!", "?", "…", "。", "！", "？")):
            boundary = 2
        elif last.endswith((",", ":", ";", "—", "，")):
            boundary = 1
        else:
            boundary = 0
        i = j


def difficulty(block: list[str], seen: collections.Counter) -> float:
    """Lexical prior and session familiarity. No external dictionary required."""
    token = "".join(block).strip().casefold().strip(string.punctuation + "“”‘’…")
    if not token:
        return .25
    exposure = seen[token]
    seen[token] += 1
    unusual = sum(c not in LETTERS for c in token) / len(token)
    pairs = sum(a+b in PAIRS for a, b in zip(token, token[1:]))
    load = (.25 + .058 * min(len(token), 16) + .38 * (token not in COMMON)
            + .60 * unusual - .33 * pairs / max(1, len(token)-1))
    return max(.12, load / (1 + .26 * math.log1p(exposure)))


@dataclass(slots=True)
class Stroke:
    char: str
    action: str
    error: str
    mode: str
    boundary: int   # -1 inside chunk, 0 plain, 1 clause, 2 sentence, 3 line, 4 start
    finger: int
    floor: float
    motor: float
    hold: float
    plan: float = 0.
    monitor: float = 0.
    idle: float = 0.


def slip(block: list[str], start: int, rng: random.Random) -> tuple[str, list[str], int]:
    """Generate a wrong suffix and where to resume after deleting and retrying it."""
    c = block[start]
    can_pair = (start + 1 < len(block) and block[start+1] in LETTERS
                and c != block[start+1])
    u = rng.random()
    take = 1
    if u < .22 and can_pair:
        kind, wrong, take = "transpose", [block[start+1], c], 2
    elif u < .38 and can_pair:
        kind, wrong, take = "omit", [block[start+1]], 2
    elif .38 <= u < .56:
        kind, wrong = "duplicate", [c, c]
    else:
        other = rng.choice(NEAR[c.lower()])
        kind, wrong = "substitute", [other.upper() if c.isupper() else other]
    end = start + take
    # The typist may continue before detecting the error. Never cross a word.
    while (end < len(block) and end < start + take + 5 and block[end] in LETTERS
           and rng.random() < .54):
        end += 1
    return kind, wrong + block[start+take:end], end


class Typist:
    """Two timescales of preparation and execution plus error monitoring."""

    def __init__(self, seed: int):
        # Isolated random streams keep changes to one part from consuming all
        # subsequent draws in the others. Never rely on process-salted hash().
        self.brain, self.hand, self.errors, self.holds = (
            random.Random(f"typing-lab:{seed}:{name}")
            for name in ("plan", "move", "slip", "hold"))
        # Between-session differences in proficiency and error propensity
        # coexist with the opposite within-session pressure to trade accuracy
        # for speed. Coarse scales informed by Dhakal et al., CHI 2018, Table 3.
        self.base = min(.335, max(.091, self.brain.lognormvariate(math.log(.158), .295)))
        self.hold = self.brain.uniform(.094, .129) + .068 * (self.base - .158)
        self.slip_rate = .043 * (self.base / .158)**.60 * self.errors.lognormvariate(-.09, .42)
        self.speed = self.rhythm = self.caution = self.preview = 0.
        self.mode, self.remaining = "fluent", 0
        self.previous = ""
        self.seen = collections.Counter()
        self.active = 0.
        self.next_rest = self.brain.gammavariate(2.8, 31.)

    def prepare_chunk(self, load: float, boundary: int) -> tuple[float, float]:
        r = self.brain
        # Semi-Markov attention: gamma-distributed dwell times in chunks.
        if self.remaining <= 0:
            self.mode = r.choices(("fluent", "careful", "distracted"), (.60, .28, .12))[0]
            span = {"fluent": 6., "careful": 3.5, "distracted": 1.8}[self.mode]
            self.remaining = max(1, round(r.gammavariate(2.5, span / 2.5)))
        self.remaining -= 1
        # Innovation scaled for a stationary standard deviation of .15.
        self.speed = .82 * self.speed + .15 * math.sqrt(1 - .82**2) * r.gauss(0, 1)
        cost = (.062 + .155 * load) * r.lognormvariate(0, .37)
        cost *= {"fluent": .88, "careful": 1.24, "distracted": 1.65}[self.mode]
        # Planning can proceed while the last word is still being typed.
        wait = max(0., cost - self.preview)
        if boundary:
            wait += (0., .118, .34, .71, .26)[boundary] * r.lognormvariate(0, .54)
        if r.random() < (.015 + .022 * load + .12 * (self.mode == "distracted")):
            wait += r.lognormvariate(-.67, .59)
        rest = 0.
        if self.active >= self.next_rest:
            rest = 2 + r.lognormvariate(1.18, .55)
            self.active = 0.
            self.next_rest = r.gammavariate(2.8, 31.)
            self.speed *= .32
            self.rhythm = 0.
        return (max(.075, wait) if boundary == 4 else wait), rest

    def stroke(self, c: str, action: str = "type", error: str = "") -> Stroke:
        factor, floor, finger = transition(self.previous, c)
        r = self.hand
        self.rhythm = .58 * self.rhythm + math.sqrt(1 - .58**2) * .125 * r.gauss(0, 1)
        mood = {"fluent": -.046, "careful": .091, "distracted": .13}[self.mode]
        median = self.base * factor * math.exp(self.speed + self.rhythm + mood + self.caution)
        shape = 3.5 if self.mode == "distracted" else 4.65
        motor = floor + max(.022, median - floor) * loglogistic(r, shape)
        monitor = 0.
        if action == "erase" and self.previous != BACK:
            monitor = .09 + r.lognormvariate(-1.56, .44)
            self.caution = .30
        elif self.previous == BACK and action == "retry":
            monitor = r.lognormvariate(-2.43, .39)
        if action != "erase":
            self.caution *= .73
        hold = .034 + (self.hold - .034) * loglogistic(self.holds, 5.2)
        self.previous = c
        return Stroke(c, action, error, self.mode, -1, finger, floor, motor, hold,
                      monitor=monitor)

    def generate(self, seq: list[str]) -> list[Stroke]:
        out = []
        for block, boundary in chunks(seq):
            load = difficulty(block, self.seen)
            wait, rest = self.prepare_chunk(load, boundary)
            first = len(out)
            i = 0
            while i < len(block):
                c = block[i]
                if c in LETTERS:
                    factor = transition(self.previous, c)[0]
                    pressure = .68 * (self.mode == "distracted") - .45 * (self.mode == "careful")
                    pressure += .32 * load + .72 * (factor - 1) - self.speed - 2 * self.caution
                    if self.errors.random() < min(.13, self.slip_rate * math.exp(pressure)):
                        kind, wrong, end = slip(block, i, self.errors)
                        for k, letter in enumerate(wrong):
                            out.append(self.stroke(letter, "slip" if k == 0 else "continue",
                                                   kind if k == 0 else ""))
                        for _ in wrong:
                            out.append(self.stroke(BACK, "erase"))
                        for letter in block[i:end]:
                            out.append(self.stroke(letter, "retry"))
                        i = end
                        continue
                out.append(self.stroke(c))
                i += 1
            out[first].boundary = boundary
            out[first].plan, out[first].idle = wait, rest
            productive = sum(s.motor for s in out[first:] if s.action == "type")
            self.preview = min(.52, productive * (.19 if self.mode == "distracted" else .34))
            self.active += sum(s.motor + s.plan + s.monitor for s in out[first:])
        return out


# Duration conditioning operates on the *free parts* of each delay.
# Order: movement, preparation, error monitoring, off-task time.
ELASTICITY = (1., 2.7, 1.45, 3.8)
CAP = (1.50, 2.65, 1.85, 1.80)


def floors(s: Stroke) -> tuple[float, float, float, float]:
    return (s.floor, .075 if s.boundary == 4 else 0.,
            min(.055, .5 * s.monitor), 2. if s.idle else 0.)


def parts(s: Stroke) -> tuple[float, float, float, float]:
    return s.motor, s.plan, s.monitor, s.idle


def scales(free: list[float], goal: float) -> tuple[float, ...]:
    """Bounded relative-entropy projection, just four totals per iteration.

    Minimize sum((x log(x/r) - x + r) / elasticity) under a fixed sum and
    0 <= x <= cap*r. The KKT equations give a monotone scalar root.
    """
    lo, hi = -50., 1.
    for _ in range(64):
        mid = (lo + hi) * .5
        ratios = tuple(min(c, math.exp(mid * e)) for c, e in zip(CAP, ELASTICITY))
        if math.fsum(x*y for x, y in zip(free, ratios)) < goal:
            lo = mid
        else:
            hi = mid
    return ratios


def add_breaks(strokes: list[Stroke], excess: float, seed: int) -> None:
    """Prefer stronger boundaries. Sample without replacement by exponential races."""
    rng = random.Random(f"rests:{seed}")
    sites = [i for i, s in enumerate(strokes) if i and s.boundary >= 0] or [0]
    count = min(len(sites), max(1, round(excess / 18)))
    chosen = heapq.nsmallest(count, sites, key=lambda i: rng.expovariate(
        (1., 2.2, 4.5, 7., 1.)[strokes[i].boundary]))
    weights = [rng.gammavariate(2.2, 1.) for _ in chosen]
    norm = math.fsum(weights)
    for index, w in zip(chosen, weights):
        amount = 2 + (excess - 2 * count) * w / norm
        strokes[index].idle += amount


def condition(strokes: list[Stroke], target: int | None, seed: int) -> tuple[int, int, list[str]]:
    """Retain the action sequence. Make extreme time requests visible to the user."""
    tail = strokes[-1].hold
    raw = [math.fsum(getattr(s, name) for s in strokes)
           for name in ("motor", "plan", "monitor", "idle")]
    baseline = round((math.fsum(raw) + tail) * US)
    if target is None or target == baseline:
        return baseline, baseline, []
    notes = []
    budget = target / US - tail
    # Remove optional rests before they would force an aggressive motor speed.
    if raw[3] and budget < .80 * sum(raw[:3]) + raw[3]:
        for s in strokes:
            s.idle = 0.
        raw[3] = 0.
        notes.append("The deadline removed optional breaks.")
    lower = [math.fsum(floors(s)[k] for s in strokes) for k in range(4)]
    free = [max(0., a-b) for a, b in zip(raw, lower)]
    base = math.fsum(lower)
    minimum = base + tail + .10 * free[0]
    if target / US < minimum:
        raise ValueError(f"Too short for this trace. Try at least {math.ceil(minimum*100)/100:.2f}s "
                         f"with seed {seed}, or use auto ({baseline/US:.2f}s).")
    limit = math.fsum(x*c for x, c in zip(free, CAP))
    extra = max(0., budget - base - limit)
    ratios = scales(free, min(budget - base, limit))
    for s in strokes:
        s.motor, s.plan, s.monitor, s.idle = (
            low + (x - low) * m for low, x, m in zip(floors(s), parts(s), ratios))
    if extra >= 2:
        add_breaks(strokes, extra, seed)
        if strokes[0].idle:
            notes.append("Only one chunk. Extra time falls before the first press.")
        else:
            notes.append("Extra time was assigned to inactivity at text boundaries.")
    elif extra > 0:
        # A sub-two-second residual is a pause, not an off-task episode.
        max(strokes, key=lambda s: s.plan).plan += extra
    if ratios[0] < .48:
        notes.append("Strong time compression. This is a speed stress test.")
    return target, baseline, notes


def timestamp(strokes: list[Stroke], total: int) -> list[dict]:
    """Round cumulative time, not each wait. Constrain reuse of each finger."""
    events, last = [], {}
    t, tick = 0., 0
    for s in strokes:
        prior = tick
        widths = []
        for interval in (s.idle, s.plan, s.monitor, s.motor):
            t += interval * US
            new = round(t)
            widths.append(new - tick)
            tick = new
        if s.finger in last:
            p = last[s.finger]
            p["up_us"] = min(p["up_us"], tick - 6_000)
        event = dict(text="" if s.char == BACK else s.char, action=s.action,
                     error=s.error, mode=s.mode, boundary=s.boundary, finger=s.finger,
                     down_us=tick, up_us=min(total, tick + round(s.hold * US)),
                     idle_us=widths[0], plan_us=widths[1], monitor_us=widths[2],
                     motor_us=tick-prior-sum(widths[:3]))
        events.append(event)
        if s.finger >= 0:
            last[s.finger] = event
    events[-1]["up_us"] = total
    return events


def replay(events: list[dict], total: int) -> str:
    """Independent event consumer. Check invariants even under python -O."""
    buf, released = [], {}
    last = 0
    for e in events:
        down, up, f = e["down_us"], e["up_us"], e["finger"]
        if not last < down < up <= total or (f >= 0 and released.get(f, 0) > down):
            raise RuntimeError("Invalid timing or finger collision.")
        if down - last != sum(e[k] for k in ("motor_us", "plan_us", "monitor_us", "idle_us")):
            raise RuntimeError("The time budget does not reconcile.")
        last, released[f] = down, up
        if e["action"] == "erase":
            if not buf:
                raise RuntimeError("Invalid backspace.")
            buf.pop()
        else:
            buf.append(e["text"])
    if events[-1]["up_us"] != total:
        raise RuntimeError("The final release missed the deadline.")
    return "".join(buf)


def quantile(sorted_values: list, p: float) -> float:
    v = (len(sorted_values) - 1) * p
    i = int(v)
    return sorted_values[i] + (v-i) * (sorted_values[math.ceil(v)] - sorted_values[i])


def lag_one(gaps: list[float]) -> float | None:
    """Biased lag-one autocorrelation of log inter-press times."""
    if len(gaps) < 3:
        return None
    logs = [math.log(x) for x in gaps]
    mean = statistics.fmean(logs)
    z = [x-mean for x in logs]
    ss = math.fsum(x*x for x in z)
    if ss <= 1e-15:
        return None
    return math.fsum(a*b for a, b in zip(z, z[1:])) / ss


def study(text: str, count: int, seed: int | str | None = None) -> dict:
    """Replicate self-paced sessions. Shuffle each run's intervals as a control.

    The shuffled series preserves *every* gap and the duration, but loses the
    pairing between a delay and its position in the passage. It is a statistical
    control only. It need not satisfy the mechanics of finger reuse.
    """
    first = choose_seed(seed)
    if not 2 <= count <= 10_000 or first + count > 10**19:
        raise ValueError("Use 2 to 10,000 runs and a seed range within 19 digits.")
    values = collections.defaultdict(list)
    for run in range(first, first + count):
        plan = simulate(text, seed=run)
        ev, stats = plan["events"], plan["stats"]
        if len(ev) < 4:
            raise ValueError("Use a longer passage for repeated trials.")
        for field in ("wpm", "mean_hold_ms", "iki_median_ms", "kspc", "rollover"):
            values[field].append(stats[field])
        values["backspace_fraction"].append(stats["backspaces"] / len(ev))
        gaps = [(b["down_us"] - a["down_us"]) / 1000 for a, b in zip(ev, ev[1:])]
        values["mean_gap_ms"].append(statistics.fmean(gaps))
        # Restrict this contrast to ordinary ASCII letters, excluding repairs,
        # punctuation and restarts after a correction. The same masks are used
        # on the shuffled series.
        start, middle = [], []
        for i, (a, b) in enumerate(zip(ev, ev[1:])):
            if a["action"] == b["action"] == "type" and b["text"] in LETTERS:
                if a["text"].isspace():
                    start.append(i)
                elif a["text"] in LETTERS:
                    middle.append(i)
        for label in ("model", "shuffled"):
            ac = lag_one(gaps)
            if ac is not None:
                values[label + "_log_lag1"].append(ac)
            if start and middle:
                diff = statistics.median(gaps[i] for i in start) - statistics.median(gaps[i] for i in middle)
                values[label + "_word_start_delta_ms"].append(diff)
            if label == "model":
                random.Random(f"control:{run}").shuffle(gaps)
    results = {}
    for name, samples in values.items():
        samples.sort()
        results[name] = dict(n=len(samples), mean=statistics.fmean(samples),
                             sd=statistics.stdev(samples) if len(samples) > 1 else None,
                             p05=quantile(samples, .05), p95=quantile(samples, .95))
    return dict(version=VERSION, first_seed=str(first), sessions=count, mode="unpaced", metrics=results)


def diagnostics(events: list[dict], n: int, total: int) -> dict:
    """Inter-press metrics exclude startup and final release. Include repairs."""
    gaps = [(b["down_us"]-a["down_us"])/1000 for a, b in zip(events, events[1:])]
    lag = lag_one(gaps)
    gaps.sort()
    overlap = sum(b["down_us"] < a["up_us"] for a, b in zip(events, events[1:]))
    breakdown = {k: sum(e[k + "_us"] for e in events)
                 for k in ("motor", "plan", "monitor", "idle")}
    breakdown["release"] = total - events[-1]["down_us"]
    return dict(units=n, presses=len(events), wpm=n*12*US/total, kspc=len(events)/n,
                errors=dict(collections.Counter(e["error"] for e in events if e["error"])),
                backspaces=sum(e["action"] == "erase" for e in events),
                iki_median_ms=quantile(gaps, .5) if gaps else None,
                iki_p90_ms=quantile(gaps, .9) if gaps else None,
                mean_hold_ms=statistics.fmean(e["up_us"]-e["down_us"] for e in events)/1000,
                rollover=overlap/len(events), log_lag1=lag,
                shuffled_expectation=-1/len(gaps) if lag is not None else None,
                gaps_over_1s=sum(x >= 1000 for x in gaps), budget_us=breakdown)


def simulate(text: str, duration: str | float | None = None, seed: int | str | None = None) -> dict:
    """Pure with explicit seed. Output is JSON-serializable and contains the text."""
    text, target, seed = prepare(text), duration_us(duration), choose_seed(seed)
    seq = units(text)
    strokes = Typist(seed).generate(seq)
    total, free, notes = condition(strokes, target, seed)
    events = timestamp(strokes, total)
    del strokes
    if replay(events, total) != text:
        raise RuntimeError("Replay failed the exact-text check.")
    stats = diagnostics(events, len(seq), total)
    if stats["wpm"] > 120:
        notes.append("Over 120 WPM. Interpret this as a high-speed scenario.")
    if len(events) < 30:
        notes.append("Short passage. Timing statistics are unstable.")
    return dict(version=VERSION, seed=str(seed), target_us=target, duration_us=total,
                unpaced_us=free, stats=stats, notes=notes, events=events)


# Windows sends text at press deadlines after the user selects a field with F8.
def editor_packets():
    """Construct the native ABI once. Return the type and an event encoder."""
    import ctypes as ct

    class Keyboard(ct.Structure):
        _fields_ = [("vk", ct.c_uint16), ("scan", ct.c_uint16), ("flags", ct.c_uint32),
                    ("time", ct.c_uint32), ("extra", ct.c_size_t)]

    class Payload(ct.Union):
        # INPUT also needs room for MOUSEINPUT under the Windows ABI.
        _fields_ = [("kb", Keyboard), ("space", ct.c_byte * (32 if ct.sizeof(ct.c_void_p) == 8 else 24))]

    class Input(ct.Structure):
        _fields_ = [("kind", ct.c_uint32), ("data", Payload)]

    def packets(char: str):
        if char in (BACK, "\n"):
            codes = [(8 if char == BACK else 13, 0, 0)]
        else:
            data = char.encode("utf-16-le")
            codes = [(0, int.from_bytes(data[i:i+2], "little"), 4) for i in range(0, len(data), 2)]
        values = [Input(1, Payload(kb=Keyboard(v, u, flags | up, 0, 0)))
                  for v, u, flags in codes for up in (0, 2)]
        return (Input * len(values))(*values)

    return Input, packets


def windows_text(text: str, multiline: bool = False) -> str:
    """Prevent keyboard navigation and accidental form submission by default."""
    text = prepare(text).replace("\t", "    ")
    return text if multiline else re.sub(r"\n+", " ", text)


class WindowsKeyboard:
    """Local Windows events. No clipboard changes, hooks or keyboard logging."""

    def __init__(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        class GuiInfo(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("flags", wt.DWORD)] + [
                (key, wt.HWND) for key in ("active", "focus", "capture", "menu", "move", "caret")
            ] + [("rect", wt.RECT)]

        self.ct, self.gui = ct, GuiInfo()
        self.gui.size = ct.sizeof(GuiInfo)
        self.Input, self.packets = editor_packets()
        api = ct.WinDLL("user32", use_last_error=True)

        def bind(name, result, *args):
            f = getattr(api, name)
            f.restype, f.argtypes = result, list(args)
            return f

        self.foreground = bind("GetForegroundWindow", wt.HWND)
        self.info = bind("GetGUIThreadInfo", wt.BOOL, wt.DWORD, ct.POINTER(GuiInfo))
        self.key_state = bind("GetAsyncKeyState", ct.c_short, ct.c_int)
        self.send = bind("SendInput", wt.UINT, wt.UINT, ct.POINTER(self.Input), ct.c_int)
        self.register = bind("RegisterHotKey", wt.BOOL, wt.HWND, ct.c_int, wt.UINT, wt.UINT)
        self.unregister = bind("UnregisterHotKey", wt.BOOL, wt.HWND, ct.c_int)
        self.peek = bind("PeekMessageW", wt.BOOL, ct.c_void_p, wt.HWND, wt.UINT, wt.UINT, wt.UINT)
        # Include room for the platform-specific trailing MSG.lPrivate member.
        self.msg = ct.create_string_buffer(ct.sizeof(wt.MSG) + 8)

    def down(self, vk):
        return bool(self.key_state(vk) & 0x8000)

    def target(self):
        window = self.foreground()
        if not window or not self.info(0, self.ct.byref(self.gui)) or not self.gui.focus:
            raise RuntimeError("No focused control. Click inside a text field and try again.")
        return window, self.gui.focus

    def arm(self):
        # MOD_NOREPEAT, VK_F8. Only this worker owns the hotkey.
        if not self.register(None, 1, 0x4000, 0x77):
            raise RuntimeError("F8 is already in use. Release that shortcut and try again.")

    def triggered(self):
        # WM_HOTKEY, PM_REMOVE. No other keyboard events are read.
        return bool(self.peek(self.msg, None, 0x0312, 0x0312, 1))

    def disarm(self):
        self.unregister(None, 1)

    def emit(self, char):
        data = self.packets(char)
        if self.send(len(data), data, self.ct.sizeof(self.Input)) != len(data):
            raise RuntimeError("Windows blocked keyboard input. Stopped.")


def play_windows(trace: dict, cancelled=lambda: False, report=print, device=None) -> None:
    """Start in the focused field, even in another tab of the same browser."""
    if device is None:
        if sys.platform != "win32":
            raise ValueError("Desktop typing requires Windows.")
        device = WindowsKeyboard()
    if any(e["text"] == "\t" for e in trace["events"]):
        raise ValueError("Tabs can move focus. Replace them with spaces.")

    def check_stop():
        if cancelled() or device.down(27):
            raise RuntimeError("Stopped.")

    device.arm()
    try:
        report("Ready. Click the destination field and press F8 within 60 seconds.")
        expires = time.perf_counter() + 60
        while True:
            check_stop()
            if time.perf_counter() >= expires:
                raise RuntimeError("F8 timed out. Start another run when ready.")
            if device.triggered():
                target = device.target()
                break
            time.sleep(.012)
    finally:
        device.disarm()

    def wait(deadline):
        while True:
            check_stop()
            if device.target() != target:
                raise RuntimeError("Window or focused control changed. Stopped.")
            if any(device.down(vk) for vk in (1, 2, 4, 9, 16, 17, 18, 91, 92)):
                raise RuntimeError("Click, Tab or modifier detected. Stopped.")
            left = deadline - time.perf_counter()
            if left < -.40:
                raise RuntimeError("Playback fell behind by over 400 ms. Stopped.")
            if left <= 0:
                return
            time.sleep(min(.012, left))

    length = trace["duration_us"] / US
    report(f"Typing for {length:.1f}s. Hold Esc to stop.")
    start = time.perf_counter()
    events = trace["events"]
    for i, e in enumerate(events):
        wait(start + e["down_us"]/US)
        # A suspended process can resume with multiple pending edits. Fail
        # closed before sending any of them, including pending Backspaces.
        if i+1 < len(events) and time.perf_counter() >= start + events[i+1]["down_us"]/US:
            raise RuntimeError(f"Stopped after {i} presses. Multiple edits were overdue. "
                               "Check the destination before starting another run.")
        device.emit(e["text"] or BACK)
    wait(start + length)
    report(f"Finished sending keystrokes in {time.perf_counter()-start:.2f}s.")


class DesktopRun:
    """A single, cancellable playback. The HTTP handler never accepts raw key events."""
    def __init__(self):
        import threading
        self.cancel = threading.Event()
        self.worker = None
        self.message = ""

    def status(self):
        return dict(active=bool(self.worker and self.worker.is_alive()), message=self.message)

    def start(self, data):
        import threading
        if sys.platform != "win32":
            raise ValueError("Desktop typing requires Windows.")
        if self.status()["active"]:
            raise ValueError("Another typing run is active.")
        self.cancel.clear()
        self.message = "Preparing the passage…"

        def report(message):
            self.message = message

        def run():
            try:
                passage = windows_text(data.get("text"), data.get("multiline") is True)
                timeline = simulate(passage, data.get("duration"), data.get("seed"))
                if not self.cancel.is_set():
                    play_windows(timeline, self.cancel.is_set, report)
                else:
                    report("Stopped.")
            except (ValueError, RuntimeError, OSError) as exc:
                report(str(exc))
            except Exception:
                report("Windows playback failed. Check the terminal.")
                raise

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def close(self):
        self.cancel.set()
        if self.worker:
            self.worker.join(timeout=1)


# The page controls the local Python process. A physical F8 hotkey is required
# to start desktop playback. Trial measurements stay inside the tab.
PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Typing Lab</title>
<style>
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  body { margin: 24px; background: white; color: black; font: 15px/1.5 Arial, sans-serif; color-scheme: light; }
  main { max-width: 760px; margin: 0 auto; }
  h1 { font-size: 22px; margin: 0 0 16px; }
  h2 { font-size: 17px; margin: 0 0 12px; }
  p { margin: 8px 0; }
  button, input, textarea { font: inherit; color: black; background: white; accent-color: black; }
  button, input[type="text"] { border: 1px solid black; border-radius: 0; padding: 5px 9px; }
  button { cursor: pointer; }
  button:hover:not(:disabled) { background: black; color: white; }
  button:disabled { cursor: default; opacity: .5; }
  :focus-visible { outline: 2px solid black; outline-offset: 2px; }
  textarea { display: block; width: 100%; border: 1px solid black; border-radius: 0; padding: 10px; resize: vertical; }
  #source { min-height: 220px; margin: 6px 0; }
  input[type="text"] { width: 100px; }
  #seed { width: 180px; }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; margin: 12px 0; }
  .spread { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  small { font-size: 13px; }
  #stage { min-height: 150px; max-height: 300px; overflow: auto; border: 1px solid black; padding: 10px; white-space: pre-wrap; overflow-wrap: anywhere; }
  #typed::after { content: ""; border-left: 1px solid black; margin-left: 1px; }
  .done #typed::after { border: 0; }
  #seek { width: 100%; margin: 12px 0; }
  #message, #notes { margin: 10px 0; }
  #message:empty, #notes:empty { display: none; }
  .stats { margin: 16px 0; }
  .stat { display: flex; justify-content: space-between; gap: 16px; padding: 3px 0; }
  .stat strong { font-weight: normal; }
  details { margin: 16px 0; }
  summary { cursor: pointer; }
  #detail { margin-top: 8px; }
  #legend { margin: 8px 0; }
  footer { border-top: 1px solid black; padding-top: 12px; margin-top: 24px; }
  dialog { width: min(640px, 92vw); max-height: 85vh; overflow: auto; padding: 16px; background: white; color: black; border: 1px solid black; border-radius: 0; }
  dialog::backdrop { background: rgba(0, 0, 0, .25); }
  #reference { border: 1px solid black; padding: 10px; margin: 10px 0; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 200px; overflow: auto; }
  #trial { min-height: 100px; }
  table { width: 100%; border-collapse: collapse; margin: 12px 0; }
  th, td { border-bottom: 1px solid black; padding: 4px; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
  @media (max-width: 480px) { body { margin: 12px; } }
</style>
</head>
<body>
<main>
  <h1>Typing Lab</h1>
  <section id="entry">
    <label for="source">Text</label>
    <textarea id="source" spellcheck="false"></textarea>
    <div class="spread"><small id="count"></small><button id="example">Sample</button></div>
    <div class="row">
      <label for="duration">Duration</label>
      <input type="text" id="duration" value="auto" aria-describedby="hint">
      <small id="hint">auto, 45s or 2m</small>
      <button id="showseed">Set seed</button>
      <label id="seedlabel" hidden>Seed <input type="text" inputmode="numeric" id="seed" placeholder="Random"></label>
    </div>
    <div id="options" hidden>
      <label id="multilineLabel" hidden><input type="checkbox" id="multiline"> Keep line breaks (sends Enter)</label>
      <p><small>Line breaks become spaces by default. Tabs become four spaces. Esc stops typing.</small></p>
    </div>
    <div class="row">
      <button id="start">Start</button>
      <button id="windows" hidden>Type into Windows</button>
    </div>
  </section>
  <div id="message" role="alert"></div>
  <section id="player" hidden>
    <div class="spread"><span id="state"></span><span id="clock"></span></div>
    <div id="stage" dir="auto"><span id="typed"></span></div>
    <input type="range" id="seek" min="0" max="1" step="any" value="0" aria-label="Playback position">
    <div class="row">
      <button id="pause">Pause</button>
      <button id="finish">Skip to end</button>
      <button id="edit" hidden>Edit text</button>
      <button id="test">Compare typing</button>
      <button id="save">Save JSON</button>
    </div>
    <div id="notes"></div>
    <details>
      <summary>Statistics</summary>
      <div id="stats" class="stats"></div>
      <div id="detail"><div id="stamp"></div><div id="legend"></div><div id="summary"></div></div>
    </details>
  </section>
  <footer class="row"><button id="help">Help</button><button id="quit">Shut down</button></footer>
</main>
<dialog id="desktop">
  <h2>Type into Windows</h2>
  <p id="nativeStatus" role="status"></p>
  <p>Click a text field and press F8. Hold Esc to stop.</p>
  <p id="enterWarning" hidden><strong>Enter may submit a message or form.</strong></p>
  <button id="cancelRun">Cancel</button>
</dialog>
<dialog id="methods">
  <div class="spread"><h2>Help</h2><button id="closehelp">Close</button></div>
  <p>Enter text and a duration, or use auto. A seed repeats the same simulation for the same text and duration.</p>
  <p>Preview runs in this tab. On Windows, select Type into Windows, click a text field and press F8. Hold Esc to stop.</p>
  <p>The model assumes a QWERTY keyboard and English familiarity. It simulates copying existing text. Its attention states are hypotheses.</p>
  <p>Statistics cover the full simulated trace. WPM uses five text units per word. Overlap counts presses before the previous key is released.</p>
  <p>Text is processed locally. JSON exports include the simulated text. Comparison trials stay in this tab.</p>
</dialog>
<dialog id="trialbox">
  <div class="spread"><h2>Compare typing</h2><button id="closetrial">Close</button></div>
  <p>Copy the text below. Timing begins with the first edit.</p>
  <div id="reference" dir="auto"></div>
  <textarea id="trial" aria-label="Copy passage" spellcheck="false" autocapitalize="off" autocomplete="off" autocorrect="off"></textarea>
  <div class="spread"><div id="trialmsg" role="status"></div><button id="reset">Restart</button></div>
  <div id="comparison"></div>
</dialog>
<script>
"use strict";
const $=id=>document.getElementById(id);
const defaults=__INITIAL__;
const source=$("source"), typed=$("typed"), field=$("trial");
const fmt=n=>n.toLocaleString("en-US");
source.value=defaults.text;
$("duration").value=defaults.duration;
function seedBox(){ $("seedlabel").hidden=false; $("showseed").hidden=true; }
if(defaults.seed){seedBox();$("seed").value=defaults.seed}
$("showseed").onclick=()=>{seedBox();$("seed").focus()};
function count(){
  const n=Array.from(source.value).length;
  $("multilineLabel").hidden=!source.value.includes("\n");
  const match=$("duration").value.trim().match(/^(\d+(?:\.\d*)?|\.\d+)\s*(s|sec|seconds?|m|min|minutes?)?$/i);
  const sec=match ? Number(match[1]) * (/^m/i.test(match[2]||"")?60:1):0;
  const pace=sec>0&&n ? " · ~"+fmt(Math.round(n*12/sec))+" WPM":"";
  $("count").textContent=fmt(n)+" character"+(n===1?"":"s")+pace;
}
source.oninput=$("duration").oninput=count; count();
source.addEventListener("input",()=>{$("multiline").checked=false});
$("example").onclick=()=>{
  if(source.value && !confirm("Replace the current passage with the sample?"))return;
  source.value=defaults.sample; $("multiline").checked=false; count(); source.focus();
};
function request(path, data){
  return fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-Lab-Key":defaults.token},
    body:JSON.stringify(data)}).then(r=>r.json());
}
if(defaults.windows){
  $("windows").hidden=$("options").hidden=false;
  $("start").textContent="Preview";
}
let desktopActive=false;
$("windows").onclick=async()=>{
  if(desktopActive)return;
  const keep=$("multiline").checked&&source.value.includes("\n");
  const box=$("desktop"), status=$("nativeStatus");
  desktopActive=true;
  $("cancelRun").textContent="Cancel";
  $("enterWarning").hidden=!keep;
  status.textContent="Preparing the passage…";
  box.showModal();
  try{
    let job=await request("windows",{text:source.value,duration:$("duration").value,
      seed:$("seed").value,multiline:keep});
    while(job.active){
      status.textContent=job.message;
      await new Promise(resolve=>setTimeout(resolve,250));
      job=await request("status",{});
    }
    status.textContent=job.error||job.message;
  }catch{
    status.textContent="Lost connection. Hold Esc to stop any active typing.";
  }finally{
    desktopActive=false;
    $("cancelRun").textContent="Close";
  }
};
async function cancelDesktop(){
  if(!desktopActive){$("desktop").close();return}
  try{await request("cancel",{})}catch{$("nativeStatus").textContent="Hold Esc to stop typing."}
}
$("cancelRun").onclick=cancelDesktop;
$("desktop").oncancel=e=>{e.preventDefault();cancelDesktop()};
window.addEventListener("pagehide",()=>{
 if(desktopActive)fetch("cancel",{method:"POST",keepalive:true,headers:{
 "Content-Type":"application/json","X-Lab-Key":defaults.token},body:"{}"}).catch(()=>{});
});
$("quit").onclick=async()=>{
  stop();
  try{await request("stop",{});document.body.textContent="Typing Lab has stopped. You can close this tab."}
  catch{ $("message").textContent="Could not reach the local server. Close its terminal to stop it." }
};
let trace,events,total,frame,started,t=0,index=0,running=false,buffer=[],delay=0,lastPaint=-1;
function clock(us){
  const dec=Math.floor(us/100000);
  return Math.floor(dec/600)+":"+String(Math.floor(dec/10)%60).padStart(2,"0")+"."+dec%10;
}
function stop(){running=false;cancelAnimationFrame(frame)}
function render(now,force=false){
  t=Math.min(total,Math.max(0,now));
  if(t>=total)stop();
  if(force||index&&events[index-1].down_us>t){
    index=0;buffer=[];lastPaint=-1;
  }
  while(index<events.length && events[index].down_us<=t){
    const e=events[index++];
    if(e.action==="erase")buffer.pop();else buffer.push(e.text);
  }
  if(lastPaint!==index){
    if(lastPaint>=0 && index===lastPaint+1 && events[index-1].action!=="erase"){
      typed.firstChild.appendData(events[index-1].text);
    }else typed.replaceChildren(document.createTextNode(buffer.join("")));
    lastPaint=index;
    $("stage").scrollTop=$("stage").scrollHeight;
  }
  const next=events[index],left=t-(index?events[index-1].down_us:0);
  let state="Typing";
  if(next){
    if(left<next.idle_us)state="Inactive · "+clock(next.idle_us-left)+" left";
    else if(left<next.idle_us+next.plan_us)state="Planning";
    else if(next.action==="erase"||next.action==="retry")state="Correcting";
  }
  $("state").textContent=t>=total?"Complete":running?state:"Paused · "+state.toLowerCase();
  $("stage").classList.toggle("done",t>=total);
  $("clock").textContent=clock(t)+" / "+clock(total);
  $("seek").value=t/total;
  $("pause").textContent=t>=total?"Replay":running?"Pause":"Resume";
  $("finish").hidden=t>=total;
}
function tick(){
  const elapsed=(performance.now()-started)*1000;
  // Never paint a backlog in a single animation frame during real-time play.
  // Explicit scrubbing, replay and skip-to-end still operate on the full trace.
  if(index+1<events.length && elapsed>=events[index+1].down_us){
    freezePreview("Rendering fell behind");
    return;
  }
  if(elapsed>=total)delay=Math.max(0,(elapsed-total)/1000);
  render(elapsed);
  if(running)frame=requestAnimationFrame(tick);else stamp();
}
function play(){
  stop();
  if(t>=total){render(0,true);delay=0;stamp()}
  running=true;started=performance.now()-t/1000;tick();
}
function pause(){stop();render(t)}
function freezePreview(reason){
  if(!running)return;
  pause();
  $("state").textContent="Paused · "+reason;
}
document.addEventListener("visibilitychange",()=>{
  if(document.hidden)freezePreview("Tab hidden");
});
$("pause").onclick=()=>running?pause():play();
$("finish").onclick=()=>{stop();render(total)};
$("seek").oninput=()=>{stop();render(Number($("seek").value)*total)};
$("edit").onclick=()=>{
  stop();$("player").hidden=true;$("edit").hidden=true;$("entry").hidden=false;
  $("message").textContent="";source.focus();
};
$("help").onclick=()=>{if(running)pause();$("methods").showModal()};
$("closehelp").onclick=()=>$("methods").close();
$("save").onclick=()=>{
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([JSON.stringify(trace)],{type:"application/json"}));
  a.download="typing-"+trace.seed+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
};
function stamp(){
  $("stamp").textContent="Seed "+trace.seed+" · Auto "+(trace.unpaced_us/1e6).toFixed(3)+"s · Planned "+
   (total/1e6).toFixed(3)+"s · Built in "+trace.build_ms.toFixed(1)+" ms"+
   (delay?" · Final frame +"+delay.toFixed(1)+" ms":"");
}
function metrics(){
  const s=trace.stats, fix=Object.values(s.errors).reduce((a,b)=>a+b,0);
  $("stats").replaceChildren();
  for(const [name,value] of [["Net WPM",s.wpm.toFixed(1)],["Key presses",fmt(s.presses)],
    ["Corrections",fix],["Median gap",s.iki_median_ms===null?"—":Math.round(s.iki_median_ms)+" ms"],
    ["Overlap",(100*s.rollover).toFixed(1)+"%"]]){
    const el=document.createElement("div");el.className="stat";
    const label=document.createElement("small"),n=document.createElement("strong");
    label.textContent=name;n.textContent=value;el.append(label,n);$("stats").append(el);
  }
  $("notes").textContent=trace.notes.join(" ");stamp();
  $("legend").replaceChildren();
  for(const [k,label] of [["motor","Movement"],["plan","Planning"],
    ["monitor","Error monitoring"],["idle","Inactive"],["release","Final hold"]]){
    const item=document.createElement("div");
    item.textContent=label+": "+(s.budget_us[k]/1e6).toFixed(2)+"s";
    $("legend").append(item);
  }
  $("summary").textContent=s.backspaces+" backspaces · "+s.kspc.toFixed(3)+" presses per unit · "+
    s.mean_hold_ms.toFixed(1)+" ms mean hold · "+s.gaps_over_1s+" gaps ≥ 1s"+
    (s.log_lag1===null?"":" · Log gap correlation "+s.log_lag1.toFixed(3)+
    " (expected after shuffling "+s.shuffled_expectation.toFixed(3)+")");
}
$("start").onclick=async()=>{
  const b=$("start"), controls=document.querySelectorAll("#entry button, #entry input, #source");
  for(const control of controls)control.disabled=true;
  b.textContent="Building…";$("message").textContent="";
  try{
    const result=await request("plan",{text:source.value,duration:$("duration").value,seed:$("seed").value});
    if(result.error)throw Error(result.error);
    trace=result;events=trace.events;total=trace.duration_us;
    $("entry").hidden=true;$("player").hidden=false;$("edit").hidden=false;
    delay=0;metrics();render(0,true);play();
  }catch(err){$("message").textContent=err.message==="Failed to fetch"?"Restart the Python script to reconnect.":err.message}
  finally{for(const control of controls)control.disabled=false;b.textContent=defaults.windows?"Preview":"Start"}
};
// The trial uses insert/delete timestamps only. No document-wide key listener.
let trialTimes=[],priorText="",reference="";
function resetTrial(){
  trialTimes=[];priorText="";field.value="";field.disabled=false;
  $("trialmsg").textContent="";$("comparison").replaceChildren();
  $("reference").textContent=reference;field.focus();
}
$("test").onclick=()=>{
  pause();
  reference=events.reduce((a,e)=>{if(e.action==="erase")a.pop();else a.push(e.text);return a},[]).join("");
  $("trialbox").showModal();resetTrial();
};
$("reset").onclick=resetTrial;
$("closetrial").onclick=()=>$("trialbox").close();
$("trialbox").onclose=()=>{trialTimes=[];priorText="";field.value="";$("comparison").replaceChildren()};
function manualOnly(e){e.preventDefault();$("trialmsg").textContent="Use single edits at the end of the passage."}
field.onpaste=field.ondrop=field.oncut=manualOnly;
field.onbeforeinput=e=>{
  if(!["insertText","insertLineBreak","insertParagraph","deleteContentBackward"].includes(e.inputType)
    ||field.selectionStart!==field.value.length||field.selectionEnd!==field.value.length
    ||e.isComposing||(e.data&&Array.from(e.data).length>1))manualOnly(e);
};
field.onkeydown=e=>{
  if(e.key==="Tab"&&!e.shiftKey&&reference[priorText.length]==="\t"){
    e.preventDefault();field.value=priorText+"\t";recordEdit(performance.now());
  }
};
field.oninput=e=>{
  if(e.isComposing||!(field.value.startsWith(priorText)||priorText.startsWith(field.value))){
    field.value=priorText;manualOnly(e);return;
  }
  recordEdit(performance.now());
};
function recordEdit(ms){
  const v=field.value;
  if(v===priorText)return;
  trialTimes.push(ms);priorText=v;
  if(v===reference){field.disabled=true;$("trialmsg").textContent="Passage matched.";compare();return}
  let k=0;
  while(k<v.length&&v[k]===reference[k])k++;
  $("trialmsg").textContent=k<v.length?"First mismatch at position "+(k+1)+". Use Backspace.":"";
  // Show a moving window of the prompt for long passages.
  if(reference.length>260)$("reference").textContent=(k>45?"…":"")+reference.slice(Math.max(0,k-45),k+190);
}
function gaps(times){return times.slice(1).map((x,i)=>x-times[i])}
function sorted(a){return a.slice().sort((x,y)=>x-y)}
function quant(a,p){
  const pos=(a.length-1)*p,i=Math.floor(pos);
  return a[i]+(pos-i)*(a[Math.ceil(pos)]-a[i]);
}
// Exact 1-D Wasserstein distance in ms. Integrate |F-G| between consecutive
// sample values. Different numbers of backspaces are allowed.
function distance(a,b){
  let i=0,j=0,last=Math.min(a[0],b[0]),area=0;
  while(i<a.length||j<b.length){
    const x=Math.min(a[i]??Infinity,b[j]??Infinity);
    area+=(x-last)*Math.abs(i/a.length-j/b.length);
    while(a[i]===x)i++;
    while(b[j]===x)j++;
    last=x;
  }
  return area;
}
function lag(a){
  if(a.length<3||a.some(x=>x<=0))return "—";
  const logs=a.map(Math.log);
  const mean=logs.reduce((a,b)=>a+b,0)/a.length,z=logs.map(x=>x-mean);
  let ss=0,cross=0;
  for(let i=0;i<z.length;i++){ss+=z[i]**2;if(i)cross+=z[i]*z[i-1]}
  return ss>1e-15?(cross/ss).toFixed(3):"—";
}
// Compare edit sequences locally. These descriptive measures never feed the
// generator, saved trace or Windows adapter.
function rhythm(a){
  const bursts=[];
  let count=1,paused=0;
  for(const gap of a){
    if(gap>=1000){bursts.push(count);count=1;paused+=gap}
    else count++;
  }
  bursts.push(count);
  const changes=[];
  for(let i=1;i<a.length;i++){
    const x=a[i-1],y=a[i];
    if(x>0&&y>0&&x<1000&&y<1000) changes.push(Math.abs(Math.log(x/y)));
  }
  return {burst:quant(sorted(bursts),.5),pause:(paused/1000).toFixed(2)+" s",
    shift:changes.length?Math.exp(quant(sorted(changes),.5)).toFixed(2)+"×":"—"};
}
function compare(){
  const a=gaps(events.map(e=>e.down_us/1000)),b=gaps(trialTimes),box=$("comparison");
  if(!a.length||!b.length){box.textContent="Use a longer passage to compare intervals.";return}
  const x=sorted(a),y=sorted(b),ms=n=>n.toFixed(1)+" ms";
  const ra=rhythm(a),rb=rhythm(b);
  const table=document.createElement("table");
  for(const row of [["Edit intervals","Model","You"],["Count",a.length,b.length],
     ["Median",ms(quant(x,.5)),ms(quant(y,.5))],["90th percentile",ms(quant(x,.9)),ms(quant(y,.9))],
     ["Gaps ≥ 1s",x.filter(t=>t>=1000).length,y.filter(t=>t>=1000).length],
     ["Time in gaps ≥ 1s",ra.pause,rb.pause],
     ["Median edits per burst",ra.burst,rb.burst],
     ["Typical interval change",ra.shift,rb.shift],
     ["Lag 1 of log gaps",lag(a),lag(b)]]){
    const tr=table.insertRow();
    for(const item of row){const cell=document.createElement(table.rows.length===1?"th":"td");cell.textContent=item;tr.append(cell)}
  }
  const note=document.createElement("p");
  note.textContent="Distribution distance (Wasserstein-1) = "+ms(distance(x,y))+
    ". This is the average gap difference after matching percentiles. It ignores order. Both columns exclude the first wait and last release. "+
    (Math.min(a.length,b.length)<30?"Short sample. Try a longer passage.":"A single trial cannot validate the model.");
  const guide=document.createElement("p");
  guide.textContent="A burst ends at a one-second gap. Typical change compares adjacent gaps inside bursts. A value of 1.5× means the longer interval was typically 50% longer.";
  box.append(table,guide,note);
  box.scrollIntoView({block:"start"});
}
</script></body></html>"""


def run_page(text: str, duration: str, seed: str, open_browser: bool = True) -> None:
    """Ephemeral loopback server. No filesystem URL routes or remote assets."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    import webbrowser

    token = secrets.token_urlsafe(24)
    initial = json.dumps(dict(text=text, duration=duration, seed=seed, sample=SAMPLE,
                              token=token, base=BASE, windows=sys.platform == "win32"), ensure_ascii=True).replace("<", "\\u003c")
    page = PAGE.replace("__INITIAL__", initial).encode("utf-8")
    prefix = "/" + token + "/"
    done = False
    desktop = DesktopRun()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def log_message(self, *args):
            pass

        def reply(self, code, data, kind="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
                             "form-action 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") == host and self.path == prefix:
                self.reply(200, page, "text/html")
            else:
                self.reply(404, {"error": "Unknown path"})

        def do_POST(self):
            nonlocal done
            if (self.headers.get("Host") != host or self.headers.get("Origin") != origin
                    or self.headers.get("X-Lab-Key") != token
                    or self.headers.get_content_type() != "application/json"):
                self.reply(403, {"error": "Local page required."})
                return
            if self.path == prefix + "stop":
                done = True
                self.reply(200, {})
                return
            if self.path in (prefix + "status", prefix + "cancel"):
                if self.path == prefix + "cancel":
                    desktop.cancel.set()
                self.reply(200, desktop.status())
                return
            if self.path not in (prefix + "plan", prefix + "windows"):
                self.reply(404, {"error": "Unknown path"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= LIMIT * 12 + 4096:
                    raise ValueError(f"Enter at most {LIMIT:,} code points.")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Invalid simulation request.")
                if self.path == prefix + "windows":
                    desktop.start(payload)
                    self.reply(200, desktop.status())
                    return
                start = time.perf_counter()
                trace = simulate(payload.get("text"), payload.get("duration"), payload.get("seed"))
                trace["build_ms"] = 1000 * (time.perf_counter() - start)
            except (ValueError, RecursionError) as err:
                self.reply(400, {"error": str(err)})
                return
            except RuntimeError as err:
                self.reply(500, {"error": str(err)})
                return
            self.reply(200, trace)

    # One simulation at a time keeps memory bounded. A browser may preconnect
    # extra sockets, so a small timeout keeps unused sockets from stalling it.
    class LabServer(HTTPServer):
        def handle_error(self, request, client_address):
            if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, TimeoutError)):
                super().handle_error(request, client_address)

    with LabServer(("127.0.0.1", 0), Handler) as server:
        host = f"127.0.0.1:{server.server_port}"
        origin = "http://" + host
        url = origin + prefix
        print(f"Open {url}\nUse Shut down in the page or press Ctrl+C here.", flush=True)
        if open_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        server.timeout = .5
        try:
            while not done:
                server.handle_request()
        finally:
            desktop.close()


def run_checks() -> None:
    """Portable deterministic regression tests. No keyboard or server access."""
    def check(ok: bool, name: str) -> None:
        if not ok:
            raise RuntimeError("Self-test failed: " + name)

    # No OS interaction. Force a late wake between ordinary typing and an erase.
    from unittest.mock import Mock, patch
    device = Mock()
    device.down.return_value = False
    device.triggered.return_value = True
    device.target.return_value = (1, 2)
    fake_clock = [0.]
    def advance(dt):
        fake_clock[0] += dt
        if .15 <= fake_clock[0] < .17:
            fake_clock[0] += .21
    scripted = dict(duration_us=500000, events=[
        dict(text=c, down_us=i*100000) for i,c in enumerate(("a","","z"), 1)])
    with patch.object(time, "perf_counter", lambda: fake_clock[0]), patch.object(time, "sleep", advance):
        try:
            play_windows(scripted, report=lambda msg: None, device=device)
        except RuntimeError as exc:
            check("overdue" in str(exc), "stall reason")
        else:
            raise RuntimeError("Backlog was not stopped.")
    device.emit.assert_called_once_with("a")
    check(duration_us("1.25m") == duration_us(75) == 75_000_000, "units")
    check(windows_text("a\r\n\nb\tc") == "a b    c", "single line desktop")
    check(windows_text("a\r\nb", True) == "a\nb", "multiline desktop")
    check(duration_us(".25s") == 250_000, "fraction")
    for bad in ("", "NaN", "-1", "0m", "1hr", "1e100", "9999999m"):
        try:
            duration_us(bad)
        except ValueError:
            continue
        raise RuntimeError("Invalid duration accepted.")
    for text, t in (("", 20), ("a\0b", 3), ("  \n", 30), ("x", .01), (SAMPLE, 1)):
        try:
            simulate(text, t, 4)
        except ValueError:
            continue
        raise RuntimeError("Invalid input accepted.")
    check(len(units("e\u0301🇮🇳👩🏽‍💻")) == 3, "unicode grouping")
    check(simulate(SAMPLE, 30, 42) == simulate(SAMPLE, "0.5m", "42"), "reproducibility")
    check(simulate(SAMPLE, 30, 41) != simulate(SAMPLE, 30, 42), "seed")
    found = set()
    for j in range(28):
        s = simulate(SAMPLE*3, seed=j)
        found.update(s["stats"]["errors"])
        check(s["duration_us"] == s["unpaced_us"], "unpaced")
        check(0 < s["stats"]["rollover"] < 1, "overlap")
        signature = [(e["text"], e["action"]) for e in s["events"]]
        for duration in (50, 103.15739, 300):
            plan = simulate(SAMPLE*3, duration, j)
            check(signature == [(e["text"], e["action"]) for e in plan["events"]], "stable edits")
            check(plan["duration_us"] == duration_us(duration), "requested time")
            check(sum(plan["stats"]["budget_us"].values()) == plan["duration_us"], "budget sum")
            if duration == 300:
                check(plan["stats"]["budget_us"]["idle"] > 0, "extended time")
    check(found == {"omit", "duplicate", "transpose", "substitute"}, "error types")
    for text in ("x", "नमस्ते दुनिया\tCafe\u0301\n", "👩🏽‍💻🦊 🇺🇸", "abcd"*270, "\r\nX  \r"):
        p = simulate(text, "auto", 8)
        check(replay(p["events"], p["duration_us"]) == prepare(text), "contents")
    experiment = study(SAMPLE, 20, 0)["metrics"]
    check(experiment["model_log_lag1"]["mean"] > experiment["shuffled_log_lag1"]["mean"], "ordering")
    check(experiment["model_word_start_delta_ms"]["n"] == 20, "word contrasts")
    print("Self-test passed. Timing, replay, corrections, duration, Unicode and seeds checked.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--file", help="UTF-8 input file, or - to read stdin")
    group.add_argument("--text", help="Pass the passage as one argument")
    group.add_argument("--sample", action="store_true", help="Use the built-in passage")
    parser.add_argument("--duration", default=DURATION, help="e.g. 45s, 2m, or auto")
    parser.add_argument("--seed", help="1 to 19 decimal digits to repeat a run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--study", type=int, metavar="N", help="Compare N unpaced sessions to shuffled timings")
    mode.add_argument("--analyze", action="store_true", help="Print statistics without real-time playback")
    mode.add_argument("--editor", action="store_true", help="Windows only. Press F8 in a destination field to type")
    mode.add_argument("--self-test", action="store_true", help="Check the simulator and exit")
    parser.add_argument("--multiline", action="store_true", help="With --editor, send Enter for line breaks")
    parser.add_argument("--trace", type=Path, help="Create a new JSON event file in headless mode")
    parser.add_argument("--no-browser", action="store_true", help="Print the local URL without opening it")
    a = parser.parse_args()
    if a.self_test:
        run_checks()
        return
    if a.multiline and not a.editor:
        parser.error("--multiline requires --editor")
    if a.editor and sys.platform != "win32":
        raise ValueError("--editor needs Windows. Run without it for local playback.")
    if a.study is not None and (duration_us(a.duration) is not None or a.trace):
        raise ValueError("Run --study with --duration auto and without --trace.")
    headless = a.analyze or a.editor or a.trace is not None or a.study is not None
    if a.seed is not None:
        choose_seed(a.seed)
    text = TEXT_STREAM
    if a.file:
        if a.file == "-":
            text = sys.stdin.read(LIMIT + 1)
        else:
            with open(a.file, encoding="utf-8-sig") as f:
                text = f.read(LIMIT + 1)
    elif a.text is not None:
        text = a.text
    elif a.sample:
        text = SAMPLE
    elif headless and not text:
        if sys.stdin.isatty():
            print("Paste text, then on a new line press Ctrl+Z and Enter (Windows) or Ctrl+D (Unix).",
                  file=sys.stderr)
        text = sys.stdin.read(LIMIT+1)
    if not headless:
        duration_us(a.duration)
        if text:
            text = prepare(text)
        run_page(text, "auto" if a.duration is None else str(a.duration), a.seed or "", not a.no_browser)
        return
    if a.study is not None:
        print(json.dumps(study(text, a.study, a.seed), indent=2, allow_nan=False))
        return
    start = time.perf_counter()
    if a.editor:
        text = windows_text(text, a.multiline)
    trace = simulate(text, a.duration, a.seed)
    elapsed = time.perf_counter()-start
    if a.trace is not None:
        # Exclusive create protects existing source files and earlier runs.
        with a.trace.open("x", encoding="utf-8") as f:
            json.dump(trace, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            f.write("\n")
    report = {k: v for k, v in trace.items() if k != "events"}
    report.update(build_ms=1000*elapsed, presses_per_second_built=len(trace["events"])/max(1e-9, elapsed))
    print(json.dumps(report, indent=2))
    if a.editor:
        play_windows(trace)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"Typing Lab: {exc}")
