from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path

import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import transcribe  # noqa: E402


class TranscribeUnitTests(unittest.TestCase):
    def test_format_ts_under_and_over_one_hour(self) -> None:
        self.assertEqual(transcribe.format_ts(0.0), "00:00")
        self.assertEqual(transcribe.format_ts(375.9), "06:15")
        self.assertEqual(transcribe.format_ts(3661.2), "01:01:01")

    def test_find_pause_boundary_snaps_to_lowest_energy_window(self) -> None:
        sr = transcribe.TARGET_SR
        dur_s = 40.0
        audio = np.full(int(dur_s * sr), 0.25, dtype=np.float32)
        # Insert a clean 300ms silent pause around 26.5s..26.8s (within [24s..30s])
        pause_lo = int(26.5 * sr)
        pause_hi = int(26.8 * sr)
        audio[pause_lo:pause_hi] = 0.0

        boundary = transcribe.find_pause_boundary(audio, sr, 0.0, dur_s)
        self.assertGreaterEqual(boundary, 26.5)
        self.assertLessEqual(boundary, 26.8)

    def test_hallucination_filter_preserves_long_real_turn_with_polite_ending(self) -> None:
        # Short standalone outro hallucination -> filtered
        self.assertTrue(transcribe.is_hallucination("Дякую за увагу!"))
        self.assertTrue(transcribe.is_hallucination("Thank you for watching."))
        # Unconditional watermark -> filtered even in longer text
        self.assertTrue(
            transcribe.is_hallucination(
                "Тут є довший текст, але в кінці додано субтитри зробив хтось на ютубі"
            )
        )
        # Real multi-sentence candidate answer containing 'дякую за увагу' -> MUST NOT be dropped
        real_answer = (
            "На проєкті я відповідав за PostgreSQL транзакції, оптимізацію індексів та черги в Redis, "
            "дякую за увагу, готовий відповісти на ваші технічні питання."
        )
        self.assertFalse(transcribe.is_hallucination(real_answer))

    def test_repetition_loop_and_acoustic_segment_hallucination(self) -> None:
        self.assertTrue(transcribe.is_hallucination("Угу. Угу. Угу. Угу. Угу. Угу."))
        self.assertTrue(
            transcribe.is_hallucination("Thank you. Thank you. Thank you. Thank you.")
        )
        # Normal emphatic speech (3 repeats in a real sentence) is preserved
        self.assertFalse(transcribe.is_hallucination("Так, так, так, ми використовували TypeORM з QueryBuilder."))

        noisy_seg = SimpleNamespace(
            text="Some random muttered words",
            no_speech_prob=0.92,
            avg_logprob=-1.35,
        )
        self.assertTrue(transcribe.is_segment_hallucination(noisy_seg))

        clear_seg = SimpleNamespace(
            text="We used repeatable read isolation for balance transfers.",
            no_speech_prob=0.05,
            avg_logprob=-0.22,
        )
        self.assertFalse(transcribe.is_segment_hallucination(clear_seg))

    def test_telemetry_ukrainian_apostrophes_fillers_and_exact_gap_start(self) -> None:
        # Segment 0: 10.0s -> 30.0s (20s utterance)
        # Pause of 22s starts at 30.0s (`00:30`), NOT 10.0s (`00:10`)!
        # Segment 1: 52.0s -> 60.0s
        lines = [
            (10.0, 30.0, "uk", "На інтерв'ю ми об'єднали пам'ять і, в принципі, типу пояснили кеш."),
            (52.0, 60.0, "en", "Basically, I would say we avoided N-plus-one queries, like, everywhere."),
        ]
        stats = transcribe.compute_telemetry(
            lines=lines,
            dur_s=60.0,
            raw_peak=0.04123,
            rms_min=[0.05],
            langs_used={"uk": 1, "en": 1},
        )
        # Verify apostrophe/hyphen words ("інтерв'ю", "об'єднали", "пам'ять", "n-plus-one") are not split
        self.assertEqual(stats["word_count"], 21)
        self.assertEqual(
            stats["fillers"],
            {"like": 1, "basically": 1, "i would say": 1, "типу": 1, "в принципі": 1},
        )
        self.assertEqual(stats["long_gaps"], ["00:30 (22s)"])

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe required for container tests",
    )
    def test_video_only_recording_fails_cleanly_without_creating_orphan_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video_only = Path(tmp) / "silent_screen.mov"
            out_file = Path(tmp) / "nested_orphan_dir" / "transcript.md"

            subprocess.run(
                [
                    "ffmpeg",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:d=1",
                    "-c:v",
                    "libx264",
                    "-an",
                    str(video_only),
                    "-y",
                    "-loglevel",
                    "error",
                ],
                check=True,
            )

            transcribe.validate_output_path(out_file)
            with self.assertRaisesRegex(RuntimeError, "No audio stream found"):
                transcribe.load_audio(str(video_only))

            # Crucial invariant: failed load_audio must NOT leave an empty output directory behind.
            self.assertFalse(out_file.parent.exists())

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe required for multi-stream amix test",
    )
    def test_multistream_audio_mixes_all_tracks_instead_of_dropping_second_speaker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dual_track = Path(tmp) / "dual_track.mov"
            subprocess.run(
                [
                    "ffmpeg",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=880:duration=1",
                    "-map",
                    "0:a",
                    "-map",
                    "1:a",
                    "-c:a",
                    "aac",
                    str(dual_track),
                    "-y",
                    "-loglevel",
                    "error",
                ],
                check=True,
            )

            audio, sr = transcribe.load_audio(str(dual_track))
            self.assertEqual(sr, transcribe.TARGET_SR)

            fft = np.abs(np.fft.rfft(audio))
            freqs = np.fft.rfftfreq(len(audio), 1.0 / sr)
            peak_440 = float(np.max(fft[(freqs > 430) & (freqs < 450)]))
            peak_880 = float(np.max(fft[(freqs > 870) & (freqs < 890)]))

            self.assertGreater(peak_440, 200.0)
            self.assertGreater(peak_880, 200.0)

    def test_pre_vad_skips_pure_noise_chunk(self) -> None:
        rng = np.random.default_rng(123)
        noise = rng.normal(0.0, 0.03, transcribe.TARGET_SR * 5).astype(np.float32)
        vad_opts = transcribe.VadOptions(threshold=transcribe.VAD_THRESHOLD)
        self.assertIsNone(transcribe.extract_speech_frames(noise, transcribe.TARGET_SR, vad_opts))


if __name__ == "__main__":
    unittest.main()
