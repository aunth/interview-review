"""Local transcription of an interview recording (uk/en mixed). Nothing leaves the machine.

Usage: transcribe.py <recording> <out_transcript.md> [--model medium] [--device auto|mps|cuda|cpu]
Pipeline:
1. Validate input file & output directory write permissions upfront without creating empty
   orphan folders on failure.
2. Probe audio streams via `ffprobe` (fail fast on video-only screen recordings; mix all tracks
   via `amix` on multi-stream recordings so neither speaker is dropped) and decode via `ffmpeg`
   (or macOS `afconvert` fallback) into a 16 kHz mono 16-bit PCM buffer inside a TemporaryDirectory.
3. Snap ~30 s chunk boundaries to the lowest-energy 100 ms pause in [24s..30s] so words are not
   sliced mid-syllable.
4. Pre-filter chunks with Silero VAD (skipping silent chunks in ~20 ms without polluting
   `CHUNK_LANGS`), classify language (`uk` vs `en`) on speech-only frames with dual-decode
   fallback on ambiguous segments, and filter subtitle/repetition-loop hallucinations.
5. Output timestamped markdown transcript and delivery telemetry (`SPEAKING_WPM`, `FILLERS`,
   `LONG_GAPS>15s`, `QUIET_MINUTES`, `DEVICE`).
"""
from __future__ import annotations

import argparse
from collections import Counter
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import ctranslate2
import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, get_speech_timestamps

TARGET_SR = 16000
MIN_CHUNK_S = 24.0
MAX_CHUNK_S = 30.0
MIN_SPEECH_S = 0.25
VAD_THRESHOLD = 0.3
LANGS = ("uk", "en")

WORD_RE = re.compile(r"\w+(?:['’ʼ-]\w+)*")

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

# Subtitle watermarks that never occur in real interview speech regardless of segment length.
UNCONDITIONAL_HALLUCINATION_SUBSTRINGS = (
    "субтитри зробив",
    "субтитри підготував",
    "редактор субтитрів",
    "підписуйтесь на канал",
    "підпишіться на канал",
    "ставте лайки",
    "subtitles by",
    "captions by",
    "amara.org",
)

# Outros commonly hallucinated on silence as short standalone phrases, but possible inside long real turns.
SHORT_ONLY_HALLUCINATION_SUBSTRINGS = (
    "дякую за перегляд",
    "дякуємо за перегляд",
    "дякуємо за підтримку",
    "дякую за підтримку",
    "дякую за увагу",
    "дякуємо за увагу",
    "продовження слід",
    "далі буде",
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
)
SHORT_HALLUCINATION_MAX_WORDS = 8


def format_ts(seconds: float) -> str:
    """Format seconds as MM:SS (< 60 min) or HH:MM:SS (>= 60 min)."""
    total_s = max(0, int(seconds))
    mins, secs = divmod(total_s, 60)
    if mins >= 60:
        hrs, mins = divmod(mins, 60)
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def validate_output_path(out_path: Path) -> None:
    """Fail fast if output target is invalid or unwritable without creating directories prematurely."""
    if out_path.exists() and out_path.is_dir():
        raise IsADirectoryError(f"Output path points to a directory: {out_path}")

    ancestor = out_path.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent

    if not ancestor.is_dir() or not os.access(ancestor, os.W_OK | os.X_OK):
        raise PermissionError(f"Output directory is not writable: {ancestor}")


def probe_audio_stream_count(src_path: Path) -> int | None:
    """Return number of audio streams via ffprobe, or None if ffprobe is unavailable/inconclusive."""
    if not shutil.which("ffprobe"):
        return None
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(src_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return sum(1 for line in proc.stdout.splitlines() if line.strip())


def load_audio(path: str) -> tuple[np.ndarray, int]:
    """Decode all audio tracks into a float32 mono 16kHz numpy array and clean up temp WAV immediately."""
    src_path = Path(path).expanduser().resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Recording file not found: {src_path}")

    stream_count = probe_audio_stream_count(src_path)
    if stream_count == 0:
        raise RuntimeError(
            f"No audio stream found in '{src_path.name}' (video-only recording). "
            f"On macOS Screen Recording (Cmd+Shift+5 -> Options), ensure a Microphone is selected."
        )

    with tempfile.TemporaryDirectory(prefix="irev_") as tmp:
        wav_path = os.path.join(tmp, "audio_16k.wav")
        commands: list[list[str]] = []
        if shutil.which("ffmpeg"):
            if stream_count is not None and stream_count > 1:
                inputs_tag = "".join(f"[0:a:{i}]" for i in range(stream_count))
                gain = 1.0 / stream_count
                filter_complex = (
                    f"{inputs_tag}amix=inputs={stream_count}:"
                    f"duration=longest:dropout_transition=0:normalize=0,"
                    f"volume={gain:.6f}[aout]"
                )
                commands.append([
                    "ffmpeg", "-nostdin", "-threads", "0", "-i", str(src_path),
                    "-filter_complex", filter_complex, "-map", "[aout]",
                    "-vn", "-ac", "1", "-ar", str(TARGET_SR), "-c:a", "pcm_s16le",
                    "-f", "wav", wav_path, "-y", "-loglevel", "error",
                ])
            else:
                commands.append([
                    "ffmpeg", "-nostdin", "-threads", "0", "-i", str(src_path),
                    "-vn", "-ac", "1", "-ar", str(TARGET_SR), "-c:a", "pcm_s16le",
                    "-f", "wav", wav_path, "-y", "-loglevel", "error",
                ])
        if shutil.which("afconvert") and (stream_count is None or stream_count == 1):
            commands.append([
                "afconvert", "-f", "WAVE", "-d", f"LEI16@{TARGET_SR}",
                "-c", "1", str(src_path), wav_path,
            ])
        if not commands:
            raise RuntimeError("Neither 'ffmpeg' nor 'afconvert' is available to decode audio.")

        decoder_errors: list[str] = []
        decoded = False
        for cmd in commands:
            try:
                subprocess.run(cmd, check=True, capture_output=True, text=True)
                decoded = True
                break
            except subprocess.CalledProcessError as exc:
                err_msg = (exc.stderr or exc.stdout or str(exc)).strip()
                decoder_errors.append(f"{cmd[0]}: {err_msg}")

        if not decoded:
            raise RuntimeError(
                f"Failed to decode audio track from '{src_path.name}'. "
                f"Verify the recording contains a valid audio stream. "
                f"Decoder errors: {' | '.join(decoder_errors)}"
            )

        with wave.open(wav_path, "rb") as w:
            sr = w.getframerate()
            channels = w.getnchannels()
            sampwidth = w.getsampwidth()
            nframes = w.getnframes()
            if sampwidth != 2 or channels != 1 or sr != TARGET_SR:
                raise RuntimeError(
                    f"Unexpected decoded WAV format ({sr}Hz, {channels}ch, {sampwidth * 8}-bit); "
                    f"expected {TARGET_SR}Hz, 1ch, 16-bit PCM."
                )
            pcm = w.readframes(nframes)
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


def has_repetition_loop(words: list[str]) -> bool:
    """Detect Whisper decoder repetition loops (e.g. 'угу угу угу угу угу' or repeated 2-4 word n-grams)."""
    n = len(words)
    if n < 5:
        return False

    run = 1
    for i in range(1, n):
        run = run + 1 if words[i] == words[i - 1] else 1
        if run >= 5:
            return True

    if n >= 6:
        _, top_count = Counter(words).most_common(1)[0]
        if top_count / n >= 0.75:
            return True

    for k in (2, 3, 4):
        if n < k * 4:
            continue
        for start in range(n - k * 4 + 1):
            gram = words[start : start + k]
            if all(words[start + j * k : start + (j + 1) * k] == gram for j in range(1, 4)):
                return True
    return False


def is_hallucination(text: str) -> bool:
    """Filter Whisper subtitle watermarks, short silence-outro hallucinations, and repetition loops."""
    low = text.strip().lower()
    if not low:
        return True
    words = WORD_RE.findall(low)
    if not words:
        return True
    if any(h in low for h in UNCONDITIONAL_HALLUCINATION_SUBSTRINGS):
        return True
    if len(words) <= SHORT_HALLUCINATION_MAX_WORDS and any(
        h in low for h in SHORT_ONLY_HALLUCINATION_SUBSTRINGS
    ):
        return True
    return has_repetition_loop(words)


def is_segment_hallucination(seg: Any) -> bool:
    """Combine lexical hallucination checks with Whisper acoustic confidence thresholds."""
    if getattr(seg, "no_speech_prob", 0.0) > 0.85 and getattr(seg, "avg_logprob", 0.0) < -1.0:
        return True
    return is_hallucination(getattr(seg, "text", ""))


def detect_perf_cores() -> int:
    """Return physical Performance core count on Apple Silicon to avoid E-core thread barrier stalls."""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.perflevel0.physicalcpu"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
            ).strip()
            p_cores = int(out)
            if p_cores > 0:
                return p_cores
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return max(4, os.cpu_count() or 4)


def _supported_types(device: str) -> set[str]:
    try:
        return set(ctranslate2.get_supported_compute_types(device))
    except Exception:
        return set()


def init_whisper_model(model_name: str, device_arg: str) -> tuple[WhisperModel, str, str]:
    """Initialize WhisperModel on requested or best available accelerator with safe CPU fallback."""
    p_cores = detect_perf_cores()

    if device_arg == "auto":
        candidates: list[tuple[str, str]] = []
        cuda_types = _supported_types("cuda")
        if cuda_types:
            candidates.append(("cuda", "float16" if "float16" in cuda_types else "int8"))
        if sys.platform == "darwin":
            mps_types = _supported_types("mps")
            if mps_types:
                candidates.append(("mps", "float16" if "float16" in mps_types else "int8"))
        candidates.append(("cpu", "int8"))
    elif device_arg in ("mps", "cuda"):
        types = _supported_types(device_arg)
        ctype = "float16" if "float16" in types else "int8"
        candidates = [(device_arg, ctype)]
    else:
        candidates = [("cpu", "int8")]

    last_exc: Exception | None = None
    for idx, (dev, ctype) in enumerate(candidates):
        try:
            kwargs: dict[str, Any] = {"device": dev, "compute_type": ctype}
            if dev == "cpu":
                kwargs["cpu_threads"] = p_cores
            model = WhisperModel(model_name, **kwargs)
            return model, dev, ctype
        except Exception as exc:
            last_exc = exc
            if idx + 1 < len(candidates):
                print(
                    f"Warning: {dev} ({ctype}) initialization failed ({exc}); falling back to next backend.",
                    file=sys.stderr,
                )
    assert last_exc is not None
    raise last_exc


def extract_speech_frames(seg: np.ndarray, sr: int, vad_opts: VadOptions) -> np.ndarray | None:
    """Return concatenated speech-only PCM frames if >= MIN_SPEECH_S of speech exists, else None."""
    if float(np.sqrt(np.mean(seg ** 2))) < 0.008:
        return None
    speech_ts = get_speech_timestamps(seg, vad_opts, sampling_rate=sr)
    if not speech_ts:
        return None
    speech_samples = sum(max(0, c["end"] - c["start"]) for c in speech_ts)
    if speech_samples < int(MIN_SPEECH_S * sr):
        return None
    return np.concatenate([seg[c["start"] : c["end"]] for c in speech_ts])


def compute_telemetry(
    lines: list[tuple[float, float, str, str]],
    dur_s: float,
    raw_peak: float,
    rms_min: list[float],
    langs_used: dict[str, int],
) -> dict[str, Any]:
    """Compute deterministic delivery telemetry from timestamped transcript lines."""
    full_text = " ".join(x[3] for x in lines).lower()
    word_count = len(WORD_RE.findall(full_text))
    speaking_dur_min = max(0.1, sum(max(0.0, x[1] - x[0]) for x in lines) / 60.0)
    wpm = round(word_count / speaking_dur_min) if word_count else 0

    fillers = {
        k: len(re.findall(rf"(?<![\w'’ʼ]){re.escape(k)}(?![\w'’ʼ])", full_text))
        for k in FILLER_PATTERNS
    }
    # Pause begins when segment i ends (`lines[i][1]`), not when segment i started.
    gaps = [
        (lines[i][1], lines[i + 1][0] - lines[i][1])
        for i in range(len(lines) - 1)
        if lines[i + 1][0] - lines[i][1] > 15.0
    ]
    return {
        "duration_min": round(dur_s / 60.0, 1),
        "word_count": word_count,
        "speaking_wpm": wpm,
        "chunk_langs": langs_used,
        "raw_peak": round(raw_peak, 4),
        "quiet_minutes": [i for i, r in enumerate(rms_min) if r < 0.01],
        "fillers": {k: v for k, v in fillers.items() if v},
        "long_gaps": [f"{format_ts(s)} ({g:.0f}s)" for s, g in gaps],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Local uk/en interview transcription via faster-whisper.")
    parser.add_argument("recording", help="Path to input audio/video recording (.mov, .mp4, .m4a, .wav)")
    parser.add_argument("output", help="Path to output markdown transcript (e.g. transcript.md)")
    parser.add_argument("--model", default="medium", help="Whisper model size (default: medium)")
    parser.add_argument(
        "--device",
        default="auto",
        choices=("auto", "mps", "cuda", "cpu"),
        help="Inference backend (default: auto -> cuda/mps/cpu with fallback)",
    )
    args = parser.parse_args()

    out_path = Path(args.output).expanduser().resolve()
    validate_output_path(out_path)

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

    m, active_device, active_compute = init_whisper_model(args.model, args.device)
    vad_opts = VadOptions(threshold=VAD_THRESHOLD)
    lines: list[tuple[float, float, str, str]] = []
    langs_used: dict[str, int] = {}

    def transcribe_chunk(seg: np.ndarray, speech_only: np.ndarray) -> tuple[str, list[Any]]:
        _, _, probs = m.detect_language(audio=speech_only)
        probs_dict = dict(probs)
        # Re-normalize strictly over Ukrainian/Slavic vs English so unrelated languages don't dilute confidence.
        pu = probs_dict.get("uk", 0.0) + 0.35 * probs_dict.get("ru", 0.0)
        pe = probs_dict.get("en", 0.0)
        conf = max(pu, pe) / ((pu + pe) or 1e-9)

        def decode(lang: str) -> tuple[list[Any], float]:
            ss, _ = m.transcribe(
                seg,
                language=lang,
                vad_filter=True,
                vad_parameters={"threshold": VAD_THRESHOLD},
                beam_size=5,
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                compression_ratio_threshold=2.4,
            )
            valid = [x for x in ss if not is_segment_hallucination(x)]
            tot = sum(x.end - x.start for x in valid) or 1e-9
            score = sum(x.avg_logprob * (x.end - x.start) for x in valid) / tot if valid else -9.0
            return valid, score

        if conf >= 0.82:
            chosen = "uk" if pu >= pe else "en"
            segs, _ = decode(chosen)
            return chosen, segs

        (su, scu), (se, sce) = decode("uk"), decode("en")
        return ("uk", su) if scu > sce else ("en", se)

    t = 0.0
    while t < dur:
        next_t = find_pause_boundary(audio, sr, t, dur)
        seg = audio[int(t * sr) : int(next_t * sr)]
        if len(seg) < sr:  # <1s tail
            break

        speech_only = extract_speech_frames(seg, sr, vad_opts)
        if speech_only is None:
            t = next_t
            continue

        try:
            lang, segs = transcribe_chunk(seg, speech_only)
        except RuntimeError as exc:
            if args.device == "auto" and active_device != "cpu":
                print(
                    f"Warning: {active_device} inference error ({exc}); hot-switching to CPU int8.",
                    file=sys.stderr,
                )
                m, active_device, active_compute = init_whisper_model(args.model, "cpu")
                lang, segs = transcribe_chunk(seg, speech_only)
            else:
                raise

        chunk_lines: list[tuple[float, float, str, str]] = []
        for s_ in segs:
            txt = s_.text.strip()
            if txt:
                chunk_lines.append((s_.start + t, s_.end + t, lang, txt))

        if chunk_lines:
            langs_used[lang] = langs_used.get(lang, 0) + 1
            lines.extend(chunk_lines)
            print(f"{format_ts(t)} {lang}", file=sys.stderr, flush=True)
        t = next_t

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(f"# Transcript ({os.path.basename(args.recording)})\n\n")
        f.write(
            f"Local Whisper `{args.model}` (`{active_device}/{active_compute}`), "
            f"language picked per ~30s pause-aligned chunk. "
            f"Auto transcription: names, numbers and technical terms may be wrong.\n\n"
        )
        for ts, _, lang, txt in lines:
            f.write(f"[{format_ts(ts)}] ({lang}) {txt}\n")

    stats = compute_telemetry(lines, dur, raw_peak, rms_min, langs_used)
    print("DEVICE", f"{active_device}/{active_compute}")
    print("DURATION_MIN", stats["duration_min"])
    print("WORD_COUNT", stats["word_count"])
    print("SPEAKING_WPM", stats["speaking_wpm"])
    print("CHUNK_LANGS", stats["chunk_langs"])
    print("RAW_PEAK(0-1; <0.05 = very quiet mic)", stats["raw_peak"])
    print("QUIET_MINUTES(rms<0.01 normalised)", stats["quiet_minutes"])
    print("FILLERS", stats["fillers"])
    print("LONG_GAPS>15s", stats["long_gaps"])
    print("TRANSCRIPT", str(out_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
