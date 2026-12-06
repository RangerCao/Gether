#!/usr/bin/env python3
# ruff: noqa: BLE001
# 理由：网络冒烟脚本必须把任意异常统一记为 FAIL，不做异常分类；逐行 noqa 反而掩盖意图。
"""YouTube 实机验收：分层验证真实网络链路，产出确定性 JSON。

用法：
    python scripts/verify_youtube.py                       # 代理默认 http://127.0.0.1:7897
    python scripts/verify_youtube.py --proxy http://host:port

覆盖四层：
    L0 网络       youtube.com 经代理可达
    L1 元数据     YouTubeMetadataClient.fetch / fetch_video 对 3 个真实视频
    L2 项目链路   SourceRegistry 四种 URL 归一化 + RoutingMetadataClient 按源分派
    L3 字幕       YtDlpDownloader.download_subtitles 真实落盘 en 字幕

产物 eval/results/youtube_smoke/verify.json 不含时间戳、耗时、播放量与代理地址，
网络正常时重复运行字节级一致；该产物不参与 eval_gate.py 的 strict 汇总。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/executor"))

DEFAULT_PROXY = "http://127.0.0.1:7897"
OUT_PATH = ROOT / "eval/results/youtube_smoke/verify.json"
WORK_DIR = ROOT / ".run/youtube_smoke"

METADATA_IDS = ("jNQXAC9IVRw", "aqz-KE-bpKQ", "dQw4w9WgXcQ")
SUBTITLE_ID = "dQw4w9WgXcQ"
PRIMARY_ID = "jNQXAC9IVRw"
URL_FORMS = (
    "https://www.youtube.com/watch?v=jNQXAC9IVRw",
    "https://youtu.be/jNQXAC9IVRw",
    "https://www.youtube.com/shorts/jNQXAC9IVRw",
    "https://www.youtube.com/live/jNQXAC9IVRw",
)

META_KEYS = (
    "source", "source_video_id", "url", "aid", "title", "duration_ms",
    "uploader", "owner_mid", "published_at", "views", "likes", "coins",
    "favorites", "danmaku", "reply", "share", "description", "cover", "pages",
)

NOT_COVERED = (
    "完整视频/音频下载与 ffmpeg 合并（本机无 ffmpeg）",
    "ASR / 关键帧 OCR",
    "研报生成与数据库端到端（需完整运行栈）",
    "YouTube 机器人校验与 cookies 登录态路径（本次未触发）",
    "直播流、超长视频分段与限速重试",
)


class _StubBilibili:
    """替身：确认 B站 hit 不会被误派给 yt-dlp，且不发起真实请求。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch(self, hit):
        self.calls.append(hit.source_video_id)
        return hit

    async def fetch_many(self, hits):
        return list(hits)

    async def fetch_video(self, video_id: str):
        return {"stub": video_id}

    async def aclose(self) -> None:
        return None


def _check(checks: list[dict], name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def check_network(checks: list[dict], proxy: str) -> None:
    import httpx

    try:
        with httpx.Client(proxy=proxy, trust_env=False, timeout=20, follow_redirects=True) as client:
            response = client.get("https://www.youtube.com")
        ok = response.status_code == 200
    except Exception:
        ok = False
    _check(checks, "L0.youtube_reachable", ok, "youtube.com via configured proxy returns HTTP 200")


async def check_metadata(checks: list[dict], proxy: str) -> None:
    from app.discovery.metadata import YouTubeMetadataClient
    from app.discovery.models import SearchHit

    client = YouTubeMetadataClient(proxy=proxy)
    for video_id in METADATA_IDS:
        hit = SearchHit(
            source="youtube",
            source_video_id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
        )
        try:
            got = await client.fetch(hit)
            ok = bool(
                got is not None
                and got.source == "youtube"
                and got.source_video_id == video_id
                and got.title
                and got.duration_ms
                and got.duration_ms > 0
                and got.uploader
                and got.views
                and got.metrics.get("youtube_api") is True
            )
        except Exception:
            ok = False
        _check(
            checks,
            f"L1.metadata[{video_id}]",
            ok,
            "yt-dlp extract_info -> SearchHit(title/duration/uploader/views/metrics)",
        )

    try:
        meta = await client.fetch_video(PRIMARY_ID)
        ok = bool(
            meta is not None
            and meta.get("source") == "youtube"
            and meta.get("source_video_id") == PRIMARY_ID
            and meta.get("title")
            and all(key in meta for key in META_KEYS)
        )
    except Exception:
        ok = False
    _check(
        checks,
        "L1.fetch_video_shape",
        ok,
        "youtube_video_meta 与 video_meta 同形状（19 个头部字段）",
    )
    await client.aclose()


async def check_project_chain(checks: list[dict], proxy: str) -> None:
    from app.core.config import Settings
    from app.discovery.metadata import RoutingMetadataClient, YouTubeMetadataClient
    from app.discovery.models import SearchHit
    from app.ingest.sources.registry import SourceRegistry

    settings = Settings(
        _env_file=None, llm_provider="mock", ytdlp_proxy=proxy, data_dir=str(WORK_DIR)
    )
    registry = SourceRegistry(settings)
    normalized = []
    for url in URL_FORMS:
        try:
            ref = await registry.normalize(url)
            normalized.append((url, ref))
        except Exception:
            normalized.append((url, None))
    ok = bool(normalized) and all(
        ref is not None
        and ref.source.value == "youtube"
        and ref.source_video_id == PRIMARY_ID
        and ref.url == f"https://www.youtube.com/watch?v={PRIMARY_ID}"
        for _, ref in normalized
    )
    _check(
        checks,
        "L2.url_forms",
        ok,
        "watch / youtu.be / shorts / live 四种链接统一归一化为 VideoRef",
    )

    bili = _StubBilibili()
    router = RoutingMetadataClient(bilibili=bili, youtube=YouTubeMetadataClient(proxy=proxy))
    hits = [
        SearchHit(source="youtube", source_video_id=PRIMARY_ID,
                   url=f"https://www.youtube.com/watch?v={PRIMARY_ID}"),
        SearchHit(source="bilibili", source_video_id="BV1xx411c7mD",
                   url="https://www.bilibili.com/video/BV1xx411c7mD"),
        SearchHit(source="unknown", source_video_id="unsupported",
                   url="https://example.com/watch?v=unsupported"),
    ]
    try:
        routed = await router.fetch_many(hits)
        ok = (
            len(routed) == 2
            and routed[0].source == "youtube"
            and bool(routed[0].title)
            and routed[1].source == "bilibili"
            and bili.calls == ["BV1xx411c7mD"]
        )
    except Exception:
        ok = False
    _check(
        checks,
        "L2.routing_fetch_many",
        ok,
        "YouTube hit 走真实 yt-dlp、B站 hit 走 B站 client、未知源忽略",
    )

    try:
        bili_meta = await router.fetch_video("BV1xx411c7mD")
        yt_meta = await router.fetch_video(PRIMARY_ID)
        ok = bool(
            bili_meta == {"stub": "BV1xx411c7mD"}
            and yt_meta is not None
            and yt_meta.get("source") == "youtube"
        )
    except Exception:
        ok = False
    _check(
        checks,
        "L2.routing_fetch_video",
        ok,
        "按 ID 形态分派：BV/av/纯数字 -> B站，11 位 ID -> yt-dlp",
    )
    await router.aclose()


async def check_subtitles(checks: list[dict], proxy: str) -> None:
    from app.core.config import Settings
    from app.ingest.downloader import YtDlpDownloader
    from app.ingest.sources.registry import SourceRegistry

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        _env_file=None, llm_provider="mock", ytdlp_proxy=proxy, data_dir=str(WORK_DIR)
    )
    registry = SourceRegistry(settings)
    downloader = YtDlpDownloader(settings)
    try:
        ref = await registry.normalize(f"https://www.youtube.com/watch?v={SUBTITLE_ID}")
        sub = await downloader.download_subtitles(ref, ["en"])
        ok = bool(
            sub is not None
            and sub.path.is_file()
            and sub.path.stat().st_size > 0
        )
    except Exception:
        ok = False
    _check(
        checks,
        "L3.subtitle_download",
        ok,
        "真实下载 en 字幕并落盘 VTT/SRT（无需 ffmpeg）",
    )
    shutil.rmtree(WORK_DIR, ignore_errors=True)


async def run(proxy: str) -> int:
    checks: list[dict] = []
    print(f"proxy: {'configured' if proxy else 'none'} | video ids: {', '.join(METADATA_IDS)}")
    print("L0 network")
    check_network(checks, proxy)
    print("L1 metadata")
    await check_metadata(checks, proxy)
    print("L2 project chain")
    await check_project_chain(checks, proxy)
    print("L3 subtitles")
    await check_subtitles(checks, proxy)

    passed = sum(1 for item in checks if item["ok"])
    failed = len(checks) - passed
    report = {
        "schema": 1,
        "scope": "youtube_real_network_smoke",
        "layers": ["L0 network", "L1 metadata", "L2 project chain", "L3 subtitles"],
        "video_ids": list(METADATA_IDS),
        "checks": checks,
        "passed": passed,
        "failed": failed,
        "not_covered": list(NOT_COVERED),
        "reproduce": "python scripts/verify_youtube.py --proxy <proxy-url>",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(f"\nresult: {passed} passed / {failed} failed -> {OUT_PATH.relative_to(ROOT)}")
    print(f"not covered: {len(NOT_COVERED)} items (see report)")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="YouTube 实机验收（分层、确定性产物）")
    parser.add_argument(
        "--proxy",
        default=os.environ.get("YTDLP_PROXY") or DEFAULT_PROXY,
        help="HTTP 代理地址，默认取 YTDLP_PROXY 环境变量或 http://127.0.0.1:7897",
    )
    args = parser.parse_args()
    return asyncio.run(run(args.proxy))


if __name__ == "__main__":
    raise SystemExit(main())
