import os
import time
import threading
import asyncio
import logging
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlsplit, urlunsplit
from telethon import Button
from telethon.errors import FloodWaitError
from telethon.tl.types import KeyboardButtonWebView

from .bot import (
    bot, _cancellable, terabox_queue, _safe_send, active_tasks,
)
from .helpers import format_size, format_duration, format_user_error
from firebase_db.cache import add_to_cache, search_in_cache
from .progress_callbacks import make_download_progress_cb, make_upload_progress_cb
from .thumbnails import prepare_video_preview

from terabox.public_api import TeraBoxError, CancelledError
from teraboxDL.public_api import download_terabox_file_experimental
from diskwalaDL.public_api import get_diskwala_info, extract_diskwala_id, DiskwalaError

log = logging.getLogger(__name__)

# Diskwala shares its own cache bucket / user mode.
DW_MODE = "dw"

# — Mini-app override —————————————————————————————————————————————————————————
# The Diskwala proxy is unreliable; when enabled, hand the link to the mini app
# instead of running the download pipeline.
DISKWALA_ENABLED = os.environ.get("DISKWALA_ENABLED", "false").strip().lower() in ("true", "1", "yes")
OVERRIDE_DISKWALA = os.environ.get("OVERRIDE_DISKWALA", "false").strip().lower() in ("true", "1", "yes")
MINI_APP_URL = os.environ.get("MINI_APP_URL", "").strip()

DISKWALA_UNAVAILABLE = "⚠️ Diskwala unavailable at this moment."
MINI_APP_NOTICE = (
    "🎬 **Diskwala Player**\n\n"
    "👇 Tap below to watch."
)
MINI_APP_UNAVAILABLE = (
    "⚠️ Diskwala downloads are temporarily unavailable and no player is configured. "
    "Please try again later."
)
MINI_APP_GROUP_NOTICE = (
    "🔐 **Open this player from the bot's private chat**\n\n"
    "Telegram does not provide secure Mini App authentication for this group URL. "
    "Open the bot privately, then send the same `/dw <link>` command there."
)


def _mini_app_link(diskwala_url: str) -> str:
    configured_url = urlsplit(MINI_APP_URL)
    if (
        configured_url.scheme != "https"
        or not configured_url.netloc
        or configured_url.username
        or configured_url.password
        or configured_url.fragment
    ):
        raise ValueError("MINI_APP_URL must be a public HTTPS URL")
    path = configured_url.path or "/"
    if not path.endswith("/"):
        path = f"{path}/"
    query = parse_qsl(configured_url.query, keep_blank_values=True)
    query.append(("url", diskwala_url))
    return urlunsplit((
        configured_url.scheme,
        configured_url.netloc,
        path,
        urlencode(query),
        "",
    ))


async def _send_mini_app_button(event, diskwala_url: str) -> None:
    try:
        if getattr(event, "is_private", False):
            target = _mini_app_link(diskwala_url)
            buttons = [[KeyboardButtonWebView(text="▶️ Watch Video", url=target)]]
            await _safe_send(event.respond, MINI_APP_NOTICE, buttons=buttons, reply_to=event.message.id)
            return

        bot_user = await bot.get_me()
        username = getattr(bot_user, "username", None)
        buttons = [[Button.url("Open Bot Privately", f"https://t.me/{username}")]] if username else None
        await _safe_send(event.respond, MINI_APP_GROUP_NOTICE, buttons=buttons)
    except Exception as exc:
        log.error(f"Could not send Diskwala mini-app button: {exc}")


# — Heart Function —————————————————————————————————————————————————————————————

#! ONLY PUBLIC API
async def process_diskwala(event, diskwala_url: str) -> None:
    """Submit a request to the fair, bounded scheduler."""
    if not DISKWALA_ENABLED:
        await _safe_send(event.respond, DISKWALA_UNAVAILABLE)
        return
    if OVERRIDE_DISKWALA:
        if not MINI_APP_URL:
            log.error("OVERRIDE_DISKWALA is on but MINI_APP_URL is unset.")
            await _safe_send(event.respond, MINI_APP_UNAVAILABLE)
            return
        await _send_mini_app_button(event, diskwala_url)
        return
    await terabox_queue.submit(_dw_helper, event, diskwala_url)


async def _dw_helper(event, diskwala_url: str) -> None:
    """Inner pipeline, runs under the concurrency semaphore."""
    chat_id = event.chat_id
    link_id = extract_diskwala_id(diskwala_url) or diskwala_url
    cache_source_url = (
        f"https://www.diskwala.com/app/{link_id}"
        if extract_diskwala_id(diskwala_url)
        else diskwala_url
    )
    user_mode = DW_MODE
    task_key = (chat_id, link_id)
    total_start = time.time()

    cancel_event = active_tasks.get(task_key)
    if cancel_event is None:
        cancel_event = threading.Event()
        active_tasks[task_key] = cancel_event
    elif cancel_event.is_set():
        active_tasks.pop(task_key, None)
        return

    cancel_btn = [[Button.inline("❌ Cancel", data=f"cancel:{link_id}")]]

    def _cleanup_files(*paths):
        """Remove temp/downloaded files from disk."""
        for p in paths:
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                    log.info(f"Cleaned up file: {p}")
                except Exception as e:
                    log.warning(f"Could not clean up {p}: {e}")

    status = await _safe_send(event.respond, "🔍 Checking local cache…", buttons=cancel_btn)
    cached = search_in_cache(cache_source_url, user_mode)
    using_cached_url = cached is not None
    should_update_cache = not using_cached_url

    def _fallback_filename(url: str) -> str:
        name = unquote(os.path.basename(urlparse(url).path)).strip()
        if "#" in name:
            name = name.rsplit("#", 1)[-1]
        return name if name and "." in name else "cached_video.mp4"

    if cached:
        download_url = cached["download_url"]
        filename = cached.get("filename") or _fallback_filename(download_url)
        file_size = int(cached.get("file_size") or 0)
        thumbnail_url = cached.get("thumbnail_url")
    else:
        await _safe_send(status.edit, "⏳ Fetching metadata…", buttons=cancel_btn)
        try:
            info = await asyncio.to_thread(get_diskwala_info, diskwala_url)
        except Exception as e:
            log.error(f"Diskwala metadata fetch failed for {link_id}: {e}")
            await _safe_send(status.edit, f"❌ {format_user_error(e, 'metadata')}")
            active_tasks.pop(task_key, None)
            return
        download_url = info["download_url"]
        filename = info["filename"]
        file_size = int(info.get("size") or 0)
        thumbnail_url = info.get("thumbnail_url")

    size_str = format_size(file_size) if file_size else "Unknown"
    loop = asyncio.get_running_loop()
    dl_start = time.time()

    async def _download_current_url():
        await _safe_send(
            status.edit,
            f"📦 **{filename}**\n📐 Size: **{size_str}**\n\n⬇️ Downloading… **0%**",
            buttons=cancel_btn,
        )
        callback = make_download_progress_cb(
            status, filename, size_str, loop, cancel_btn, safe_send=_safe_send, chat_id=chat_id
        )
        return await asyncio.to_thread(
            download_terabox_file_experimental,
            download_url,
            filename,
            cancel_event,
            callback,
        )

    try:
        filepath = await _download_current_url()
    except CancelledError:
        await _safe_send(status.edit, "🚫 Cancelled.")
        active_tasks.pop(task_key, None)
        return
    except Exception as first_error:
        if not using_cached_url:
            log.error("Download error for %s: %s", link_id, first_error)
            await _safe_send(status.edit, f"❌ {format_user_error(first_error)}")
            active_tasks.pop(task_key, None)
            return

        log.info("Cached URL failed for %s; refreshing provider metadata", link_id)
        await _safe_send(status.edit, "♻️ Cached link expired. Refreshing metadata…", buttons=cancel_btn)
        try:
            info = await asyncio.to_thread(get_diskwala_info, diskwala_url)
            download_url = info["download_url"]
            filename = info["filename"]
            file_size = int(info.get("size") or 0)
            thumbnail_url = info.get("thumbnail_url")
            size_str = format_size(file_size) if file_size else "Unknown"
            should_update_cache = True
            filepath = await _download_current_url()
        except CancelledError:
            await _safe_send(status.edit, "🚫 Cancelled.")
            active_tasks.pop(task_key, None)
            return
        except Exception as retry_error:
            log.error("Refreshed download failed for %s: %s", link_id, retry_error)
            await _safe_send(status.edit, f"❌ {format_user_error(retry_error)}")
            active_tasks.pop(task_key, None)
            return

    dl_time = time.time() - dl_start
    if should_update_cache:
        await asyncio.to_thread(
            add_to_cache, cache_source_url, download_url, user_mode, filename,
            os.path.getsize(filepath), thumbnail_url,
        )

    if cancel_event.is_set():
        _cleanup_files(filepath, os.path.splitext(filepath)[0] + ".ts")
        await _safe_send(status.edit, "🚫 Cancelled.")
        active_tasks.pop(task_key, None)
        return

    # Use actual file size on disk instead of the API-reported size
    size_str = format_size(os.path.getsize(filepath))
    await _safe_send(status.edit, f"📦 **{filename}**\n\n🖼 Preparing video preview…")
    try:
        preview = await prepare_video_preview(filepath, thumbnail_url)
    except Exception as exc:
        log.warning("Preview generation failed for %s: %s", link_id, exc)
        preview = None

    # Upload directly to the requesting user; no Telegram storage-group copy.
    def _build_caption(dl_t: float, up_t: float, total_t: float) -> str:
        return (
            f"📦 `{filename}`\n"
            f"📐 Size: **{size_str}**\n\n"
            f"⬇️ Download: **{format_duration(dl_t)}**\n"
            f"📤 Upload: **{format_duration(up_t)}**\n"
            f"⏱️ Total: **{format_duration(total_t)}**"
        )

    await _safe_send(
        status.edit,
        f"📦 **{filename}**\n📐 Size: **{size_str}**\n\n📤 Uploading… **0%**",
        buttons=cancel_btn,
    )
    progress_cb = make_upload_progress_cb(
        status, filename, size_str, loop, cancel_btn, safe_send=_safe_send, chat_id=chat_id
    )
    up_start = time.time()
    try:
        sent_video = await _cancellable(
            _safe_send(
                bot.send_file, chat_id, filepath,
                caption=f"📦 `{filename}`\n📐 Size: **{size_str}**",
                thumb=preview.thumbnail_path if preview else None,
                attributes=preview.attributes(filename) if preview else None,
                supports_streaming=True, reply_to=event.message.id,
                progress_callback=progress_cb,
                max_retries=1,
            ), cancel_event,
        )
        up_time = time.time() - up_start
        total_time = time.time() - total_start
        try:
            await _safe_send(sent_video.edit, _build_caption(dl_time, up_time, total_time))
        except Exception:
            pass
    except asyncio.CancelledError:
        log.info(f"Direct upload cancelled by user for {link_id}")
        _cleanup_files(filepath, os.path.splitext(filepath)[0] + ".ts")
        await _safe_send(status.edit, "🚫 Cancelled.")
        active_tasks.pop(task_key, None)
        return
    except FloodWaitError:
        _cleanup_files(filepath, os.path.splitext(filepath)[0] + ".ts")
        raise
    except Exception as e:
        log.error(f"Direct upload failed for {link_id}: {e}")
        _cleanup_files(filepath, os.path.splitext(filepath)[0] + ".ts")
        await _safe_send(status.edit, f"❌ {format_user_error(e, 'upload')}")
        active_tasks.pop(task_key, None)
        return
    finally:
        if preview:
            preview.cleanup()

    for f_path in (filepath, os.path.splitext(filepath)[0] + ".ts"):
        if os.path.exists(f_path):
            try:
                os.remove(f_path)
                log.info(f"Deleted local file: {f_path}")
            except Exception as e:
                log.warning(f"Could not delete local file {f_path}: {e}")

    try:
        await _safe_send(status.delete)
    except Exception:
        pass

    active_tasks.pop(task_key, None)
