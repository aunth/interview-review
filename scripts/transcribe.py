"""Local transcription of an interview recording (uk/en mixed). Nothing leaves the machine.

Usage: transcribe.py <recording> <out_transcript.md> [--model medium]
Pipeline: afconvert -> 16 kHz mono wav -> numpy -> faster-whisper per 30 s chunk,
language chosen per chunk between uk and en (a single global language wrecks the
other-language parts). Also prints simple delivery stats.
"""
import os, re, subprocess, sys, tempfile, wave
import numpy as np
from faster_whisper import WhisperModel

CHUNK = 30  # seconds: Whisper's own window; language switches mid-call are common
LANGS = ("uk", "en")

def load_audio(path):
    tmp = tempfile.mkdtemp(prefix="irev_")
    wav = os.path.join(tmp, "a.wav")
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", path, wav], check=True)
    w = wave.open(wav)
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return a, w.getframerate(), wav

def main():
    src, out = sys.argv[1], sys.argv[2]
    model_name = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "medium"
    a, sr, wav = load_audio(src)
    dur = len(a) / sr
    raw_peak = float(np.percentile(np.abs(a), 99.9)) or 1e-6
    # Screen recordings are often very quiet: normalise so Whisper and the silence check work.
    a = np.clip(a * min(0.9 / raw_peak, 300.0), -1.0, 1.0)
    rms_min = [float(np.sqrt((a[i*60*sr:(i+1)*60*sr] ** 2).mean())) for i in range(int(dur // 60) + 1)]
    m = WhisperModel(model_name, device="cpu", compute_type="int8")
    lines, langs_used = [], {}
    t = 0.0
    while t < dur:
        seg = a[int(t*sr):int(min(t+CHUNK, dur)*sr)]
        if len(seg) < sr:  # <1 s tail
            break
        if float(np.sqrt((seg ** 2).mean())) < 0.01:  # near silence (after normalisation)
            t += CHUNK; continue
        _, _, probs = m.detect_language(audio=seg)
        probs = dict(probs)
        pu, pe = probs.get("uk", 0), probs.get("en", 0)
        conf = max(pu, pe) / ((pu + pe) or 1e-9)

        def decode(lang):
            ss, _ = m.transcribe(seg, language=lang, vad_filter=True,
                                 vad_parameters={"threshold": 0.3},
                                 beam_size=5, condition_on_previous_text=False)
            ss = list(ss)
            tot = sum(x.end - x.start for x in ss) or 1e-9
            score = sum(x.avg_logprob * (x.end - x.start) for x in ss) / tot if ss else -9
            return ss, score

        # Accented English is often mistaken for Ukrainian: when unsure, decode both ways
        # and keep the reading Whisper itself is more confident about.
        if conf >= 0.9:
            lang = "uk" if pu >= pe else "en"
            segs, _ = decode(lang)
        else:
            (su, scu), (se, sce) = decode("uk"), decode("en")
            lang, segs = ("uk", su) if scu > sce else ("en", se)
        langs_used[lang] = langs_used.get(lang, 0) + 1
        for s_ in segs:
            lines.append((s_.start + t, s_.end + t, lang, s_.text.strip()))
        print(f"{int(t//60):02d}:{int(t%60):02d} {lang}", file=sys.stderr, flush=True)
        t += CHUNK

    with open(out, "w") as f:
        f.write(f"# Transcript ({os.path.basename(src)})\n\n")
        f.write(f"Local Whisper `{model_name}`, language picked per {CHUNK}s chunk. "
                f"Auto transcription: names, numbers and technical terms may be wrong.\n\n")
        for ts, _, lang, txt in lines:
            f.write(f"[{int(ts//60):02d}:{int(ts%60):02d}] ({lang}) {txt}\n")

    # delivery stats (all text; speakers are not separated)
    text = " ".join(x[3] for x in lines).lower()
    fillers = {k: len(re.findall(rf"\b{k}\b", text)) for k in
               ["like", "you know", "basically", "i would say", "so", "um", "uh", "ну", "типу", "короче", "значить"]}
    gaps = [(lines[i][0], lines[i+1][0] - lines[i][1]) for i in range(len(lines) - 1)
            if lines[i+1][0] - lines[i][1] > 15]
    print("DURATION_MIN", round(dur / 60, 1))
    print("CHUNK_LANGS", langs_used)
    print("RAW_PEAK(0-1; <0.05 = very quiet mic)", round(raw_peak, 4))
    print("QUIET_MINUTES(rms<0.01 normalised)", [i for i, r in enumerate(rms_min) if r < 0.01])
    print("FILLERS", {k: v for k, v in fillers.items() if v})
    print("LONG_GAPS>15s", [f"{int(s//60):02d}:{int(s%60):02d} ({g:.0f}s)" for s, g in gaps])
    print("TRANSCRIPT", out)
    print("WAV", wav)

if __name__ == "__main__":
    main()
