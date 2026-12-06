"""双源元数据路由的离线回归：不发起真实网络请求。"""

from __future__ import annotations

import pytest

from app.discovery.metadata import (
    RoutingMetadataClient,
    YouTubeMetadataClient,
    youtube_video_meta,
)
from app.discovery.models import SearchHit

YT_INFO = {
    "id": "dQw4w9WgXcQ",
    "title": "示例视频",
    "duration": 212.0,
    "uploader": "示例频道",
    "timestamp": 1700000000,
    "view_count": 123456,
    "like_count": 7890,
    "description": "示例简介",
    "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    "channel_id": "UC123",
    "categories": ["Education"],
}


def _yt_hit() -> SearchHit:
    return SearchHit(
        source="youtube",
        source_video_id="dQw4w9WgXcQ",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="",
    )


@pytest.mark.asyncio
async def test_youtube_metadata_fetch_maps_fields(monkeypatch):
    client = YouTubeMetadataClient()
    monkeypatch.setattr(client, "_extract", lambda _url: YT_INFO)
    hit = await client.fetch(_yt_hit())
    assert hit is not None
    assert hit.source == "youtube"
    assert hit.source_video_id == "dQw4w9WgXcQ"
    assert hit.title == "示例视频"
    assert hit.duration_ms == 212000
    assert hit.views == 123456
    assert hit.likes == 7890
    assert hit.published_at == 1700000000
    assert hit.metrics["youtube_api"] is True
    assert hit.metrics["channel_id"] == "UC123"


@pytest.mark.asyncio
async def test_youtube_metadata_fetch_keeps_search_fields_when_info_sparse(monkeypatch):
    client = YouTubeMetadataClient()
    monkeypatch.setattr(client, "_extract", lambda _url: {"id": "dQw4w9WgXcQ"})
    seed = _yt_hit()
    seed.title = "原搜索标题"
    seed.duration_ms = 60000
    seed.views = 42
    hit = await client.fetch(seed)
    assert hit is not None
    assert hit.title == "原搜索标题"
    assert hit.duration_ms == 60000
    assert hit.views == 42


@pytest.mark.asyncio
async def test_youtube_metadata_network_failure_returns_none(monkeypatch):
    client = YouTubeMetadataClient()

    def boom(_url: str) -> dict:
        raise OSError("network unreachable")

    monkeypatch.setattr(client, "_extract", boom)
    assert await client.fetch(_yt_hit()) is None


class _FakeBilibili:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch(self, hit: SearchHit) -> SearchHit:
        self.calls.append(hit.source)
        return hit

    async def fetch_video(self, video_id: str) -> dict:
        self.calls.append(video_id)
        return {"source": "bilibili", "source_video_id": video_id}


class _FakeYouTube:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch(self, hit: SearchHit) -> SearchHit:
        self.calls.append(hit.source)
        return hit

    async def fetch_video(self, video_id: str) -> dict:
        self.calls.append(video_id)
        return {"source": "youtube", "source_video_id": video_id}


@pytest.mark.asyncio
async def test_routing_dispatches_by_source_and_ignores_unknown():
    bili, yt = _FakeBilibili(), _FakeYouTube()
    router = RoutingMetadataClient(bilibili=bili, youtube=yt)  # type: ignore[arg-type]
    hits = [
        SearchHit(source="youtube", source_video_id="a", url="u"),
        SearchHit(source="bilibili", source_video_id="b", url="u"),
        SearchHit(source="vimeo", source_video_id="c", url="u"),
    ]
    out = await router.fetch_many(hits)
    assert [hit.source for hit in out] == ["youtube", "bilibili"]
    assert yt.calls == ["youtube"]
    assert bili.calls == ["bilibili"]


@pytest.mark.asyncio
async def test_fetch_video_routes_by_id_shape():
    bili, yt = _FakeBilibili(), _FakeYouTube()
    router = RoutingMetadataClient(bilibili=bili, youtube=yt)  # type: ignore[arg-type]
    assert (await router.fetch_video("BV1xx411c7mD"))["source"] == "bilibili"
    assert (await router.fetch_video("av170001"))["source"] == "bilibili"
    assert (await router.fetch_video("dQw4w9WgXcQ"))["source"] == "youtube"
    assert await router.fetch_video("not-an-id") is None
    assert yt.calls == ["dQw4w9WgXcQ"]
    assert bili.calls == ["BV1xx411c7mD", "av170001"]


def test_youtube_video_meta_shape_matches_bilibili():
    meta = youtube_video_meta(YT_INFO)
    assert meta["source"] == "youtube"
    assert meta["source_video_id"] == "dQw4w9WgXcQ"
    assert meta["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert meta["duration_ms"] == 212000
    assert meta["views"] == 123456
    assert meta["cover"] == YT_INFO["thumbnail"]
    for key in ("aid", "owner_mid", "coins", "favorites", "danmaku", "reply", "share", "pages"):
        assert meta[key] is None
