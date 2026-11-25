# interview-review

A local-first Claude Code skill that transcribes job interview screen/audio recordings (`.mov`, `.mp4`, `.m4a`, `.wav`) **100% offline** using `faster-whisper`, evaluates technical Q&A performance, checks factual accuracy, measures delivery telemetry, and generates a targeted study & drill plan for weak questions.

---

## Key Features

- **100% Local & Private Transcription**: Uses `ffmpeg` (or macOS `afconvert` fallback) + `faster-whisper` (`int8` on CPU). No audio or transcript ever leaves the machine.
- **Bilingual Per-Chunk Language Routing (`uk` / `en`)**: Interviews frequently switch between Ukrainian (HR/intro) and English (technical Q&A). The transcriber snaps ~30-second boundaries to natural low-energy pauses and detects `uk` vs `en` per chunk, running dual-decode comparison on ambiguous accented segments.
- **Automatic Gain Normalization & Hallucination Filtering**: Normalizes quiet macOS screen-recording microphone tracks (`99.9th` percentile peak scaling) and filters out Whisper silence hallucinations.
- **Structured Output Artifacts** (`~/Desktop/interview/interview_<company>/`):
  1. `transcript.md` — Timestamped `[MM:SS] (uk|en)` transcript.
  2. `overview.md` — 5-line verdict, strengths, top 5 prioritized improvements, full Q&A rating table (`strong` / `ok` / `weak`), delivery telemetry (`SPEAKING_WPM`, `FILLERS`, `LONG_GAPS>15s`, `QUIET_MINUTES`), commitments to verify (salary, hours, notice period), and evidence-based level estimate.
  3. `weak_questions.md` — Every weak or imprecise answer quoted with timestamp, error classification (*factual error* / *imprecise* / *incomplete*), a concise 30-second reference answer in English, and 2–4 concrete study topics.
- **Interactive Drill Mode**: Practice weak questions one by one in chat (`"давай по питаннях"`, `"practice"`, `"one by one"`).

---

## Installation

Clone directly into your Claude Code skills directory:

```bash
git clone git@github.com:aunth/interview-review.git ~/.claude/skills/interview-review
```

On first execution, `scripts/run.sh` automatically creates a local `.venv` and installs `faster-whisper` and `numpy`.

---

## Usage

### 1. Inside Claude Code (Skill Invocation)
Pass a recording path in chat:
```text
Розбери співбесіду ~/Desktop/Screen Recording 2026-11-24 at 14.00.00.mov (компанія Acme, роль Senior Backend Engineer)
```
or after the analysis is generated:
```text
Давай по питаннях (drill mode)
```

### 2. Standalone CLI Transcription
You can also run the local transcriber directly from the terminal:

```bash
~/.claude/skills/interview-review/scripts/run.sh \
  "$HOME/Desktop/Screen Recording.mov" \
  "$HOME/Desktop/interview/interview_acme/transcript.md" \
  --model medium
```

### Telemetry Output
At the end of transcription, `transcribe.py` prints delivery diagnostics to `stdout`:
- `DURATION_MIN`: Total recording length in minutes.
- `WORD_COUNT` & `SPEAKING_WPM`: Total words and effective speaking pace (words/min).
- `CHUNK_LANGS`: Distribution of `uk` vs `en` 30-second chunks.
- `RAW_PEAK`: Pre-normalization microphone peak (`< 0.05` indicates a very quiet mic gain).
- `QUIET_MINUTES`: Minutes where normalized RMS remained `< 0.01`.
- `FILLERS`: Counts of Ukrainian and English filler words (`like`, `you know`, `basically`, `actually`, `ну`, `типу`, `короче`, `значить`, `якби`).
- `LONG_GAPS>15s`: Timestamps and durations of pauses longer than 15 seconds.

---

## Repository Structure

```text
interview-review/
├── SKILL.md               # Claude Code skill definition & 6-step analysis rubric
├── README.md              # Documentation & CLI usage guide
├── .gitignore             # Excludes .venv/ and media recordings
└── scripts/
    ├── run.sh             # Bootstrap wrapper (creates .venv, installs faster-whisper & numpy)
    └── transcribe.py      # Pause-aligned uk/en chunk transcriber & delivery analyzer
```
