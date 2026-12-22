"""Instagram/Facebook media sync (images, videos, Reels) & WhatsApp delivery helpers."""

import logging
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.whatsapp import WhatsAppClient

from app.models import SocialAccount, SocialMediaAsset

logger = logging.getLogger(__name__)
GRAPH_BASE = "https://graph.facebook.com"
WHATSAPP_VIDEO_LIMIT_BYTES = 16 * 1024 * 1024  # 16 MB


async def sync_social_account(
    session: Session,
    account: SocialAccount,
    storage=None,
    api_version: str = "v21.0",
    mirror_media: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch images, videos, and Reels from an Instagram Business or Facebook Page account."""
    if not account.access_token:
        return {"synced": 0, "error": "Account has no access token configured"}

    owns_client = http_client is None
    client = httpx.AsyncClient(timeout=30.0) if owns_client else http_client
    items: list[dict[str, Any]] = []
    try:
        if account.platform == "instagram":
            resp = await client.get(
                f"{GRAPH_BASE}/{api_version}/{account.external_id}/media",
                params={
                    "fields": "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp",
                    "limit": 50,
                    "access_token": account.access_token,
                },
            )
            resp.raise_for_status()
            for raw in resp.json().get("data", []):
                mtype = _normalize_ig_type(raw.get("media_type"), raw.get("media_product_type"))
                items.append(
                    {
                        "external_media_id": str(raw.get("id")),
                        "media_type": mtype,
                        "title": (raw.get("caption") or f"IG {mtype}")[:255],
                        "caption": raw.get("caption"),
                        "source_url": raw.get("media_url"),
                        "thumbnail_url": raw.get("thumbnail_url") or (raw.get("media_url") if mtype == "image" else None),
                        "permalink": raw.get("permalink"),
                    }
                )
        elif account.platform == "facebook":
            # Fetch photos/posts and videos (including Reels)
            resp_v = await client.get(
                f"{GRAPH_BASE}/{api_version}/{account.external_id}/videos",
                params={
                    "fields": "id,title,description,source,picture,permalink_url,length",
                    "limit": 25,
                    "access_token": account.access_token,
                },
            )
            if resp_v.status_code < 400:
                for raw in resp_v.json().get("data", []):
                    permalink = raw.get("permalink_url") or ""
                    if permalink and permalink.startswith("/"):
                        permalink = f"https://www.facebook.com{permalink}"
                    items.append(
                        {
                            "external_media_id": f"vid_{raw.get('id')}",
                            "media_type": "reel" if "reel" in permalink.lower() else "video",
                            "title": (raw.get("title") or raw.get("description") or "Facebook video")[:255],
                            "caption": raw.get("description"),
                            "source_url": raw.get("source"),
                            "thumbnail_url": raw.get("picture"),
                            "permalink": permalink or None,
                            "duration_sec": int(raw["length"]) if raw.get("length") else None,
                        }
                    )
            resp_p = await client.get(
                f"{GRAPH_BASE}/{api_version}/{account.external_id}/photos",
                params={
                    "type": "uploaded",
                    "fields": "id,name,images,link",
                    "limit": 25,
                    "access_token": account.access_token,
                },
            )
            if resp_p.status_code < 400:
                for raw in resp_p.json().get("data", []):
                    images = raw.get("images") or []
                    src = images[0].get("source") if images else None
                    items.append(
                        {
                            "external_media_id": f"img_{raw.get('id')}",
                            "media_type": "image",
                            "title": (raw.get("name") or "Facebook photo")[:255],
                            "caption": raw.get("name"),
                            "source_url": src,
                            "thumbnail_url": src,
                            "permalink": raw.get("link"),
                        }
                    )
        else:
            return {"synced": 0, "error": f"Sync not supported for platform: {account.platform}"}

        synced = 0
        for item in items:
            ext_id = item["external_media_id"]
            existing = session.execute(
                select(SocialMediaAsset).where(
                    SocialMediaAsset.platform == account.platform,
                    SocialMediaAsset.external_media_id == ext_id,
                )
            ).scalar_one_or_none()
            mirrored_url = None
            size_bytes = None
            if mirror_media and storage is not None and item.get("source_url"):
                mirrored_url, size_bytes = await _mirror_asset_to_storage(
                    client, storage, item["source_url"], item["media_type"], ext_id
                )
            if existing is None:
                session.add(
                    SocialMediaAsset(
                        social_account_id=account.id,
                        platform=account.platform,
                        external_media_id=ext_id,
                        media_type=item["media_type"],
                        title=item.get("title"),
                        caption=item.get("caption"),
                        source_url=item.get("source_url"),
                        mirrored_url=mirrored_url,
                        thumbnail_url=item.get("thumbnail_url"),
                        permalink=item.get("permalink"),
                        duration_sec=item.get("duration_sec"),
                        size_bytes=size_bytes,
                    )
                )
            else:
                existing.source_url = item.get("source_url") or existing.source_url
                existing.thumbnail_url = item.get("thumbnail_url") or existing.thumbnail_url
                existing.permalink = item.get("permalink") or existing.permalink
                existing.caption = item.get("caption") or existing.caption
                if mirrored_url:
                    existing.mirrored_url = mirrored_url
                    existing.size_bytes = size_bytes
            synced += 1

        account.last_synced_at = datetime.now(UTC)
        account.status = "connected"
        session.commit()
        return {"synced": synced, "platform": account.platform}
    except Exception as exc:
        logger.exception("Social sync failed account_id=%s", account.id)
        account.status = "error"
        session.commit()
        return {"synced": 0, "error": type(exc).__name__}
    finally:
        if owns_client and client is not None:
            await client.aclose()


def _normalize_ig_type(media_type: str | None, product_type: str | None) -> str:
    mt = (media_type or "").upper()
    pt = (product_type or "").upper()
    if pt == "REELS":
        return "reel"
    if mt == "VIDEO":
        return "video"
    if mt == "CAROUSEL_ALBUM":
        return "carousel"
    return "image"


async def _mirror_asset_to_storage(
    client: httpx.AsyncClient, storage, source_url: str, media_type: str, ext_id: str
) -> tuple[str | None, int | None]:
    """Download media from expiring Meta CDN and persist to durable storage (R2/local)."""
    try:
        resp = await client.get(source_url, follow_redirects=True)
        resp.raise_for_status()
        data = resp.content
        ext = ".mp4" if media_type in ("video", "reel") else ".jpg"
        content_type = "video/mp4" if ext == ".mp4" else "image/jpeg"
        if ext == ".mp4" and len(data) > WHATSAPP_VIDEO_LIMIT_BYTES:
            compressed = transcode_video_for_whatsapp(data)
            if compressed is not None:
                data = compressed
        key = f"social/{ext_id}{ext}"
        url = storage.upload(data, key, content_type)
        return url, len(data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed mirroring social asset %s: %s", ext_id, exc)
        return None, None


def transcode_video_for_whatsapp(data: bytes) -> bytes | None:
    """Compress video with ffmpeg when installed so direct WhatsApp sends stay <= 16 MB."""
    if not shutil.which("ffmpeg"):
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.mp4"
            dst = Path(tmp) / "out.mp4"
            src.write_bytes(data)
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(src),
                "-vcodec",
                "libx264",
                "-crf",
                "30",
                "-preset",
                "veryfast",
                "-acodec",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(dst),
            ]
            subprocess.run(cmd, check=True, capture_output=True, timeout=90)
            out = dst.read_bytes()
            return out if len(out) <= WHATSAPP_VIDEO_LIMIT_BYTES else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("ffmpeg transcode skipped: %s", exc)
        return None


def send_asset_to_whatsapp(
    client: WhatsAppClient, to: str, asset: SocialMediaAsset, caption: str | None = None
) -> dict[str, Any]:
    """Send image, video, or social media Reel to a WhatsApp user (with permalink fallback)."""
    text_caption = caption or asset.title or asset.caption or ""
    url = asset.mirrored_url or asset.source_url or ""
    mtype = (asset.media_type or "image").lower()

    if mtype in ("video", "reel"):
        too_large = bool(asset.size_bytes and asset.size_bytes > WHATSAPP_VIDEO_LIMIT_BYTES)
        if url.startswith(("http://", "https://")) and not too_large:
            res = client.send_video(to, url, caption=text_caption or None)
            return {"mode": "direct_video", "response": res}
        # Fallback when video exceeds 16 MB or only permalink is available
        link = asset.permalink or url
        body = f"{text_caption}\n\nWatch Reel/Video: {link}".strip() if link else text_caption
        if asset.thumbnail_url and asset.thumbnail_url.startswith(("http://", "https://")):
            res = client.send_image(to, asset.thumbnail_url, caption=body)
            return {"mode": "thumbnail_permalink_fallback", "response": res}
        res = client.send_text(to, body, preview_url=True)
        return {"mode": "permalink_fallback", "response": res}

    if mtype == "document" and url.startswith(("http://", "https://")):
        res = client.send_document(to, url, filename=asset.title or "brochure.pdf", caption=text_caption or None)
        return {"mode": "document", "response": res}

    if url.startswith(("http://", "https://")):
        res = client.send_image(to, url, caption=text_caption or None)
        return {"mode": "image", "response": res}

    fallback_text = f"{text_caption}\n{asset.permalink or url}".strip()
    res = client.send_text(to, fallback_text, preview_url=True)
    return {"mode": "text_fallback", "response": res}
