---
name: interview-review
description: Analyse a screen/audio recording of a job interview or screening call. Transcribes it locally (Whisper, nothing is uploaded), then produces an overview, a Q&A review with factual-error checks, a list of weak questions with reference answers, delivery stats and a priority list of what to improve. Use when the user gives a recording path (.mov, .mp4, .m4a, .wav) of an interview, or says "розбери співбесіду", "analyse my interview", "що мені покращити після інтерв'ю", "давай по питаннях".
---

# Interview review

Input: path to a recording or existing interview folder (optionally company, role). Default recordings live on `~/Desktop` as `Screen Recording YYYY-MM-DD at HH.MM.SS.mov`.
Output folder: `~/Desktop/interview/interview_<company>/` containing `transcript.md`, `overview.md`, `weak_questions.md`. Chat reply: short verdict + top fixes + paths.

## Privacy (hard rules)
- The recording contains other people's voices. Transcribe ONLY with the local script below. Never send audio or transcript to any cloud transcription service, web tool or connector.
- Never delete or move the original recording. Temporary 16 kHz WAV buffers are cleaned up automatically in memory/tempdir by `transcribe.py`.

## Step 1. Probe & Resolve Output Folder
- Company/role: take from the user's message; otherwise ask once. If they do not know, use `unknown_company`. Folder name: lowercase, ASCII, underscores (`interview_acme`).
- **Idempotency check:** If `~/Desktop/interview/interview_<company>/transcript.md` already exists and is non-empty:
  - If the user is re-analysing or asking for drill mode on this interview, reuse the existing `transcript.md` and skip Step 2.
  - Only create a numeric-suffixed folder (`interview_acme_2`) if the user provides a *different* recording for the same company.
- **Audio probe (only when transcribing a new recording):**
  Run `mdls -name kMDItemDurationSeconds -name kMDItemAudioChannelCount "<file>"`.
  - If `kMDItemDurationSeconds` is valid (not `(null)`) AND `kMDItemAudioChannelCount` is `(null)` or `0`, tell the user the recording has no audio track (macOS screen recording requires selecting a microphone in Options) and stop.
  - If BOTH `kMDItemDurationSeconds` and `kMDItemAudioChannelCount` are `(null)`, the file is merely unindexed by Spotlight (e.g. external drive, `/tmp`, or newly created). Verify audio presence via `ffprobe -v error -select_streams a -show_entries stream=channels -of csv=p=0 "<file>"` or `afinfo "<file>"` before proceeding.

## Step 2. Transcribe (local)
```bash
~/.claude/skills/interview-review/scripts/run.sh "<recording>" "<out>/transcript.md"
```
- Run with `run_in_background: true`. It takes roughly half of the recording duration (35 min call ~ 17 min). First run also creates `.venv` and downloads the Whisper model, so allow extra time. Do not poll in a loop; wait for the background task completion notification.
- The script picks language per ~30 s pause-aligned chunk (`uk` or `en`), normalises quiet audio, and prints telemetry to `stdout`: `DURATION_MIN`, `WORD_COUNT`, `SPEAKING_WPM`, `CHUNK_LANGS`, `RAW_PEAK`, `QUIET_MINUTES`, `FILLERS`, `LONG_GAPS>15s`, `TRANSCRIPT`. Keep those lines for `overview.md`.
- If it fails, show the exact stderr error. Never fall back to a cloud tool.

## Step 3. Read the whole transcript
- Whisper errors are expected: names, numbers, company names and technical terms (e.g. "post grass" = Postgres, "read is" = Redis, "fxscript" = TypeScript). Ukrainian chunks have higher WER than English. Quote only clear lines; mark garbled spots `(перевірити на записі)`. Never base a harsh critique on a single garbled line.
- Speakers are not separated (single mixed track). Infer speaker roles from context: the interviewer asks questions and pitches the company/vacancy; the candidate answers questions about their background and stack.
- Split the call into timestamped blocks: small talk / HR screening / technical Q&A / company and vacancy pitch / candidate's questions / wrap-up.

## Step 4. Analyse
1. **Q&A table.** For every question put to the candidate: timestamp, question, concise summary of the candidate's answer, rating (`strong` / `ok` / `weak`), one-line reason.
2. **Technical correctness.** Check each technical claim. Label separately: *factual error* (wrong statement), *imprecise* (right concept, wrong terminology), *incomplete* (surface-level, missing core mechanism). Do not invent errors; if a line is garbled by Whisper, mark it unverified.
3. **Inconsistencies.** Internal contradictions inside the call (e.g. claiming no production cloud experience earlier, then describing manual deployments on AWS EC2), or misapplied terms (e.g. confusing e2e tests with integration tests, or concurrency with parallelism).
4. **Commitments to verify.** Numbers and terms the candidate accepted: salary (gross vs net, tax coverage), working hours and time zone overlap, start date, paid/unpaid notice or bench terms, contract type. Flag anything agreed to without clarification.
5. **Delivery.**
   - **Telemetry attribution caveat:** `SPEAKING_WPM`, `WORD_COUNT`, and `FILLERS` printed by `transcribe.py` cover the entire recording (interviewer + candidate combined). Inspect the candidate's turns in `transcript.md` before attributing filler counts or speaking pace to the candidate.
   - List long pauses during candidate answers (with timestamps), restarts, answer structure (whether it includes a concrete project example and outcome), recurring English grammar mistakes (3–5 patterns with corrected versions), and recording issues (`RAW_PEAK < 0.05` quiet mic, video/audio freezes).
6. **Strengths.** Specific answers, architectural examples, or communication habits that worked well and should be repeated.
7. **Level estimate.** Only if there are at least 4 technical questions. Provide a band (`junior` / `junior+` / `middle-` / `middle` / `middle+` / `senior`) backed by call evidence and explicit caveats (small sample size, topics missed, verbal articulation vs production code). If fewer than 4 technical questions were asked, state that the technical sample is too small to estimate a level. Do not infer depth from a stack list or CV; judge only what was demonstrated in the call.

## Step 5. Write the files (Both files are mandatory)
You MUST write both `overview.md` and `weak_questions.md` using the structure below. Do not skip `overview.md`.

### `overview.md` required sections:
1. `# Огляд співбесіди: <Company> (<YYYY-MM-DD>)` — Role, Duration, Format (HR / Technical), Language mix (`uk`/`en` chunk ratio).
2. `## Вердикт (5 рядків)` — High-level assessment of pass likelihood and positioning.
3. `## Що пройшло добре` — Bulleted strengths with timestamps.
4. `## Топ-5 пріоритетів для покращення` — Ordered by impact.
5. `## Розбір питань (Q&A)` — Markdown table: `| Час | Питання | Відповідь (коротко) | Оцінка (strong/ok/weak) | Коментар |`.
6. `## Подача та телеметрія` — `SPEAKING_WPM`, `RAW_PEAK`, candidate fillers, long pauses during answers, 3–5 English grammar corrections.
7. `## Домовленості для перевірки` — Salary (gross/net), schedule/timezone, notice period, stack claims.
8. `## Оцінка рівня (Level Estimate)` — Band + evidence + caveats (or note if `< 4` technical questions).

### `weak_questions.md` required sections (for EVERY `weak` or `ok-but-risky` question):
Each item MUST contain all 5 blocks:
1. `## <N>. <Question topic> (<MM:SS>)`
2. `**Що було сказано:**` Quote/summary of the candidate's actual answer.
3. `**Проблеми:**` Bulleted breakdown labeled with *Фактична помилка*, *Неточність*, or *Неповнота*.
4. `**Еталон (30 секунд, англійською):**` A technically rigorous, filler-free 30-second reference answer in English (mandatory for every question).
5. `**Що підготувати:**` 2–4 concrete concepts or code examples to review.

Keep `transcript.md` untouched as written by `transcribe.py`.

## Step 6. Reply in chat (Ukrainian, plain, max ~15 lines)
- 2–3 sentence calibrated verdict (no flattery, no harshness).
- Top 3 actionable fixes.
- Urgent commitments to verify (salary gross/net, timezone, etc.).
- Clickable paths to `overview.md`, `weak_questions.md`, and `transcript.md`.
- Offer interactive drill mode.

## Drill mode (when the user says "practice", "давай по питаннях", "one by one")
Iterate through `weak_questions.md` one question at a time:
1. Ask the question as posed in the interview and wait for the user's response.
2. Evaluate their response: what was accurate, what was missing or imprecise, and provide a concise `<= 30s` English reference version.
3. If the user asks a technical clarifying question (e.g. "is X correct?") during the drill, answer the technical question directly and accurately (e.g. explaining the difference between `READ COMMITTED` and `REPEATABLE READ` isolation levels, or how the Node.js event loop handles microtasks vs macrotasks) before moving to the next question.
