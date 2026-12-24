#!/usr/bin/env python3
"""Optional offline transcription engine for the CampusKeep workbench.

The public API intentionally matches classroom_worker:

    transcribe(source, output, prompt, language, env) -> ([srt_path], duration)

``output`` is the per-run directory (``.../run_<configuration>``). This module
never writes to or removes ``source``. It writes a merged ``<stem>.json`` with
``duration`` and absolute-time ``segments`` plus an SRT, which are the files
classroom_library reads after classroom_worker publishes ``完成.json``.

No model or audio decoder is downloaded automatically. The default backend is
``auto``: use local MLX Whisper on Apple Silicon when its local model is
available, otherwise use a configured ``whisper-cli`` executable and local
GGML model. Paths can be supplied through environment variables:

* CANVAS_STUDY_WHISPER_BACKEND=auto|mlx_whisper|whisper-cli
* CANVAS_STUDY_WHISPER_MLX_MODEL=/path/to/local/MLX/model (weights.npz)
* CANVAS_STUDY_WHISPER_CPP_MODEL=/path/to/local/ggml-model.bin
* CANVAS_STUDY_WHISPER_CLI=/path/to/whisper-cli (or found on PATH)
* CANVAS_STUDY_FFMPEG=/path/to/ffmpeg (or found on PATH)

For MLX, the default model directory is ``模型/large-v3`` beside this module.
The engine uses 15-minute chunks and a two-second overlap to match the
workbench's resumable chunk reader. It is deliberately offline-only.
"""

from __future__ import annotations

import array
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from typing import Callable, Mapping


SCHEMA_VERSION = 1
SAMPLE_RATE = 16_000
CHUNK_SECONDS = 900
OVERLAP_SECONDS = 2
AUDIO_SUFFIXES = {".m4a", ".mp3", ".wav", ".mp4", ".aac", ".flac", ".ogg", ".opus"}


class TranscriptionError(RuntimeError):
    """A safe, actionable setup or transcription error."""


def digest(path: str | Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _timecode(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def check_srt(path: str | Path) -> dict[str, int | float]:
    """Validate the SRT subset consumed by classroom_worker."""
    text = Path(path).read_text(encoding="utf-8-sig")
    stamps = re.findall(
        r"(\d{2,}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2,}):(\d{2}):(\d{2}),(\d{3})",
        text,
    )
    if not stamps and not text.strip():
        return {"segments": 0, "last_end_seconds": 0.0}
    if not stamps:
        raise ValueError("SRT contains no valid timestamps")
    previous = -1.0
    end = 0.0
    for stamp in stamps:
        values = list(map(int, stamp))
        start = values[0] * 3600 + values[1] * 60 + values[2] + values[3] / 1000
        end = values[4] * 3600 + values[5] * 60 + values[6] + values[7] / 1000
        if start < previous or end < start:
            raise ValueError("SRT timestamps are out of order")
        previous = start
    return {"segments": len(stamps), "last_end_seconds": end}


def _wav_info(path: Path) -> tuple[int, int, int, float]:
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getcomptype() != "NONE":
                raise TranscriptionError("Audio WAV must be uncompressed PCM")
            frames = wav.getnframes()
            rate = wav.getframerate()
            return wav.getnchannels(), wav.getsampwidth(), rate, frames / rate
    except (wave.Error, EOFError) as exc:
        raise TranscriptionError("Could not read the decoded WAV audio") from exc


def _source_sidecar(audio: Path) -> Path:
    return audio.with_suffix(".source.json")


def _valid_decoded_audio(audio: Path, source_hash: str) -> bool:
    if not audio.is_file() or not _source_sidecar(audio).is_file():
        return False
    try:
        meta = json.loads(_source_sidecar(audio).read_text(encoding="utf-8"))
        channels, width, rate, duration = _wav_info(audio)
        return (
            meta.get("source_sha256") == source_hash
            and channels == 1
            and width == 2
            and rate == SAMPLE_RATE
            and duration > 0
        )
    except (OSError, ValueError, TranscriptionError):
        return False


def _decode_audio(source: Path, output: Path, source_hash: str, env: Mapping[str, str]) -> Path:
    """Create/reuse a derived 16 kHz mono WAV under output, never touch source."""
    output.mkdir(parents=True, exist_ok=True)
    audio = output / "识别用副本.wav"
    sidecar = _source_sidecar(audio)
    if _valid_decoded_audio(audio, source_hash):
        return audio

    temporary = output / "识别用副本.tmp.wav"
    temporary.unlink(missing_ok=True)

    # Avoid a decoder dependency for the common 16 kHz mono PCM WAV case.
    try:
        channels, width, rate, duration = _wav_info(source)
    except TranscriptionError:
        channels, width, rate, duration = 0, 0, 0, 0.0
    if channels == 1 and width == 2 and rate == SAMPLE_RATE and duration > 0:
        shutil.copyfile(source, temporary)
    else:
        ffmpeg = env.get("CANVAS_STUDY_FFMPEG") or shutil.which("ffmpeg")
        if not ffmpeg:
            raise TranscriptionError(
                "This recording format needs ffmpeg. Install ffmpeg or set CANVAS_STUDY_FFMPEG; "
                "the original recording was left unchanged."
            )
        command = [
            str(ffmpeg), "-nostdin", "-y", "-v", "error", "-i", str(source),
            "-vn", "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(temporary),
        ]
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=3600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            temporary.unlink(missing_ok=True)
            raise TranscriptionError("ffmpeg could not decode the recording") from exc
        if result.returncode:
            temporary.unlink(missing_ok=True)
            raise TranscriptionError("ffmpeg could not decode the recording")

    channels, width, rate, duration = _wav_info(temporary)
    if channels != 1 or width != 2 or rate != SAMPLE_RATE or duration <= 0:
        temporary.unlink(missing_ok=True)
        raise TranscriptionError("Decoded audio is not valid 16 kHz mono PCM")
    os.replace(temporary, audio)
    _atomic_json(sidecar, {"schema_version": SCHEMA_VERSION, "source_sha256": source_hash})
    return audio


def _model_path(env: Mapping[str, str], backend: str) -> Path:
    variable = "CANVAS_STUDY_WHISPER_MLX_MODEL" if backend == "mlx_whisper" else "CANVAS_STUDY_WHISPER_CPP_MODEL"
    configured = env.get(variable) or env.get("CANVAS_STUDY_WHISPER_MODEL")
    if configured:
        return Path(configured).expanduser()
    if backend == "mlx_whisper":
        return Path(__file__).resolve().parent / "模型" / "large-v3"
    return Path()


def _has_mlx() -> bool:
    try:
        return importlib.util.find_spec("mlx_whisper") is not None
    except (ImportError, ValueError):
        return False


def _mlx_ready(model: Path) -> bool:
    return model.is_dir() and (model / "weights.npz").is_file()


def _resolve_backend(env: Mapping[str, str], injected: Callable | None = None) -> tuple[str, Path, Callable]:
    """Select only an installed engine with an already-present local model."""
    if injected is not None:
        return "injected-test-engine", Path("local-test-model"), injected

    requested = (env.get("CANVAS_STUDY_WHISPER_BACKEND") or "auto").strip().lower()
    if requested not in {"auto", "mlx_whisper", "whisper-cli"}:
        raise TranscriptionError("CANVAS_STUDY_WHISPER_BACKEND must be auto, mlx_whisper, or whisper-cli")

    mlx_model = _model_path(env, "mlx_whisper")
    cli_model = _model_path(env, "whisper-cli")
    cli = env.get("CANVAS_STUDY_WHISPER_CLI") or shutil.which("whisper-cli")

    choices = [requested] if requested != "auto" else ["mlx_whisper", "whisper-cli"]
    for choice in choices:
        if choice == "mlx_whisper" and _has_mlx() and _mlx_ready(mlx_model):
            if sys.platform != "darwin" or platform.machine().lower() not in {"arm64", "aarch64"}:
                raise TranscriptionError("mlx_whisper requires macOS on Apple Silicon")
            return "mlx_whisper", mlx_model, _mlx_runner(mlx_model)
        if choice == "whisper-cli" and cli and cli_model.is_file():
            return "whisper-cli", cli_model, _cli_runner(Path(cli), cli_model)

    if requested == "mlx_whisper":
        raise TranscriptionError(
            "Offline MLX Whisper is unavailable. On Apple Silicon install mlx-whisper and set "
            "CANVAS_STUDY_WHISPER_MLX_MODEL to a local model directory containing weights.npz."
        )
    if requested == "whisper-cli":
        raise TranscriptionError(
            "Offline whisper-cli is unavailable. Install whisper-cli and set "
            "CANVAS_STUDY_WHISPER_CPP_MODEL to a local GGML model file."
        )
    raise TranscriptionError(
        "No offline transcription engine and local model were found. Install mlx-whisper on "
        "Apple Silicon, or whisper-cli, and provide a model path. Nothing will be downloaded."
    )


def _read_pcm(audio: Path, start: float, seconds: float) -> bytes:
    first_frame = max(0, round(start * SAMPLE_RATE))
    frame_count = max(0, round(seconds * SAMPLE_RATE))
    with wave.open(str(audio), "rb") as wav:
        wav.setpos(min(first_frame, wav.getnframes()))
        return wav.readframes(frame_count)


def _mlx_runner(model: Path) -> Callable:
    def run(pcm: bytes, language: str | None, prompt: str, env: Mapping[str, str]) -> Mapping:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
        import mlx_whisper
        import numpy as np

        language = (language or "").strip().lower()
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        return mlx_whisper.transcribe(
            samples,
            path_or_hf_repo=str(model),
            language=None if language in {"", "auto", "none"} else language,
            task="transcribe",
            initial_prompt=prompt,
            verbose=None,
            word_timestamps=True,
            hallucination_silence_threshold=2.0,
            condition_on_previous_text=False,
            temperature=(0.0, 0.2, 0.4),
        )
    return run


def _cli_timestamp(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})", value.strip())
    if not match:
        return None
    hours, minutes, seconds, millis = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis.ljust(3, "0")) / 1000


def _normalize_segments(result: Mapping) -> list[dict[str, object]]:
    """Accept MLX Whisper JSON and common whisper.cpp JSON output shapes."""
    rows = result.get("segments")
    if not isinstance(rows, list):
        rows = result.get("transcription")
    normalized: list[dict[str, object]] = []
    if not isinstance(rows, list):
        return normalized
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        offsets = row.get("offsets") if isinstance(row.get("offsets"), Mapping) else {}
        stamps = row.get("timestamps") if isinstance(row.get("timestamps"), Mapping) else {}
        start = row.get("start")
        end = row.get("end")
        try:
            if start is None and offsets.get("from") is not None:
                start = float(offsets["from"]) / 1000
            if end is None and offsets.get("to") is not None:
                end = float(offsets["to"]) / 1000
        except (TypeError, ValueError):
            continue
        if start is None:
            start = _cli_timestamp(stamps.get("from"))
        if end is None:
            end = _cli_timestamp(stamps.get("to"))
        try:
            start, end = float(start), float(end)
        except (TypeError, ValueError):
            continue
        text = str(row.get("text") or "").strip()
        if not text or not math.isfinite(start) or not math.isfinite(end) or end < start:
            continue
        normalized.append({"start": max(0.0, start), "end": max(0.0, end), "text": text})
    return sorted(normalized, key=lambda item: (float(item["start"]), float(item["end"])))


def _write_chunk_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)


def _cli_runner(executable: Path, model: Path) -> Callable:
    def run(pcm: bytes, language: str | None, prompt: str, env: Mapping[str, str], chunk_index: int) -> Mapping:
        with tempfile.TemporaryDirectory(prefix="canvas-study-whisper-") as temp_dir:
            folder = Path(temp_dir)
            wav_path = folder / "chunk.wav"
            output_prefix = folder / "chunk"
            _write_chunk_wav(wav_path, pcm)
            command = [str(executable), "-m", str(model), "-f", str(wav_path), "-oj", "-of", str(output_prefix)]
            if language and language.lower() not in {"auto", "none"}:
                command.extend(["-l", language])
            if prompt:
                command.extend(["-p", prompt])
            child_env = os.environ.copy()
            child_env.update(env)
            # These are understood by model download clients and keep the adapter offline.
            child_env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            try:
                result = subprocess.run(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, env=child_env, timeout=3600,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise TranscriptionError("whisper-cli could not process an audio chunk") from exc
            json_path = output_prefix.with_suffix(".json")
            if result.returncode or not json_path.is_file():
                raise TranscriptionError("whisper-cli failed to produce chunk JSON")
            try:
                value = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise TranscriptionError("whisper-cli produced invalid chunk JSON") from exc
            return {"segments": _normalize_segments(value)}
    return run


def _chunk_signature(source_hash: str, backend: str, model: Path, language: str | None, prompt: str) -> str:
    model_file = model / "weights.npz" if model.is_dir() else model
    try:
        stat = model_file.stat()
        model_state = {"path": str(model_file.resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    except OSError:
        model_state = {"path": str(model.expanduser().resolve(strict=False))}
    value = {
        "source_sha256": source_hash,
        "backend": backend,
        "model": model_state,
        "language": language or "auto",
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "schema_version": SCHEMA_VERSION,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _valid_chunk(path: Path, signature: str) -> list[dict[str, object]] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if value.get("engine_signature") != signature or not isinstance(value.get("segments"), list):
        return None
    return _normalize_segments(value)


def _write_srt(path: Path, segments: list[dict[str, object]]) -> None:
    lines: list[str] = []
    for number, segment in enumerate(segments, 1):
        lines.extend([
            str(number),
            f"{_timecode(float(segment['start']))} --> {_timecode(float(segment['end']))}",
            str(segment["text"]),
            "",
        ])
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temporary, path)


def transcribe(
    source: str | Path,
    output: str | Path,
    prompt: str,
    language: str | None,
    env: Mapping[str, str] | None,
    *,
    backend: Callable | None = None,
) -> tuple[list[Path], float]:
    """Transcribe one recording offline and return ``([srt_path], duration)``.

    ``backend`` is an injectable callable used by tests or embedding clients. It
    receives ``(pcm_bytes, language, prompt, env)`` and returns a mapping with
    a ``segments`` list in chunk-relative seconds. Production callers normally
    leave it unset and use a local MLX or whisper.cpp installation.
    """
    source_path = Path(source).expanduser()
    output_path = Path(output).expanduser()
    if not source_path.is_file():
        raise TranscriptionError("Recording file does not exist")
    if source_path.suffix.lower() not in AUDIO_SUFFIXES:
        raise TranscriptionError("Unsupported audio file extension")
    safe_env = dict(env or {})
    initial_hash = digest(source_path)
    engine_name, model_path, runner = _resolve_backend(safe_env, backend)
    audio_path = _decode_audio(source_path, output_path, initial_hash, safe_env)
    channels, width, sample_rate, duration = _wav_info(audio_path)
    if channels != 1 or width != 2 or sample_rate != SAMPLE_RATE or duration <= 0:
        raise TranscriptionError("Decoded audio is not valid 16 kHz mono PCM")

    work = output_path / "分段"
    work.mkdir(parents=True, exist_ok=True)
    total_chunks = math.ceil(duration / CHUNK_SECONDS)
    # When an embedding caller reuses an output directory for shorter audio,
    # discard only generated chunk files outside the new duration. The normal
    # workbench uses a content-hash directory, so this is usually a no-op.
    for stale in work.glob("chunk_*.json"):
        match = re.fullmatch(r"chunk_(\d+)\.json", stale.name)
        if match and int(match.group(1)) >= total_chunks:
            stale.unlink(missing_ok=True)
    signature = _chunk_signature(initial_hash, engine_name, model_path, language, prompt)
    merged: list[dict[str, object]] = []

    for index in range(total_chunks):
        offset = index * CHUNK_SECONDS
        read_start = max(0, offset - OVERLAP_SECONDS)
        read_end = min(duration, offset + CHUNK_SECONDS + OVERLAP_SECONDS)
        record = work / f"chunk_{index:03d}.json"
        local_segments = _valid_chunk(record, signature)
        if local_segments is None:
            pcm = _read_pcm(audio_path, read_start, read_end - read_start)
            if engine_name == "whisper-cli":
                raw = runner(pcm, language, prompt, safe_env, index)
            else:
                raw = runner(pcm, language, prompt, safe_env)
            local_segments = _normalize_segments(raw)
            _atomic_json(record, {
                "schema_version": SCHEMA_VERSION,
                "engine_signature": signature,
                "segments": local_segments,
            })

        owner_end = min(duration, offset + CHUNK_SECONDS)
        for segment in local_segments:
            start = read_start + float(segment["start"])
            end = read_start + float(segment["end"])
            center = (start + end) / 2
            # Keep each overlap segment in exactly one output chunk.
            if not (offset <= center < owner_end or (index == total_chunks - 1 and center == duration)):
                continue
            merged.append({
                "start": max(0.0, min(duration, start)),
                "end": max(0.0, min(duration, end)),
                "text": str(segment["text"]).strip(),
                "chunk": index,
            })
        merged.sort(key=lambda item: (float(item["start"]), float(item["end"])))
        _atomic_json(output_path / "进度.json", {
            "completed_chunks": index + 1,
            "total_chunks": total_chunks,
            "audio_duration_seconds": duration,
        })

    if digest(source_path) != initial_hash:
        raise TranscriptionError("Recording changed while it was being transcribed; no completion manifest was written")

    stem = source_path.stem
    json_path = output_path / f"{stem}.json"
    srt_path = output_path / f"{stem}.srt"
    text_path = output_path / f"{stem}.txt"
    _atomic_json(json_path, {"duration": duration, "segments": merged})
    _write_srt(srt_path, merged)
    text_lines = [f"[{_timecode(float(item['start']))}] {item['text']}" for item in merged]
    text_path.write_text("\n".join(text_lines) + ("\n" if text_lines else ""), encoding="utf-8")
    check = check_srt(srt_path) if merged else {"segments": 0, "last_end_seconds": 0.0}
    _atomic_json(output_path / "engine_manifest.json", {
        "schema": "canvas-study-transcript",
        "schema_version": SCHEMA_VERSION,
        "source_name": source_path.name,
        "source_sha256": initial_hash,
        "engine": engine_name,
        "model": model_path.name,
        "language": language or "auto",
        "audio_duration_seconds": duration,
        "completed_at": dt.datetime.now().astimezone().isoformat(),
        "json_file": json_path.name,
        "srt_files": [srt_path.name],
        "quality": "raw machine transcription; human verification required",
        "checks": [check],
    })
    return [srt_path], duration


__all__ = ["TranscriptionError", "check_srt", "digest", "transcribe"]
