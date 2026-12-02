"""ASR 适配器：默认 faster-whisper，可选云端实现。"""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.core.cuda import enable_cuda_dlls
from app.ingest.subtitles import SubtitleCue, dedupe_cues


class ASRUnavailableError(RuntimeError):
    code = "ASR_FAILED"


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _AudioChunk:
    path: Path
    offset_ms: int
    start_ms: int
    end_ms: int


class ASRProvider(Protocol):
    async def transcribe(self, audio_path: Path, language: str | None) -> list[SubtitleCue]: ...


class FasterWhisperProvider:
    def __init__(
        self,
        *,
        model: str = "small",
        device: str = "auto",
        compute_type: str = "int8",
        beam_size: int = 5,
        vad: bool = True,
        word_timestamps: bool = True,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        condition_on_previous_text: bool = False,
        vad_min_silence_ms: int = 500,
        vad_speech_pad_ms: int = 200,
        concurrency: int = 1,
        batch_size: int = 1,
        chunk_seconds: int = 0,
        chunk_overlap_seconds: float = 1.5,
    ) -> None:
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        if self.device == "cpu" and "float16" in self.compute_type:
            # CPU 不支持 float16 / int8_float16，自动降为 int8
            self.compute_type = "int8"
        self.beam_size = beam_size
        self.vad = vad
        self.word_timestamps = word_timestamps
        self.initial_prompt = initial_prompt
        self.hotwords = hotwords
        self.condition_on_previous_text = condition_on_previous_text
        self.vad_min_silence_ms = vad_min_silence_ms
        self.vad_speech_pad_ms = vad_speech_pad_ms
        self._model = None
        self._batch_pipeline = None
        self.batch_size = max(batch_size, 1)
        self.concurrency = max(concurrency, 1)
        self.chunk_seconds = max(chunk_seconds, 0)
        self.chunk_overlap_seconds = max(chunk_overlap_seconds, 0.0)
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._load_lock = threading.Lock()

    def _load(self):
        with self._load_lock:
            if self._model is not None:
                return self._model
            if self.device in {"auto", "cuda"}:
                enable_cuda_dlls()
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise ASRUnavailableError(
                    "未安装 faster-whisper，请执行：pip install -e '.[asr]'"
                ) from exc
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
                num_workers=max(self.concurrency, 1),
            )
            return self._model

    def _transcribe_sync(self, audio_path: Path, language: str | None) -> list[SubtitleCue]:
        try:
            return self._run_transcribe(audio_path, language)
        except RuntimeError as exc:
            # Windows / 无 CUDA 运行时常见：cublas/cudnn 缺失，自动退回 CPU
            message = str(exc).lower()
            if self.device != "cpu" and any(
                token in message for token in ("cublas", "cudnn", "cuda", "gpu")
            ):
                with self._load_lock:
                    self.device = "cpu"
                    self.compute_type = "int8"
                    self._model = None
                return self._run_transcribe(audio_path, language)
            raise

    @staticmethod
    def _segments_to_cues(segments) -> list[SubtitleCue]:
        cues: list[SubtitleCue] = []
        for segment in segments:
            text = (segment.text or "").strip()
            if not text:
                continue
            start_ms = int(segment.start * 1000)
            end_ms = int(segment.end * 1000)
            if end_ms > start_ms:
                cues.append(SubtitleCue(start_ms, end_ms, text))
        return dedupe_cues(cues)

    def _run_transcribe(self, audio_path: Path, language: str | None) -> list[SubtitleCue]:
        model = self._load()
        common = {
            "language": language,
            "beam_size": self.beam_size,
            "vad_filter": self.vad,
            "condition_on_previous_text": self.condition_on_previous_text,
            "initial_prompt": self.initial_prompt,
            "hotwords": self.hotwords or None,
            "vad_parameters": {
                "min_silence_duration_ms": self.vad_min_silence_ms,
                "speech_pad_ms": self.vad_speech_pad_ms,
            },
        }
        # 快速模式使用 BatchedInferencePipeline：GPU 上可显著提升长音频吞吐。
        if self.batch_size > 1 and not self.word_timestamps:
            try:
                if self._batch_pipeline is None:
                    from faster_whisper import BatchedInferencePipeline

                    self._batch_pipeline = BatchedInferencePipeline(model=model)
                segments, _info = self._batch_pipeline.transcribe(
                    str(audio_path),
                    batch_size=self.batch_size,
                    without_timestamps=False,
                    **common,
                )
                return self._segments_to_cues(segments)
            except Exception as exc:
                logger.warning(
                    "batched_asr_failed fallback_to_normal batch_size=%s error=%s",
                    self.batch_size,
                    exc,
                )
        segments, _info = model.transcribe(
            str(audio_path),
            word_timestamps=self.word_timestamps,
            **common,
        )
        return self._segments_to_cues(segments)

    def _slice_wav(self, audio_path: Path) -> list[_AudioChunk]:
        """按时间切分 16-bit 单声道 WAV；非 WAV 或短音频返回空（走整段转写）。"""
        if self.chunk_seconds <= 0:
            return []
        try:
            with wave.open(str(audio_path), "rb") as source:
                if source.getnchannels() != 1 or source.getsampwidth() != 2:
                    return []
                rate = source.getframerate()
                total_frames = source.getnframes()
                if rate <= 0 or total_frames <= 0:
                    return []
                duration_ms = int(total_frames * 1000 / rate)
                if duration_ms <= self.chunk_seconds * 1500:
                    return []
                chunk_ms = self.chunk_seconds * 1000
                overlap_ms = int(self.chunk_overlap_seconds * 1000)
                outdir = audio_path.parent / f"{audio_path.stem}.asr-chunks"
                shutil.rmtree(outdir, ignore_errors=True)
                outdir.mkdir(parents=True, exist_ok=True)

                chunks: list[_AudioChunk] = []
                start_ms = 0
                index = 0
                while start_ms < duration_ms:
                    end_ms = min(start_ms + chunk_ms, duration_ms)
                    # 两侧各留一点上下文，避免切在词中间；合并时按名义窗口去重。
                    pad_start = max(0, start_ms - overlap_ms)
                    pad_end = min(duration_ms, end_ms + overlap_ms)
                    begin_frame = int(pad_start * rate / 1000)
                    finish_frame = int(pad_end * rate / 1000)
                    source.setpos(begin_frame)
                    data = source.readframes(finish_frame - begin_frame)
                    path = outdir / f"part{index:03d}.wav"
                    with wave.open(str(path), "wb") as target:
                        target.setnchannels(1)
                        target.setsampwidth(2)
                        target.setframerate(rate)
                        target.writeframes(data)
                    chunks.append(
                        _AudioChunk(
                            path=path,
                            offset_ms=pad_start,
                            start_ms=start_ms,
                            end_ms=end_ms,
                        )
                    )
                    start_ms = end_ms
                    index += 1
                return chunks
        except (wave.Error, OSError, EOFError) as exc:
            logger.warning("asr_slice_failed path=%s: %s", audio_path, exc)
            return []

    @staticmethod
    def _merge_chunk_cues(
        results: list[tuple[_AudioChunk, list[SubtitleCue]]],
    ) -> list[SubtitleCue]:
        merged: list[SubtitleCue] = []
        for chunk, cues in results:
            for cue in cues:
                start_ms = cue.start_ms + chunk.offset_ms
                end_ms = cue.end_ms + chunk.offset_ms
                # 只保留落在本片名义窗口内的 cue，重叠区由相邻片负责。
                if start_ms < chunk.start_ms or start_ms >= chunk.end_ms:
                    continue
                merged.append(SubtitleCue(start_ms, max(end_ms, start_ms + 1), cue.text))
        merged.sort(key=lambda item: item.start_ms)
        return dedupe_cues(merged)

    async def _transcribe_chunked(
        self, audio_path: Path, language: str | None
    ) -> list[SubtitleCue] | None:
        chunks = await asyncio.to_thread(self._slice_wav, audio_path)
        if not chunks:
            return None
        logger.info(
            "asr_chunked chunks=%s concurrency=%s chunk_seconds=%s",
            len(chunks),
            self.concurrency,
            self.chunk_seconds,
        )

        async def run(chunk: _AudioChunk) -> tuple[_AudioChunk, list[SubtitleCue]]:
            async with self._semaphore:
                cues = await asyncio.to_thread(
                    self._transcribe_sync, chunk.path, language
                )
            return chunk, cues

        try:
            results = await asyncio.gather(*(run(chunk) for chunk in chunks))
        except Exception as exc:
            logger.warning("chunked_asr_failed chunks=%s: %s", len(chunks), exc)
            return None
        finally:
            shutil.rmtree(chunks[0].path.parent, ignore_errors=True)
        return self._merge_chunk_cues(results)

    async def transcribe(self, audio_path: Path, language: str | None) -> list[SubtitleCue]:
        try:
            if self.chunk_seconds > 0 and self.concurrency > 1:
                chunked = await self._transcribe_chunked(audio_path, language)
                if chunked:
                    return chunked
            async with self._semaphore:
                return await asyncio.to_thread(
                    self._transcribe_sync, audio_path, language
                )
        except ASRUnavailableError:
            raise
        except Exception as exc:
            raise ASRUnavailableError(f"语音转写失败：{exc}") from exc


def build_asr(
    settings: Settings,
    *,
    model: str | None = None,
    beam_size: int | None = None,
    word_timestamps: bool | None = None,
    concurrency: int = 1,
    batch_size: int = 1,
    chunk_seconds: int | None = None,
    chunk_overlap_seconds: float | None = None,
) -> ASRProvider | None:
    if settings.asr_provider == "faster_whisper":
        return FasterWhisperProvider(
            model=model or settings.asr_model,
            device=settings.asr_device,
            compute_type=settings.asr_compute_type,
            beam_size=settings.asr_beam_size if beam_size is None else beam_size,
            vad=settings.asr_vad,
            word_timestamps=settings.asr_word_timestamps if word_timestamps is None else word_timestamps,
            initial_prompt=settings.asr_initial_prompt,
            hotwords=settings.asr_hotwords,
            condition_on_previous_text=settings.asr_condition_on_previous_text,
            vad_min_silence_ms=settings.asr_vad_min_silence_ms,
            vad_speech_pad_ms=settings.asr_vad_speech_pad_ms,
            concurrency=concurrency,
            batch_size=batch_size,
            chunk_seconds=(
                settings.asr_chunk_seconds
                if chunk_seconds is None
                else chunk_seconds
            ),
            chunk_overlap_seconds=(
                settings.asr_chunk_overlap_seconds
                if chunk_overlap_seconds is None
                else chunk_overlap_seconds
            ),
        )
    if settings.asr_provider in {"none", "disabled"}:
        return None
    raise ASRUnavailableError(f"暂不支持的 ASR_PROVIDER：{settings.asr_provider}")
