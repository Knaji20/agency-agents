#!/usr/bin/env python3
"""Analyze a track (and optionally an isolated vocal/acapella stem) for ghostwriting.

What it measures
  - Tempo (BPM) and the beat grid of the beat/instrumental (or full mix).
  - Vocal onsets (roughly: syllable attacks) placed on a 16-step-per-bar grid,
    so a verse can be read as a rhythm pattern like  x.x.xx.x x...x.x.
  - Per bar: syllable density, how far ahead/behind the beat the voice sits,
    whether the rhythm fits a triplet grid better than a straight 16th grid,
    and the longest rest (where the breaths and pauses are).

Limits (say these to the user when they matter)
  - Onsets are attacks, not words. Fast flows with soft consonants are undercounted;
    ad-libs and doubles inflate counts. Treat numbers as a sketch, then check by ear/lyrics.
  - On a full mix the drums produce onsets too. Pass --vocals with an acapella or a
    separated stem (e.g. made with Demucs) for real flow analysis.
  - Bar 1 is assumed to start on the first detected beat. If the grid is off,
    shift it with --beat-offset N.

Usage
  python analyze_audio.py SONG.mp3 [--vocals VOCALS.wav] [--start 30 --end 75]
                          [--beat-offset 0] [--bpm-hint 140] [--json out.json]
"""
import argparse
import json
import sys

try:
    import numpy as np
    import librosa
except ImportError:
    sys.exit("Needs numpy + librosa:  pip install librosa soundfile")

STEPS = 16  # 16th notes per 4/4 bar
HOP = 256   # ~12 ms resolution at 22.05 kHz
DELTA = 0.07  # onset sensitivity; lower = more onsets (set with --sensitivity)


def load(path, start, end):
    dur = None if end is None else max(0.0, end - (start or 0.0))
    y, sr = librosa.load(path, sr=22050, mono=True, offset=start or 0.0, duration=dur)
    if y.size == 0:
        sys.exit(f"No audio read from {path} (check --start/--end).")
    return y, sr


def beat_grid(y, sr, bpm_hint):
    """Track beats on the percussive part, then fold into a 60-160 BPM range
    (hip-hop at 140-180 is usually felt in half time; pass --bpm-hint to override)."""
    _, perc = librosa.effects.hpss(y)
    env = librosa.onset.onset_strength(y=perc, sr=sr, hop_length=HOP)
    kw = {"start_bpm": bpm_hint} if bpm_hint else {}
    tempo, frames = librosa.beat.beat_track(onset_envelope=env, sr=sr, hop_length=HOP, **kw)
    tempo = float(np.atleast_1d(tempo)[0])
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=HOP)
    if not bpm_hint:
        while tempo > 160 and len(beats) >= 16:
            # keep whichever alternate-beat phase lands on stronger hits
            strength = [env[frames[ph::2]].sum() for ph in (0, 1)]
            ph = int(np.argmax(strength))
            beats, frames, tempo = beats[ph::2], frames[ph::2], tempo / 2
    if len(beats) < 8:
        sys.exit("Too few beats detected; try a longer section or --bpm-hint.")
    S = np.abs(librosa.stft(perc, hop_length=HOP))
    low = S[: max(1, int(150 / (sr / 2) * S.shape[0]))].sum(axis=0)
    f = np.clip(frames, 0, len(low) - 1)
    phase = int(np.argmax([low[f[ph::4]].mean() for ph in range(4)]))
    return tempo, np.asarray(beats[phase:])


def vocal_onsets(y, sr, separate):
    if separate:  # no stem given: lean on the harmonic part to damp the drums
        y, _ = librosa.effects.hpss(y)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    w = max(1, int(0.05 * sr / HOP))  # ignore re-triggers within ~50 ms (one syllable)
    return librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=HOP, units="time",
                                      backtrack=False, wait=w, pre_max=w, post_max=w, delta=DELTA)


def place(onsets, beats, beat_offset):
    beats = beats[beat_offset:]
    bars = []
    nbars = (len(beats) - 1) // 4
    for b in range(nbars):
        t0, t4 = beats[b * 4], beats[min(b * 4 + 4, len(beats) - 1)]
        beat_len = (t4 - t0) / 4
        pts = onsets[(onsets >= t0 - beat_len / 8) & (onsets < t4 - beat_len / 8)]
        pos = (pts - t0) / (t4 - t0)  # 0..1 through the bar
        grid = ["."] * STEPS
        offs, err16, err24 = [], [], []
        for p in pos:
            s16 = p * STEPS
            i = int(round(s16)) % STEPS
            grid[i] = "x"
            offs.append((s16 - round(s16)) * (beat_len / 4) * 1000)  # ms vs nearest 16th
            err16.append(abs(s16 - round(s16)) / STEPS)
            s24 = p * 24  # 16th-note triplets
            err24.append(abs(s24 - round(s24)) / 24)
        pattern = "".join(grid)
        gaps = [len(g) for g in pattern.split("x")] if "x" in pattern else [STEPS]
        bars.append({
            "bar": b + 1,
            "start_s": round(float(t0), 3),
            "pattern": " ".join(pattern[i:i + 4] for i in range(0, STEPS, 4)),
            "syllables": int(len(pts)),
            "pocket_ms": round(float(np.median(offs)), 1) if offs else None,
            "triplet_feel": bool(err24 and np.mean(err24) < 0.7 * np.mean(err16)),
            "longest_rest_16ths": int(max(gaps)),
        })
    return bars


def summarize(tempo, bars):
    active = [b for b in bars if b["syllables"] > 0]
    dens = [b["syllables"] for b in active]
    pockets = [b["pocket_ms"] for b in active if b["pocket_ms"] is not None and not b["triplet_feel"]]  # pocket vs a straight grid means nothing in triplet bars
    trip = sum(b["triplet_feel"] for b in active)
    med = float(np.median(pockets)) if pockets else 0.0
    feel = "on the grid" if abs(med) < 8 else ("laid back / behind the beat" if med > 0 else "pushing / ahead of the beat")
    return {
        "bpm": round(tempo, 1),
        "half_or_double_time_check": [round(tempo / 2, 1), round(tempo * 2, 1)],
        "bars_analyzed": len(bars),
        "bars_with_vocals": len(active),
        "syllables_per_bar": {
            "median": float(np.median(dens)) if dens else 0,
            "min": min(dens) if dens else 0,
            "max": max(dens) if dens else 0,
        },
        "pocket_median_ms": round(med, 1),
        "pocket_feel": feel,
        "triplet_bars": f"{trip}/{len(active)}",
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("track", help="full song or instrumental (used for the beat grid)")
    ap.add_argument("--vocals", help="acapella / separated vocal stem (much better flow data)")
    ap.add_argument("--start", type=float, default=None, help="seconds")
    ap.add_argument("--end", type=float, default=None, help="seconds")
    ap.add_argument("--beat-offset", type=int, default=0, help="shift bar 1 by N beats")
    ap.add_argument("--bpm-hint", type=float, default=None)
    ap.add_argument("--sensitivity", type=float, default=DELTA,
                    help="onset threshold (default 0.07). Raise it if counts look too high, lower it if syllables are missed")
    ap.add_argument("--json", help="also write full results here")
    a = ap.parse_args()
    globals()["DELTA"] = a.sensitivity

    y, sr = load(a.track, a.start, a.end)
    tempo, beats = beat_grid(y, sr, a.bpm_hint)
    if a.vocals:
        yv, srv = load(a.vocals, a.start, a.end)
        onsets = vocal_onsets(yv, srv, separate=False)
    else:
        onsets = vocal_onsets(y, sr, separate=True)
    bars = place(onsets, beats, a.beat_offset)
    summary = summarize(tempo, bars)
    summary["source"] = "vocal stem" if a.vocals else "full mix (drums leak into counts)"

    print("## Summary")
    for k, v in summary.items():
        print(f"- {k}: {v}")
    print("\n## Bars  (16 steps: 1 e & a  2 e & a  3 e & a  4 e & a)")
    print("bar  start   pattern               syl  pocket_ms  triplet  rest")
    for b in bars:
        print(f"{b['bar']:>3}  {b['start_s']:>6}  {b['pattern']}  {b['syllables']:>3}  "
              f"{str(b['pocket_ms']):>9}  {'yes' if b['triplet_feel'] else '-':>7}  {b['longest_rest_16ths']:>4}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"summary": summary, "bars": bars}, f, indent=2)


if __name__ == "__main__":
    main()
