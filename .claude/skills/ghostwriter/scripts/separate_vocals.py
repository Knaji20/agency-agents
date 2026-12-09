#!/usr/bin/env python3
"""Rough vocal estimate without Demucs (no model download needed).

Treats whatever repeats in the music (the loop/sample) as background and keeps what doesn't
(mostly the voice), limited to 150 Hz-5 kHz. Works best on loop-based beats; non-repeating
instruments and sample vocals leak through. Use Demucs when available; use this when it isn't.

Usage: python separate_vocals.py song.mp3 vocals_est.wav
"""
import sys, numpy as np, librosa, soundfile as sf
y, sr = librosa.load(sys.argv[1], sr=22050, mono=True)
S_full, phase = librosa.magphase(librosa.stft(y))
S_filter = librosa.decompose.nn_filter(S_full, aggregate=np.median, metric='cosine',
                                       width=int(librosa.time_to_frames(2, sr=sr)))
S_filter = np.minimum(S_full, S_filter)
mask_v = librosa.util.softmask(S_full - S_filter, 10 * S_filter, power=2)
# keep the vocal band roughly 150 Hz - 5 kHz
freqs = librosa.fft_frequencies(sr=sr)
band = ((freqs > 150) & (freqs < 5000)).astype(float)[:, None]
v = librosa.istft(mask_v * band * S_full * phase, length=len(y))
sf.write(sys.argv[2], v / (np.abs(v).max() + 1e-9), sr)
