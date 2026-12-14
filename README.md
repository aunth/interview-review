# interview-review

A local-first agent skill (compatible with **Claude Code** and **Gemini CLI / Antigravity**) that transcribes job interview screen/audio recordings (`.mov`, `.mp4`, `.m4a`, `.wav`, `.mkv`, `.webm`, `.mp3`) **100% offline** using `faster-whisper`, evaluates technical Q&A performance, checks factual accuracy, measures delivery telemetry, and generates a targeted study & drill plan for weak questions.

---

## Key Features

- **100% Local & Private Transcription**: Decodes audio via `ffmpeg` (with multi-stream `amix` support so dual-track system + microphone recordings never drop a speaker, plus macOS `afconvert` fallback) inside an ephemeral `TemporaryDirectory`. Nothing is ever uploaded.
- **Hardware-Accelerated Inference (`auto` -> `cuda` / `mps` / P-core `cpu`)**: Automatically uses Apple Silicon Metal (`mps/float16`, ~3.5x faster than default CPU), NVIDIA `cuda`, or `int8` CPU pinned strictly to physical Performance cores on Apple Silicon (avoiding Efficiency-core thread barrier contention), with automatic runtime fallback.
- **Silero Pre-VAD & Bilingual Per-Chunk Routing (`uk` / `en`)**: Snaps ~30-second boundaries to natural low-energy 100 ms pauses, short-circuits silent chunks in ~20 ms via Silero VAD (preventing pre-call silence from skewing `CHUNK_LANGS`), and detects `uk` vs `en` on speech-only frames with dual-decode fallback on ambiguous accented segments.
- **Gain Normalization & Hallucination Filtering**: Scales quiet screen-recording microphone tracks (`99.9th` percentile peak normalization) and filters subtitle watermarks, short silence-outro hallucinations, and decoder repetition loops without false-positive drops on real candidate answers.
- **Structured Output Artifacts** (`~/Desktop/interview/interview_<company>/`):
  1. `transcript.md` — Timestamped `[MM:SS] (uk|en)` (or `[HH:MM:SS]`) transcript.
  2. `overview.md` — 5-line verdict, strengths, top 5 prioritized improvements, full Q&A rating table (`strong` / `ok` / `weak`), delivery telemetry, commitments to verify (salary gross/net, hours, notice/bench period), and evidence-based level estimate.
  3. `weak_questions.md` — Every weak or imprecise answer quoted with timestamp, error classification (*Фактична помилка* / *Неточність* / *Неповнота*), a concise 30-second reference answer in English, and 2–4 concrete study topics.
- **Interactive Drill Mode**: Practice weak questions one by one in chat (`"давай по питаннях"`, `"practice"`, `"one by one"`).

---

## Installation

Clone into your agent skills directory:

```bash
# Claude Code
git clone https://github.com/aunth/interview-review.git ~/.claude/skills/interview-review

# Gemini CLI / Antigravity
git clone https://github.com/aunth/interview-review.git ~/.agents/skills/interview-review
```

On first execution, `scripts/run.sh` atomically provisions `.venv` and installs `faster-whisper` and `numpy`.

---

## Usage

### 1. Inside Claude Code / Antigravity (Skill Invocation)
Pass a recording path in chat:
```text
Розбери співбесіду ~/Desktop/Screen Recording 2026-11-24 at 14.00.00.mov (компанія Acme, роль Senior Backend Engineer)
```
or after the analysis is generated:
```text
Давай по питаннях
```

### 2. Standalone CLI Transcription
Run the local transcriber directly from the terminal:

```bash
~/.claude/skills/interview-review/scripts/run.sh \
  "$HOME/Desktop/Screen Recording.mov" \
  "$HOME/Desktop/interview/interview_acme/transcript.md" \
  --model medium \
  --device auto
```

### Telemetry Output
At the end of transcription, `transcribe.py` prints delivery diagnostics to `stdout`:
- `DEVICE`: Active inference backend and compute precision (e.g. `mps/float16`, `cpu/int8`).
- `DURATION_MIN`: Total recording length in minutes.
- `WORD_COUNT` & `SPEAKING_WPM`: Total words (handling Ukrainian apostrophes/hyphens) and effective speaking pace (words/min).
- `CHUNK_LANGS`: Distribution of active-speech `uk` vs `en` ~30-second chunks.
- `RAW_PEAK`: Pre-normalization microphone peak (`< 0.05` indicates a very quiet mic gain).
- `QUIET_MINUTES`: Minutes where normalized RMS remained `< 0.01`.
- `FILLERS`: Counts of English and Ukrainian filler words/phrases (`like`, `you know`, `basically`, `actually`, `kind of`, `sort of`, `i would say`, `i mean`, `um`, `uh`, `ну`, `типу`, `короче`, `значить`, `якби`, `в принципі`, `скажімо так`).
- `LONG_GAPS>15s`: Exact pause-start timestamps and durations of silent gaps longer than 15 seconds.
- `TRANSCRIPT`: Resolved absolute path to the generated `transcript.md`.

### Running Tests
```bash
~/.claude/skills/interview-review/.venv/bin/python -m unittest discover -s ~/.claude/skills/interview-review/tests -v
```

---

## Repository Structure

```text
interview-review/
├── SKILL.md               # Agent skill definition & 6-step deterministic analysis rubric
├── README.md              # Documentation & CLI usage guide
├── .gitignore             # Excludes .venv/, caches, media recordings, and local outputs
├── scripts/
│   ├── run.sh             # Portable bash bootstrap wrapper (atomic .venv provisioning)
│   └── transcribe.py      # Multi-stream, pre-VAD, pause-aligned uk/en Whisper transcriber
└── tests/
    └── test_transcribe.py # Unit & integration tests for audio decoding, DSP, and telemetry
```
