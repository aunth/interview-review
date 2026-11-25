"""Local transcription of an interview recording (uk/en mixed). Nothing leaves the machine.

Usage: transcribe.py <recording> <out_transcript.md> [--model medium]
Pipeline:
1. Validate input & create output parent directory upfront (never fail after inference).
2. Convert audio via `ffmpeg` (or macOS `afconvert` fallback) into a 16 kHz mono PCM buffer
   inside a context-managed TemporaryDirectory (zero leaked temp `.wav` files on disk).
3. Snap ~30 s chunk boundaries to the lowest-energy pause in [25s..30s] so words are not
   sliced mid-syllable.
4. Per-chunk language classification (`uk` vs `en`) with dual-decode fallback on ambiguous
   accented segments and Whisper hallucination filtering.
5. Output timestamped markdown transcript and delivery telemetry (`WPM`, `FILLERS`,
   `LONG_GAPS>15s`, `QUIET_MINUTES`).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

TARGET_SR = 16000
MIN_CHUNK_S = 24.0
MAX_CHUNK_S = 30.0
LANGS = ("uk", "en")

FILLER_PATTERNS = (
    "like",
    "you know",
    "basically",
    "actually",
    "kind of",
    "sort of",
    "i would say",
    "i mean",
    "um",
    "uh",
    "ну",
    "типу",
    "короче",
    "значить",
    "якби",
    "в принципі",
    "скажімо так",
)

# Common Whisper subtitle hallucinations on silence / background noise
HALLUCINATION_SUBSTRINGS = (
    "дякую за перегляд",
    "дякуємо за перегляд",
    "дякуємо за підтримку",
    "дякую за підтримку",
    "дякую за увагу",
    "субтитри зробив",
    "субтитри підготував",
    "підписуйтесь на канал",
    "продовження слід",
    "thank you for watching",
    "thanks for watching",
    "subtitles by",
    "amara.org",
)


def load_audio(path: str) -> tuple[np.ndarray, int]:
    """Decode audio track into a normalized float32 mono 16kHz numpy array and clean up temp WAV immediately."""
    src_path = Path(path).expanduser().resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Recording file not found: {src_path}")

    with tempfile.TemporaryDirectory(prefix="irev_") as tmp:
        wav_path = os.path.join(tmp, "audio_16k.wav")
        commands: list[list[str]] = []
        if shutil.which("ffmpeg"):
            commands.append([
                "ffmpeg", "-nostdin", "-threads", "0", "-i", str(src_path),
                "-vn", "-ac", "1", "-ar", str(TARGET_SR), "-f", "wav", wav_path,
                "-y", "-loglevel", "error",
            ])
        if shutil.which("afconvert"):
            commands.append([
                "afconvert", "-f", "WAVE", "-d", f"LEI16@{TARGET_SR}",
                "-c", "1", str(src_path), wav_path,
            ])
        if not commands:
            raise RuntimeError("Neither 'ffmpeg' nor 'afconvert' is available to decode audio.")

        last_err: Exception | None = None
        for cmd in commands:
            try:
                subprocess.run(cmd, check=True, capture_output=True, text=True)
                last_err = None
                break
            except subprocess.CalledProcessError as exc:
                last_err = exc

        if last_err is not None:
            stderr_msg = getattr(last_err, "stderr", "") or str(last_err)
            raise RuntimeError(
                f"Failed to decode audio track from '{src_path.name}'. "
                f"Verify the recording contains an audio stream. Decoder error: {stderr_msg.strip()}"
            ) from last_err

        with wave.open(wav_path, "rb") as w:
            sr = w.getframerate()
            pcm = w.readframes(w.getnframes())
            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, sr


def find_pause_boundary(audio: np.ndarray, sr: int, start_s: float, dur_s: float) -> float:
    """Find the lowest-RMS 100ms pause between [start_s + 24s, start_s + 30s] to avoid cutting words in half."""
    if start_s + MAX_CHUNK_S >= dur_s:
        return dur_s
    lo_idx = int((start_s + MIN_CHUNK_S) * sr)
    hi_idx = int(min(dur_s, start_s + MAX_CHUNK_S) * sr)
    if hi_idx - lo_idx < sr:
        return min(dur_s, start_s + MAX_CHUNK_S)

    win = max(1, int(0.10 * sr))  # 100ms window
    tail = audio[lo_idx:hi_idx]
    n_wins = len(tail) // win
    if n_wins <= 1:
        return min(dur_s, start_s + MAX_CHUNK_S)
    trimmed = tail[: n_wins * win].reshape(n_wins, win)
    energies = np.mean(trimmed * trimmed, axis=1)
    best_win = int(np.argmin(energies))
    return (lo_idx + best_win * win + win // 2) / sr


def is_hallucination(text: str) -> bool:
    low = text.strip().lower()
    if not low:
        return True
    return any(h in low for h in HALLUCINATION_SUBSTRINGS)


def main() -> int:
    parser = argparse.ArgumentParser(description="Local uk/en interview transcription via faster-whisper.")
    parser.add_argument("recording", help="Path to input audio/video recording (.mov, .mp4, .m4a, .wav)")
    parser.add_argument("output", help="Path to output markdown transcript (e.g. transcript.md)")
    parser.add_argument("--model", default="medium", help="Whisper model size (default: medium)")
    args = parser.parse_args()

    out_path = Path(args.output).expanduser().resolve()
    # Ensure target directory exists BEFORE running heavy Whisper inference
    out_path.parent.mkdir(parents=True, exist_ok=True)

    audio, sr = load_audio(args.recording)
    dur = len(audio) / sr
    if dur < 1.0:
        raise ValueError(f"Recording is too short ({dur:.2f}s).")

    raw_peak = float(np.percentile(np.abs(audio), 99.9)) or 1e-6
    # Screen recordings are often very quiet: normalize so Whisper VAD and silence checks work reliably.
    audio = np.clip(audio * min(0.9 / raw_peak, 300.0), -1.0, 1.0)
    rms_min = [
        float(np.sqrt(np.mean(audio[i * 60 * sr : (i + 1) * 60 * sr] ** 2)))
        for i in range(int(dur // 60) + 1)
        if len(audio[i * 60 * sr : (i + 1) * 60 * sr]) > 0
    ]

    threads = max(4, (os.cpu_count() or 4))
    m = WhisperModel(args.model, device="cpu", compute_type="int8", cpu_threads=threads)
    lines: list[tuple[float, float, str, str]] = []
    langs_used: dict[str, int] = {}

    t = 0.0
    while t < dur:
        next_t = find_pause_boundary(audio, sr, t, dur)
        seg = audio[int(t * sr) : int(next_t * sr)]
        if len(seg) < sr:  # <1s tail
            break
        if float(np.sqrt(np.mean(seg ** 2))) < 0.01:  # near silence after normalization
            t = next_t
            continue

        _, _, probs = m.detect_language(audio=seg)
        probs_dict = dict(probs)
        # Re-normalize strictly over Ukrainian/Russian/Slavic vs English so other languages don't dilute confidence
        pu = probs_dict.get("uk", 0.0) + 0.35 * probs_dict.get("ru", 0.0)
        pe = probs_dict.get("en", 0.0)
        conf = max(pu, pe) / ((pu + pe) or 1e-9)

        def decode(lang: str):
            ss, _ = m.transcribe(
                seg,
                language=lang,
                vad_filter=True,
                vad_parameters={"threshold": 0.3},
                beam_size=5,
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                compression_ratio_threshold=2.4,
            )
            valid = [x for x in ss if not is_hallucination(x.text)]
            tot = sum(x.end - x.start for x in valid) or 1e-9
            score = sum(x.avg_logprob * (x.end - x.start) for x in valid) / tot if valid else -9.0
            return valid, score

        if conf >= 0.82:
            lang = "uk" if pu >= pe else "en"
            segs, _ = decode(lang)
        else:
            (su, scu), (se, sce) = decode("uk"), decode("en")
            lang, segs = ("uk", su) if scu > sce else ("en", se)

        langs_used[lang] = langs_used.get(lang, 0) + 1
        for s_ in segs:
            txt = s_.text.strip()
            if txt:
                lines.append((s_.start + t, s_.end + t, lang, txt))
        print(f"{int(t // 60):02d}:{int(t % 60):02d} {lang}", file=sys.stderr, flush=True)
        t = next_t

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(f"# Transcript ({os.path.basename(args.recording)})\n\n")
        f.write(
            f"Local Whisper `{args.model}`, language picked per ~30s pause-aligned chunk. "
            f"Auto transcription: names, numbers and technical terms may be wrong.\n\n"
        )
        for ts, _, lang, txt in lines:
            f.write(f"[{int(ts // 60):02d}:{int(ts % 60):02d}] ({lang}) {txt}\n")

    full_text = " ".join(x[3] for x in lines).lower()
    word_count = len(re.findall(r"\w+(?:['’ʼ-]\w+)*", full_text))
    speaking_dur_min = max(0.1, sum(max(0.0, x[1] - x[0]) for x in lines) / 60.0)
    wpm = round(word_count / speaking_dur_min)

    fillers = {
        k: len(re.findall(rf"(?<![\w'’ʼ]){re.escape(k)}(?![\w'’ʼ])", full_text))
        for k in FILLER_PATTERNS
    }
    gaps = [
        (lines[i][0], lines[i + 1][0] - lines[i][1])
        for i in range(len(lines) - 1)
        if lines[i + 1][0] - lines[i][1] > 15
    ]

    print("DURATION_MIN", round(dur / 60.0, 1))
    print("WORD_COUNT", word_count)
    print("SPEAKING_WPM", wpm)
    print("CHUNK_LANGS", langs_used)
    print("RAW_PEAK(0-1; <0.05 = very quiet mic)", round(raw_peak, 4))
    print("QUIET_MINUTES(rms<0.01 normalised)", [i for i, r in enumerate(rms_min) if r < 0.01])
    print("FILLERS", {k: v for k, v in fillers.items() if v})
    print("LONG_GAPS>15s", [f"{int(s // 60):02d}:{int(s % 60):02d} ({g:.0f}s)" for s, g in gaps])
    print("TRANSCRIPT", str(out_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
