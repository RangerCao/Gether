"""ASR 长音频分片：切片、时间偏移与边界去重。"""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from app.ingest.asr import FasterWhisperProvider, _AudioChunk
from app.ingest.subtitles import SubtitleCue


def _write_wav(path: Path, seconds: float, rate: int = 16000) -> None:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(b"\x00\x00" * frames)


def _provider(concurrency: int = 2, chunk_seconds: int = 1) -> FasterWhisperProvider:
    return FasterWhisperProvider(
        model="tiny",
        device="cpu",
        compute_type="int8",
        concurrency=concurrency,
        batch_size=1,
        chunk_seconds=chunk_seconds,
        chunk_overlap_seconds=0.2,
    )


def test_slice_wav_covers_whole_audio_with_overlap(tmp_path: Path):
    audio = tmp_path / "audio.wav"
    _write_wav(audio, seconds=5)
    chunks = _provider()._slice_wav(audio)

    assert len(chunks) == 5
    assert chunks[0].offset_ms == 0
    assert chunks[0].start_ms == 0
    assert chunks[0].end_ms == 1000
    # 第二片起始回退 200ms 作为上下文
    assert chunks[1].offset_ms == 800
    assert chunks[1].start_ms == 1000
    assert chunks[-1].end_ms == 5000

    with wave.open(str(chunks[0].path), "rb") as sliced:
        assert sliced.getnchannels() == 1
        assert sliced.getsampwidth() == 2
        assert sliced.getframerate() == 16000
        # 1000ms + 200ms 右重叠
        assert sliced.getnframes() == 19200


def test_slice_wav_skips_short_audio(tmp_path: Path):
    audio = tmp_path / "short.wav"
    _write_wav(audio, seconds=1)
    assert _provider()._slice_wav(audio) == []


def test_slice_wav_skips_non_wav(tmp_path: Path):
    audio = tmp_path / "audio.m4s"
    audio.write_bytes(b"not a wav")
    assert _provider()._slice_wav(audio) == []


def test_merge_chunk_cues_drops_overlap_duplicates():
    first = _AudioChunk(path=Path("a.wav"), offset_ms=0, start_ms=0, end_ms=1000)
    second = _AudioChunk(path=Path("b.wav"), offset_ms=800, start_ms=1000, end_ms=2000)
    results = [
        (
            first,
            [
                SubtitleCue(100, 300, "开场"),
                SubtitleCue(900, 1100, "边界前"),
            ],
        ),
        (
            second,
            [
                # 相对 150ms + 偏移 800ms = 950ms，落在上一片窗口，丢弃
                SubtitleCue(150, 350, "重复的边界"),
                SubtitleCue(1100, 1300, "第二段"),
            ],
        ),
    ]
    merged = FasterWhisperProvider._merge_chunk_cues(results)
    assert [cue.start_ms for cue in merged] == [100, 900, 1900]
    assert [cue.text for cue in merged] == ["开场", "边界前", "第二段"]


@pytest.mark.asyncio
async def test_transcribe_falls_back_without_chunks(tmp_path: Path, monkeypatch):
    provider = _provider(chunk_seconds=0)
    called = {"n": 0}

    async def fake_to_thread(func, *args):
        called["n"] += 1
        return [SubtitleCue(0, 1000, "整段")]

    monkeypatch.setattr("asyncio.to_thread", fake_to_thread)
    cues = await provider.transcribe(tmp_path / "audio.wav", "zh")
    assert called["n"] == 1
    assert cues[0].text == "整段"
