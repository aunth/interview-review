---
name: interview-review
description: Analyse a screen/audio recording of a job interview or screening call. Transcribes it locally (Whisper, nothing is uploaded), then produces an overview, a Q&A review with factual-error checks, a list of weak questions with reference answers, delivery stats and a priority list of what to improve. Use when the user gives a recording path (.mov, .mp4, .m4a, .wav) of an interview, or says "розбери співбесіду", "analyse my interview", "що мені покращити після інтерв'ю".
---

# Interview review

Input: path to a recording (optionally company, role). Default recordings live on `~/Desktop` as `Screen Recording YYYY-MM-DD at HH.MM.SS.mov`.
Output folder: `~/Desktop/interview/interview_<company>/` containing `transcript.md`, `overview.md`, `weak_questions.md`. Chat reply: short verdict + top fixes + paths.

## Privacy (hard rules)
- The recording contains other people's voices. Transcribe ONLY with the local script below. Never send audio or transcript to any cloud transcription service, web tool or connector.
- Never delete or move the original recording. Temporary 16 kHz WAV buffers are cleaned up automatically in memory/tempdir by `transcribe.py`.

## Step 1. Probe
- `mdls -name kMDItemDurationSeconds -name kMDItemAudioChannelCount "<file>"`. No audio track (channel count null) -> tell the user the recording has no sound (macOS screen recording needs the microphone chosen in Options) and stop.
- Company/role: take from the user's message; otherwise ask once. If they do not know, use `unknown_company`. Folder name: lowercase, ASCII, underscores (`interview_acme`). If the folder exists, add a numeric suffix, never overwrite.

## Step 2. Transcribe (local)
```
~/.claude/skills/interview-review/scripts/run.sh "<recording>" "<out>/transcript.md"
```
- Run it with `run_in_background: true`. It takes about half of the recording length (35 min call ~ 17 min). First run also creates a venv and downloads the model, so allow extra time. Do not poll in a loop; wait for the completion notification.
- The script picks language per 30 s chunk (uk or en), normalises very quiet audio (typical for screen recordings) and prints stats: `RAW_PEAK`, `CHUNK_LANGS`, `FILLERS`, `LONG_GAPS>15s`, `QUIET_MINUTES`. Keep those lines for the overview.
- If it fails, show the real error. Do not fall back to a cloud tool.

## Step 3. Read the whole transcript
- Whisper errors are normal: names, numbers, company names and technical terms (e.g. "post grass" = Postgres, "read is" = Redis). The Ukrainian parts are less accurate than English. Quote only what is clear; mark doubtful spots `(перевірити на записі)`. Never build a harsh conclusion on one garbled line.
- Speakers are not separated. The mic usually carries both voices. The candidate is the one answering questions. Infer roles from content (recruiter, technical interviewer, candidate).
- Split the call into blocks with timestamps: small talk / HR screening / technical Q&A / company and vacancy pitch / candidate's own questions / wrap-up.

## Step 4. Analyse
1. **Q&A table.** For every question put to the candidate: timestamp, question, short summary of the answer, rating (strong / ok / weak), one-line reason.
2. **Technical correctness.** Check each technical claim against what you actually know. Label separately: *factual error* (wrong), *imprecise* (right idea, wrong wording or term), *incomplete* (right but shallow). Do not invent errors; if unsure, say it is unverified.
3. **Inconsistencies.** Contradictions inside the call (e.g. claiming no production cloud experience earlier, then describing manual deployments on AWS EC2), claims that do not match each other, terms used wrongly (e.g. confusing e2e tests with integration tests, or concurrency with parallelism).
4. **Commitments to verify.** Numbers and promises the candidate agreed to: salary (gross or net), working hours and time zone, start date, notice/bench terms, contract type. Flag anything accepted without clarifying.
5. **Delivery.** Filler words, long pauses (list timestamps), restarts, answer length and structure (does it have an example and a result?), English grammar patterns (3-5 recurring ones, with a corrected version), recording problems (quiet mic, camera/audio desync).
6. **Strengths.** What went well and what to repeat. Always include; be specific.
7. **Level estimate.** Only if there are at least 4 technical questions. Give a band (junior / junior+ / middle- / middle / middle+ / senior) with the evidence and explicit caveats: small sample, topics not covering the candidate's strongest area, interview measures articulation more than code quality. Otherwise write that the sample is too small. Do not infer depth from a stack list or CV; judge only what was demonstrated in the call.

## Step 5. Write the files
`overview.md`: header (date, company, role, duration, call format, language mix) -> 5-line verdict -> what went well -> top 5 improvements in priority order -> Q&A table -> delivery stats -> commitments to verify -> level estimate with caveats.

`weak_questions.md`: for each weak or ok-but-risky question: what was said (quote with timestamp), problems (error / imprecise / incomplete), a correct 30-second reference answer in English, what to study (2-4 concrete items). Reference answers must be technically correct; no filler.

`transcript.md` is written by the script; keep it as is.

## Step 6. Reply in chat (Ukrainian, plain, max ~15 lines)
- 2-3 sentence verdict. The biggest 3 fixes. Anything that needs checking right now (salary, hours). Folder path. Then offer a drill.
- Be honest and calibrated. No flattery and no harshness. If the user says they did badly, check against the transcript: confirm what is true, correct what is overstated.

## Drill mode (when the user says "practice", "давай по питаннях", "one by one")
Go through the weak questions one at a time: ask the question exactly as in the call, wait for the user's answer, then give: what was right, what to fix, a better version (<=30 s, English). Let the user retry or move on. If the user asks a "is X correct?" follow-up during the drill, answer the technical question directly and accurately (e.g. explaining the difference between `READ COMMITTED` and `REPEATABLE READ` isolation levels, or how the Node.js event loop handles microtasks vs macrotasks) before moving to the next question.
