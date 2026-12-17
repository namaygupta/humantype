# Replicate Human Typing

I vibe coded this with codex. The goal is to replicate human typing as closely as possible. A Python experiment that models human copy typing, including changes in speed, pauses, mistakes, corrections and overlapping key presses. It runs locally and includes a browser preview, a typing comparison tool and Windows desktop input.

## Setup

Requires Python 3.10 or newer. No dependencies, API keys or internet connection required.

```powershell
py humantype.py
```

On macOS or Linux, use `python3 humantype.py` instead.

The browser interface should open automatically. If it doesn't, open the URL printed in the terminal. Keep the terminal running. Press Ctrl+C or click **Shut down** to exit.

## Usage

1. Paste your text or click **Use sample**.
2. Set a duration (`auto`, `45`, `90s`, `2.5m`, etc.).
3. Optionally enter a seed to reproduce a previous run.
4. Click **Preview** or **Run simulation** to view the result.

On Windows, select **Type into Windows**, wait for **Ready**, focus the destination field and press F8 within 60 seconds. Some keyboards require Fn+F8. Hold Esc to stop.

You can also change the defaults near the top of `humantype.py`:

```python
DURATION = "15s"
TEXT_STREAM = r"""Your text goes here.
Multiple lines are supported."""
```

Short deadlines may be rejected. The program reports the minimum duration for the selected seed.

## Preview

The preview shows the generated text, keyboard activity and timing of each edit.

- Blue: normal typing.
- Amber: mistakes and corrections.
- Purple: preparation time.
- Gray: inactivity.
- Taller lines: longer intervals between presses.

Drag the timeline to inspect a particular point. **Replay** uses the existing schedule. **Edit passage** starts a new run.

Statistics cover the entire schedule, not just the portion played. WPM is calculated using five final text units per word. Gap statistics include corrections but exclude the initial wait and final key hold. Overlap measures how often a key is pressed before the preceding key is released.

The preview pauses when the tab is hidden or rendering falls behind enough to combine edits. Resume continues from the last rendered position. Playback uses elapsed time to avoid accumulating frame delays.

## Windows desktop input

The Windows adapter uses `SendInput` to send Unicode text to the focused field. The browser can remain in the background, but must stay open until the run finishes.

- Tabs become four spaces. Consecutive line breaks become one space by default.
- Enable **Keep line breaks using Enter** only in multiline editors. Enter may submit forms or send messages.
- Keep the cursor in place. Esc, clicks, Tab, held modifiers, detected focus changes, rejected input and scheduling delays can stop a run.
- Restarting begins from the start of the passage. Previously entered text is not removed automatically.
- Avoid terminals, password fields and applications where unintended input could have consequences.

The adapter cannot verify the destination text or reliably detect every field change. Autocorrect, formatting and application restrictions may affect the result.

### Command-line input

```powershell
py humantype.py --file passage.txt --duration 2m --editor
```

Wait for **Ready**, focus the field and press F8. Add `--multiline` to preserve line breaks using Enter. To use the defaults in the script, run `py humantype.py --editor`.

The Windows adapter sends native Unicode packets with immediate release. Modeled key holds and overlaps are preserved in the preview and JSON trace, not in native input.

## Compare your typing

Select **Compare my typing** and manually copy the passage into the provided field. Use Backspace to correct mistakes. Results appear once the text matches.

Use a plain English passage of 100–300 characters. Paste, selection replacement and most composition-based input are unsupported.

The comparison includes:

- Median and upper-percentile intervals between edits.
- Corrections and typing speed.
- Wasserstein-1 distance: difference between the two interval distributions, measured in milliseconds.
- Lag-one correlation of log gaps: whether consecutive intervals tend to be long or short together. For a shuffled nonconstant series of `n` gaps, the expected value is `-1/n`.
- Burst length, time spent in gaps of at least one second and typical changes between consecutive intervals within bursts.

The rhythm plots use a logarithmic scale capped at three seconds. Runs with more than 500 gaps display the maximum per bin; numerical statistics still use every interval. Typical interval change is the exponential of the median absolute difference between adjacent log intervals, excluding zero-duration intervals.

For comparison, run several unfamiliar passages in `auto` mode, then repeat with the duration of your manual trial. The first test compares predicted speed; the second compares timing at a fixed speed.

The browser records edit events rather than physical key presses. It does not monitor global keyboard activity. Trial data stays in the tab and is cleared when the trial closes. Exported JSON contains the simulated passage and mistakes.

## CLI and Python API

```powershell
py humantype.py --self-test
py humantype.py --sample --duration 30s --seed 42 --analyze
py humantype.py --file passage.txt --duration 2m --seed 42 --trace run.json
py humantype.py --sample --study 250 --seed 0
```

Input can come from a UTF-8 file, `--text "your text"` or standard input (`--file -`). Headless commands return after generating the schedule. Existing trace files are not overwritten.

```python
from humantype import simulate, replay

run = simulate("Look twice. Then type.", duration="8s", seed=24)
assert replay(run["events"], run["duration_us"]) == "Look twice. Then type."
print(run["stats"])
```

## Model

The simulator generates the full sequence before playback. It models word preparation, keyboard movement, attention, breaks and error correction. Preparation can overlap with typing. Timing varies at both word and key-press boundaries, using correlated random processes rather than independent delays.

Movement intervals use a shifted log-logistic distribution. Key holds are sampled separately. The model accounts for keyboard geometry, finger reuse, alternating hands and shifted characters. Mistakes include substitutions, duplicated letters, transpositions and omissions. Corrections remove the affected text and retype it.

### Timing equations

The log time scale follows a mean-reverting process:

```text
z_next = rho * z + sigma * sqrt(1 - rho^2) * normal(0, 1)
```

Movement durations follow:

```text
floor + scale * (u / (1 - u))^(1 / shape)
```

Here `u` is a bounded uniform draw. Separate processes control slower changes in tempo and shorter changes between presses.

### Fixed durations

The engine first builds an unpaced schedule, then adjusts its delay components to meet the requested duration. Optional breaks can be removed. The adjustment minimizes:

```text
sum((x * log(x / r) - x + r) / elasticity)
```

Subject to the time budget and component limits, the solution is:

```text
x = r * min(cap, exp(lambda * elasticity))
```

The multiplier is found by bisection. Remaining time beyond the component limits becomes additional inactivity or preparation time. Changing the duration does not change the generated edit sequence.

The final schedule is checked for valid holds, finger conflicts, correct text, consistent timing totals and the requested final release. Timestamps are stored in microseconds; actual playback precision depends on the browser and operating system.

## Experimental results

The built-in sample at 30 seconds with seed 42 produced 155 presses, four corrected mistakes and seven backspaces. The final release was scheduled at 30,000,000 microseconds.

The study command generates unpaced runs using consecutive seeds and compares their intervals with shuffled versions of the same intervals. Shuffling preserves the distribution but removes the original order. Shuffled intervals are for statistical analysis, not playback.

Results from 250 runs using seeds 0–249:

| Measure | Model | Shuffled |
|---|---:|---:|
| Word-start difference | 53.39 ms | 1.57 ms |
| Lag-one correlation of log gaps | 0.100 | -0.012 |
| Mean interval | 209.93 ms | 209.93 ms |

Word-start difference compares the median interval entering a word after whitespace with the median interval inside a word, using normal typing actions ending in an ASCII letter.

Comparison with published results from Dhakal et al. (2018):

| Measure | Simulator | Published cohort |
|---|---:|---:|
| WPM (mean ± SD) | 54.43 ± 15.68 | 51.56 ± 20.20 |
| Mean key hold | 116.75 ms | 116.25 ms |
| Mean press-to-press interval | 209.93 ms | 238.66 ms |
| Overlapping presses | 23.57% | ~25% |
| Presses per final text unit | 1.12 | 1.17 |

The model produces shorter intervals, fewer extra presses and less variation in speed than the published cohort. All simulated mistakes are eventually corrected, unlike some human trials.

These results are not independent validation. Some parameters were based on the published research, and the passages and measurement methods differ.

## Trace format

Each event contains:

| Field | Description |
|---|---|
| `text` | Text unit affected by the event |
| `action` | Append or erase operation |
| `error` | Error label, recorded on the first event of a mistake |
| `mode` | Model state |
| `boundary` | Position in the passage |
| `finger` | Modeled finger |
| `down_us`, `up_us` | Press and release timestamps |
| `idle_us`, `plan_us` | Inactivity and preparation before the press |
| `monitor_us`, `motor_us` | Error monitoring, recovery and movement time |

Erase removes one text unit; other actions append text. Boundary values -1 through 4 represent chunk interior, ordinary start, clause, sentence, new line and session start. Fingers 0–3 represent the left hand, 4–7 the right hand, 8 the space thumb and -1 an abstract input unit.

Overlapping holds are not counted twice in the timing totals.

## Limitations

- Designed for copy typing, not spontaneous writing or predicting an individual's behavior.
- English QWERTY timing and ASCII letter errors are the main scope.
- Supports up to 200,000 Unicode code points. Unicode grapheme handling is incomplete. Newlines normalize to LF.
- Memory usage grows with the number of presses. Large JSON traces can take up substantial space. Exact percentile calculations require sorting.
- Reproducible traces require the same script, input, seed, duration and Python version.
- Browser testing was performed in Chromium. Windows API tests used mocks on Linux; live Windows behavior has not been verified.

## References

- [Dhakal et al. (2018)](https://doi.org/10.1145/3173574.3174220) — Desktop typing behavior.
- [Yamaguchi, Crump and Logan (2013)](https://doi.org/10.1037/a0030512) — Typing control and speed–accuracy trade-offs.
- [González et al. (2021)](https://doi.org/10.1016/j.heliyon.2021.e08413) — Timing distributions in free-text typing.
- [Inhoff (1991)](https://pubmed.ncbi.nlm.nih.gov/1830088/) — Word frequency and copy typing.
- [Kalfaoğlu and Stafford (2014)](https://pubmed.ncbi.nlm.nih.gov/23931599/) — Timing around typing errors.
- [Microsoft SendInput documentation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput).
