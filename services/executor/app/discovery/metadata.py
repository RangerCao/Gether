"""视频元数据补全：B站走 view API，YouTube 走 yt-dlp，按来源统一分派。"""

from __future__ import annotations

import asyncio
import re
from http.cookiejar import MozillaCookieJar
from pathlib import Path

import httpx

from app.discovery.models import SearchHit
from app.ingest.sources.youtube import VIDEO_ID_RE

VIEW_API = "https://api.bilibili.com/x/web-interface/view"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"


def load_netscape_cookies(path: str | None) -> dict[str, str]:
    if not path or not Path(path).is_file():
        return {}
    jar = MozillaCookieJar(path)
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception:
        return {}
    return {cookie.name: cookie.value for cookie in jar}


class BilibiliMetadataClient:
    def __init__(self, *, cookies_file: str | None = None, concurrency: int = 4) -> None:
        self.cookies = load_netscape_cookies(cookies_file)
        self.semaphore = asyncio.Semaphore(concurrency)
        self.client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
            cookies=self.cookies,
            timeout=httpx.Timeout(20.0),
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def fetch_many(self, hits: list[SearchHit]) -> list[SearchHit]:
        results = await asyncio.gather(*(self.fetch(hit) for hit in hits), return_exceptions=True)
        return [item for item in results if isinstance(item, SearchHit)]

    async def fetch_video(self, video_id: str) -> dict | None:
        """按 BV / av 号取单个视频的完整元数据（单视频研报头部用）。"""
        params: dict[str, str] = {}
        lowered = video_id.strip().lower()
        if lowered.startswith("bv"):
            params["bvid"] = video_id.strip()
        elif lowered.startswith("av"):
            params["aid"] = video_id.strip()[2:]
        elif video_id.strip().isdigit():
            params["aid"] = video_id.strip()
        else:
            return None
        async with self.semaphore:
            try:
                response = await self.client.get(VIEW_API, params=params)
                payload = response.json()
            except Exception:
                return None
        if payload.get("code") != 0:
            return None
        return video_meta(payload.get("data") or {})

    async def fetch(self, hit: SearchHit) -> SearchHit | None:
        aid = _aid_from(hit.source_video_id, hit.url)
        if not aid:
            return None
        async with self.semaphore:
            try:
                response = await self.client.get(VIEW_API, params={"aid": aid})
                payload = response.json()
            except Exception:
                return None
        if payload.get("code") != 0:
            return None
        data = payload.get("data") or {}
        stat = data.get("stat") or {}
        owner = data.get("owner") or {}
        bvid = data.get("bvid") or hit.source_video_id
        return SearchHit(
            source="bilibili",
            source_video_id=bvid,
            url=f"https://www.bilibili.com/video/{bvid}",
            title=data.get("title") or hit.title,
            duration_ms=int(data.get("duration", 0) * 1000) if data.get("duration") else None,
            uploader=owner.get("name"),
            published_at=data.get("pubdate"),
            views=int(stat.get("view") or 0),
            likes=int(stat.get("like") or 0),
            coins=int(stat.get("coin") or 0),
            favorites=int(stat.get("favorite") or 0),
            description=data.get("desc") or "",
            metrics={
                "aid": data.get("aid"),
                "bvid": bvid,
                "danmaku": stat.get("danmaku"),
                "reply": stat.get("reply"),
                "share": stat.get("share"),
                "owner_mid": owner.get("mid"),
            },
        )


def video_meta(data: dict) -> dict:
    """把 B 站 view 接口的 data 归一化为研报头部字段。"""
    stat = data.get("stat") or {}
    owner = data.get("owner") or {}
    bvid = data.get("bvid") or ""
    return {
        "source": "bilibili",
        "source_video_id": bvid,
        "url": f"https://www.bilibili.com/video/{bvid}" if bvid else "",
        "aid": data.get("aid"),
        "title": data.get("title") or "",
        "duration_ms": int(data.get("duration") or 0) * 1000 or None,
        "uploader": owner.get("name"),
        "owner_mid": owner.get("mid"),
        "published_at": data.get("pubdate"),
        "views": int(stat.get("view") or 0),
        "likes": int(stat.get("like") or 0),
        "coins": int(stat.get("coin") or 0),
        "favorites": int(stat.get("favorite") or 0),
        "danmaku": stat.get("danmaku"),
        "reply": stat.get("reply"),
        "share": stat.get("share"),
        "description": data.get("desc") or "",
        "cover": data.get("pic") or None,
        "pages": len(data.get("pages") or []) or None,
    }


def _aid_from(video_id: str, url: str) -> str | None:
    if video_id.lower().startswith("av"):
        return video_id[2:]
    if video_id.isdigit():
        return video_id
    match = re.search(r"/video/av(\d+)", url)
    return match.group(1) if match else None

class YouTubeMetadataClient:
    """用 yt-dlp 补全 YouTube 元数据；网络不可达时返回 None，不阻断 Discovery。"""

    def __init__(
        self,
        *,
        cookies_file: str | None = None,
        proxy: str | None = None,
        concurrency: int = 4,
    ) -> None:
        self.cookies_file = cookies_file
        self.proxy = proxy
        self.semaphore = asyncio.Semaphore(concurrency)

    async def aclose(self) -> None:
        return None

    def _extract(self, url: str) -> dict | None:
        from yt_dlp import YoutubeDL

        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": 30,
        }
        if self.cookies_file and Path(self.cookies_file).is_file():
            opts["cookiefile"] = self.cookies_file
        if self.proxy:
            opts["proxy"] = self.proxy
        with YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)

    async def fetch(self, hit: SearchHit) -> SearchHit | None:
        async with self.semaphore:
            try:
                info = await asyncio.to_thread(self._extract, hit.url)
            except Exception:
                return None
        if not info:
            return None
        video_id = str(info.get("id") or hit.source_video_id)
        return SearchHit(
            source="youtube",
            source_video_id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=str(info.get("title") or hit.title or ""),
            duration_ms=int(info["duration"] * 1000) if info.get("duration") else hit.duration_ms,
            uploader=info.get("uploader") or info.get("channel") or hit.uploader,
            published_at=int(info["timestamp"]) if info.get("timestamp") else hit.published_at,
            views=int(info["view_count"]) if info.get("view_count") is not None else hit.views,
            likes=int(info["like_count"]) if info.get("like_count") is not None else hit.likes,
            description=str(info.get("description") or hit.description or ""),
            metrics={
                "youtube_api": True,
                "channel_id": info.get("channel_id"),
                "categories": info.get("categories") or [],
            },
        )

    async def fetch_many(self, hits: list[SearchHit]) -> list[SearchHit]:
        results = await asyncio.gather(*(self.fetch(hit) for hit in hits), return_exceptions=True)
        return [item for item in results if isinstance(item, SearchHit)]

    async def fetch_video(self, video_id: str) -> dict | None:
        if not VIDEO_ID_RE.match(video_id or ""):
            return None
        async with self.semaphore:
            try:
                info = await asyncio.to_thread(
                    self._extract, f"https://www.youtube.com/watch?v={video_id}"
                )
            except Exception:
                return None
        return youtube_video_meta(info) if info else None


class RoutingMetadataClient:
    """按 SearchHit.source 分派，保持 DiscoveryService 的调用契约不变。"""

    def __init__(
        self,
        *,
        bilibili: BilibiliMetadataClient,
        youtube: YouTubeMetadataClient,
    ) -> None:
        self.bilibili = bilibili
        self.youtube = youtube

    async def aclose(self) -> None:
        await self.bilibili.aclose()
        await self.youtube.aclose()

    async def fetch(self, hit: SearchHit) -> SearchHit | None:
        if hit.source == "youtube":
            return await self.youtube.fetch(hit)
        if hit.source == "bilibili":
            return await self.bilibili.fetch(hit)
        return None

    async def fetch_many(self, hits: list[SearchHit]) -> list[SearchHit]:
        results = await asyncio.gather(*(self.fetch(hit) for hit in hits), return_exceptions=True)
        return [item for item in results if isinstance(item, SearchHit)]

    async def fetch_video(self, video_id: str) -> dict | None:
        value = (video_id or "").strip()
        lowered = value.lower()
        if lowered.startswith(("bv", "av")) or value.isdigit():
            return await self.bilibili.fetch_video(value)
        if VIDEO_ID_RE.match(value):
            return await self.youtube.fetch_video(value)
        return None


def youtube_video_meta(info: dict) -> dict:
    """把 yt-dlp 的 info 归一化成与 video_meta 同形状的研报头部字段。"""
    video_id = str(info.get("id") or "")
    return {
        "source": "youtube",
        "source_video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "aid": None,
        "title": info.get("title") or "",
        "duration_ms": int(info["duration"] * 1000) if info.get("duration") else None,
        "uploader": info.get("uploader") or info.get("channel"),
        "owner_mid": None,
        "published_at": int(info["timestamp"]) if info.get("timestamp") else None,
        "views": int(info["view_count"]) if info.get("view_count") is not None else None,
        "likes": int(info["like_count"]) if info.get("like_count") is not None else None,
        "coins": None,
        "favorites": None,
        "danmaku": None,
        "reply": None,
        "share": None,
        "description": info.get("description") or "",
        "cover": info.get("thumbnail"),
        "pages": None,
    }
