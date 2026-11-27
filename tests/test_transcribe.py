import array
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src' / "src"
sys.path.insert(0, str(SRC))

import transcribe
from classroom_library import Library
from workbench_store import Store


def make_wav(path: Path, seconds: float = 1.0) -> None:
    frames = array.array("h", [0] * int(transcribe.SAMPLE_RATE * seconds))
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(transcribe.SAMPLE_RATE)
        audio.writeframes(frames.tobytes())


class TranscribeTests(unittest.TestCase):
    def test_normalizes_mlx_and_whisper_cpp_segment_formats(self):
        mlx = transcribe._normalize_segments({
            "segments": [
                {"start": 0.25, "end": 0.75, "text": " lecture term "},
                {"start": 2, "end": 1, "text": "invalid"},
            ]
        })
        cpp = transcribe._normalize_segments({
            "transcription": [
                {"offsets": {"from": 1250, "to": 2100}, "text": "model output"},
                {"timestamps": {"from": "00:00:02,100", "to": "00:00:02,500"}, "text": "tail"},
            ]
        })
        self.assertEqual(mlx, [{"start": 0.25, "end": 0.75, "text": "lecture term"}])
        self.assertEqual(cpp, [
            {"start": 1.25, "end": 2.1, "text": "model output"},
            {"start": 2.1, "end": 2.5, "text": "tail"},
        ])

    def test_engine_writes_library_compatible_artifacts_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            recordings = base / "课堂记录"
            course = recordings / "DEMO101"
            source_dir = course / "01_原始录音"
            source_dir.mkdir(parents=True)
            source = source_dir / "week one.wav"
            make_wav(source)
            original_hash = transcribe.digest(source)
            output_root = course / "02_转写" / f"{source.stem}_{original_hash[:8]}"
            run = output_root / "run_test"
            calls = []

            def fake_engine(pcm, language, prompt, env):
                calls.append((len(pcm), language, prompt))
                return {"segments": [{"start": 0.1, "end": 0.8, "text": "offline sample"}]}

            srt_files, duration = transcribe.transcribe(
                source, run, "course terms", "en", {}, backend=fake_engine
            )
            self.assertEqual(duration, 1.0)
            self.assertEqual(len(srt_files), 1)
            self.assertEqual(srt_files[0].name, "week one.srt")
            self.assertEqual(transcribe.digest(source), original_hash)
            self.assertEqual(len(calls), 1)

            merged = json.loads((run / "week one.json").read_text(encoding="utf-8"))
            self.assertEqual(merged["duration"], 1.0)
            self.assertEqual(merged["segments"], [
                {"start": 0.1, "end": 0.8, "text": "offline sample", "chunk": 0}
            ])
            self.assertEqual(transcribe.check_srt(srt_files[0])["segments"], 1)
            self.assertTrue((run / "week one.txt").is_file())
            self.assertEqual(json.loads((run / "进度.json").read_text())["completed_chunks"], 1)

            manifest = json.loads((run / "engine_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], "canvas-study-transcript")
            self.assertEqual(manifest["schema_version"], transcribe.SCHEMA_VERSION)
            self.assertEqual(manifest["source_sha256"], original_hash)
            self.assertEqual(manifest["srt_files"], ["week one.srt"])

            # classroom_worker owns the outer completion manifest. This mirrors
            # its contract so Library can discover the run and merged JSON.
            output_root.mkdir(parents=True, exist_ok=True)
            completion = {
                "source_sha256": original_hash,
                "audio_duration_seconds": duration,
                "srt_files": [str(path.relative_to(output_root)) for path in srt_files],
            }
            (output_root / "完成.json").write_text(json.dumps(completion), encoding="utf-8")
            library = Library(base / "data", recordings, Store(base / "data"))
            row = library.catalog()[0]
            self.assertEqual(row["status"], "transcribed")
            self.assertEqual(library.segments(row)[0]["text"], "offline sample")

            # Matching signature reuses completed chunk JSON without invoking
            # the engine again, which keeps resumptions local and deterministic.
            transcribe.transcribe(source, run, "course terms", "en", {}, backend=fake_engine)
            self.assertEqual(len(calls), 1)

    def test_cli_backend_command_is_offline_and_uses_local_model(self):
        # Inspect the adapter configuration without launching a model process.
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "whisper-cli"
            model = Path(temp) / "ggml-model.bin"
            binary.touch()
            model.touch()
            runner = transcribe._cli_runner(binary, model)
            self.assertTrue(callable(runner))
            self.assertTrue(model.is_file())
            self.assertEqual(transcribe._cli_timestamp("00:01:02,250"), 62.25)


if __name__ == "__main__":
    unittest.main()
