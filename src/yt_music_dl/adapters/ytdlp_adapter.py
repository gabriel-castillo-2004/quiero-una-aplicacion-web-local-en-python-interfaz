"""yt-dlp downloader adapter and ffmpeg preflight checker."""

from __future__ import annotations

import copy
import logging
import re
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from yt_music_dl.models import (
    ALLOWED_AUDIO_FORMATS,
    DownloadManifest,
    DownloadRequest,
    ProgressSnapshot,
    TrackResult,
)
from yt_music_dl.validation import clean_track_title, normalize_youtube_url

FFMPEG_CONCURRENCY = 2

try:
    from yt_dlp.utils import match_filter_func as _ytdlp_match_filter_func
except (ImportError, AttributeError):  # pragma: no cover
    _ytdlp_match_filter_func = None

logger = logging.getLogger(__name__)

FFMPEG_CONCURRENCY = 2

_YT_SEARCH_MATCH_FILTER_EXPR = "!is_live & duration > 45 & duration < 14400"


def _build_yt_search_match_filter() -> Any:
    """Build yt-dlp match_filter skipping live streams and out-of-range durations."""
    if _ytdlp_match_filter_func is not None:
        return _ytdlp_match_filter_func(_YT_SEARCH_MATCH_FILTER_EXPR)
    return _YT_SEARCH_MATCH_FILTER_EXPR


class CancelledDownloadError(Exception):
    """Raised from progress_hooks when a job is cooperatively cancelled."""


class FatalDownloadError(RuntimeError):
    """Raised on unrecoverable network, ffmpeg, or permission errors."""


class StalledDownloadError(RuntimeError):
    """Raised when no real byte/ffmpeg heartbeat advance occurs within the watchdog window."""


def classify_error(msg: str | None) -> str:
    """Classify an error message into a canonical quarantine category."""
    lower = (msg or "").lower()
    if (
        "429" in lower
        or "too many requests" in lower
        or "rate limit" in lower
        or "throttl" in lower
    ):
        return "HTTP_429"
    if "stalled" in lower or "atascado" in lower or "heartbeat" in lower:
        return "STALLED_HEARTBEAT"
    if "ffmpeg" in lower or "ffprobe" in lower or "postprocess" in lower or "codec" in lower:
        return "FFMPEG_ERROR"
    return "UNAVAILABLE_VIDEO"


def compute_latency_state(
    *,
    phase_elapsed_s: float,
    heartbeat_idle_s: float,
    speed_bps: float | None = None,
) -> tuple[str, str]:
    """Return (latency_state, latency_label) for the traffic light indicator."""
    if heartbeat_idle_s > 20.0:
        return "STALLED", "Atascado · Reintentando"
    if (
        (12.0 <= phase_elapsed_s <= 35.0)
        or phase_elapsed_s > 35.0
        or (speed_bps is not None and 0.0 < speed_bps < 80.0 * 1024.0)
    ):
        return "SLOW", "Lento / Throttling"
    return "HEALTHY", "Normal"


_FATAL_ERROR_MARKERS = (
    "ffmpeg",
    "ffprobe",
    "permission denied",
    "read-only file system",
    "no space left",
    "unable to download webpage",
    "name or service not known",
    "temporary failure in name resolution",
    "connection refused",
    "timed out",
    "urlopen error",
)

_TRANSIENT_ERROR_MARKERS = (
    "429",
    "too many requests",
    "rate limit",
    "connection reset",
    "connection aborted",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "temporary failure",
    "http error 502",
    "http error 503",
    "http error 504",
    "broken pipe",
    "incomplete read",
    "network is unreachable",
)


_BOT_OR_403_MARKERS = (
    "403",
    "http error 403",
    "forbidden",
    "not a bot",
    "sign in to confirm",
)

_COOKIE_LOCK_MARKERS = (
    "cookie",
    "could not copy",
    "database is locked",
    "permission",
    "sqlite",
    "dpapi",
    "keyring",
    "brave",
)


def _is_cookie_lock_error(exc: Exception) -> bool:
    """Return True when yt-dlp failed to read browser cookies (e.g., Brave DB locked)."""
    if isinstance(exc, PermissionError):
        return True
    lower = str(exc).lower()
    return any(marker in lower for marker in _COOKIE_LOCK_MARKERS)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_YTDLP_ID_ERR_RE = re.compile(r"\[youtube(?:[:\w]+)?\]\s+([A-Za-z0-9_-]{6,}):\s*(.+)")


def _is_transient_error(msg: str) -> bool:
    """Return True when an error message indicates a transient network or rate-limit issue."""
    lower = msg.lower()
    return any(marker in lower for marker in _TRANSIENT_ERROR_MARKERS)


def _is_bot_or_403_error(msg: str) -> bool:
    """Return True when an error message indicates HTTP 403 or YouTube bot verification."""
    lower = msg.lower()
    return any(marker in lower for marker in _BOT_OR_403_MARKERS)


def _is_age_or_unavailable_error(msg: str) -> bool:
    """Return True when an error indicates age restriction, unavailable video, or extraction failure."""
    lower = (msg or "").lower()
    return (
        "sign in to confirm your age" in lower
        or "confirm your age" in lower
        or "video unavailable" in lower
        or "unavailable" in lower
        or "failed to extract media information" in lower
    )


def _is_extraction_or_format_error(msg: str) -> bool:
    """Return True when yt-dlp failed to extract media info or requested format."""
    lower = (msg or "").lower()
    return (
        "failed to extract media information" in lower
        or "requested format is not available" in lower
    )


_SEARCH_PARENS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_SEARCH_FEAT_RE = re.compile(r"\b(?:feat\.?|ft\.?|featuring)\b.*$", re.IGNORECASE)


def _clean_search_title(title: str) -> str:
    """Strip parenthetical/bracketed tags and feat. clauses for cleaner search queries."""
    raw = (title or "").strip()
    if not raw:
        return ""
    cleaned = _SEARCH_PARENS_RE.sub(" ", raw)
    cleaned = _SEARCH_FEAT_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -,").strip()
    return cleaned or raw


def _clean_ytdlp_error_line(raw: str) -> str:
    """Extract a concise, human-readable error line from yt-dlp/ffmpeg stderr output."""
    cleaned = _ANSI_RE.sub("", raw or "").strip()
    if cleaned.lower().startswith("error:"):
        cleaned = cleaned[6:].strip()
    match = _YTDLP_ID_ERR_RE.match(cleaned)
    if match:
        return match.group(2).strip()
    return cleaned


def _first_track_metadata(request: DownloadRequest) -> dict[str, Any]:
    """Return the first track_metadata dict from a DownloadRequest, or an empty dict."""
    metadata = getattr(request, "track_metadata", None)
    if metadata and isinstance(metadata[0], dict):
        return metadata[0]
    return {}


def _resolve_orig_index(request: DownloadRequest, idx: int) -> int:
    """Map a 1-based iteration position to the original selected playlist index."""
    if request.selected_tracks and idx - 1 < len(request.selected_tracks):
        return request.selected_tracks[idx - 1]
    return idx


def _resolve_captured_error(
    capture_logger: _YtdlpCaptureLogger,
    track_id: str | None,
    default: str,
) -> str:
    """Resolve the best available captured yt-dlp error message for a track."""
    return (
        capture_logger.get_error(track_id)
        or capture_logger.pop_next_error()
        or capture_logger.last_error
        or default
    )


def _pick_thumbnail_url(item: dict[str, Any]) -> str | None:
    """Extract the highest-resolution thumbnail URL from a yt-dlp info/entry dict."""
    thumbnail = item.get("thumbnail")
    if not thumbnail and isinstance(item.get("thumbnails"), list) and item["thumbnails"]:
        thumbnail = item["thumbnails"][-1].get("url")
    return str(thumbnail) if thumbnail else None


def _extract_release_date(item: dict[str, Any]) -> str | None:
    """Extract a release/upload date or year string from a yt-dlp metadata dict."""
    raw = item.get("release_date") or item.get("upload_date") or item.get("release_year")
    return str(raw) if raw else None


class _YtdlpCaptureLogger:
    """yt-dlp logger that captures stderr error lines per video ID and sequentially."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.errors_by_id: dict[str, str] = {}
        self.last_error: str | None = None
        self._consume_idx: int = 0

    def reset(self) -> None:
        self.errors.clear()
        self.errors_by_id.clear()
        self.last_error = None
        self._consume_idx = 0

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        text = str(msg or "").strip()
        if not text:
            return
        lower = text.lower()
        if _is_bot_or_403_error(lower) or "unavailable" in lower or "ffmpeg" in lower:
            clean = _clean_ytdlp_error_line(text)
            if clean:
                self.last_error = clean

    def error(self, msg: str) -> None:
        raw = _ANSI_RE.sub("", str(msg or "")).strip()
        if not raw:
            return
        match = _YTDLP_ID_ERR_RE.search(raw)
        clean = _clean_ytdlp_error_line(raw)
        if not clean:
            return
        if match:
            self.errors_by_id[match.group(1)] = clean
        self.errors.append(clean)
        self.last_error = clean

    def get_error(self, track_id: str | None) -> str | None:
        if track_id and track_id in self.errors_by_id:
            return self.errors_by_id[track_id]
        return None

    def pop_next_error(self) -> str | None:
        if self._consume_idx < len(self.errors):
            val = self.errors[self._consume_idx]
            self._consume_idx += 1
            return val
        return None

    def has_bot_or_403_error(self) -> bool:
        if self.last_error and _is_bot_or_403_error(self.last_error):
            return True
        return any(_is_bot_or_403_error(err) for err in self.errors)


def _check_ytdlp_status() -> dict[str, Any]:
    """Check whether yt-dlp is importable and in PATH, returning its version."""
    ytdlp_path = shutil.which("yt-dlp")
    try:
        import yt_dlp

        version = getattr(getattr(yt_dlp, "version", None), "__version__", None)
        return {
            "available": True,
            "version": str(version) if version else None,
            "path": ytdlp_path,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "version": None,
            "path": ytdlp_path,
            "error": str(exc),
        }


class SystemPreflightAdapter:
    """Checks availability of ffmpeg, ffprobe, and yt-dlp."""

    def check_ffmpeg(self) -> dict[str, Any]:
        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        return {
            "available": bool(ffmpeg_path and ffprobe_path),
            "ffmpeg": bool(ffmpeg_path),
            "ffprobe": bool(ffprobe_path),
            "ffmpeg_path": ffmpeg_path,
            "ffprobe_path": ffprobe_path,
        }

    def check_ytdlp(self) -> dict[str, Any]:
        """Check availability and version of yt-dlp."""
        return _check_ytdlp_status()


def _default_ydl_factory(opts: dict[str, Any]) -> Any:
    import yt_dlp

    return yt_dlp.YoutubeDL(opts)


def resolve_cookies_file(explicit_path: str | Path | None = None) -> str | None:
    """Resolve an explicit or auto-detected Netscape cookies.txt file path."""
    if explicit_path is not None and str(explicit_path).strip():
        candidate = Path(str(explicit_path).strip()).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        logger.warning("No se encontró el archivo de cookies especificado: %s", candidate)
        return None

    defaults = (
        Path.cwd() / "cookies.txt",
        Path(r"C:\Users\Angel laptopJaz\cookies.txt"),
        Path.home() / "cookies.txt",
    )
    for candidate in defaults:
        try:
            if candidate.is_file():
                return str(candidate.resolve())
        except OSError:
            continue
    return None


def _build_outtmpl(staging_dir: Path, is_playlist: bool) -> str:
    """Build the yt-dlp output template for single tracks or playlists."""
    if is_playlist:
        return str(
            staging_dir / "%(playlist_title)s" / "%(playlist_index&{:02d} - |)s%(title)s.%(ext)s"
        )
    return str(staging_dir / "Sencillos" / "%(title)s.%(ext)s")


def _build_postprocessors(audio_format: str, quality: str) -> list[dict[str, Any]]:
    """Build the ordered yt-dlp postprocessor chain for audio and cover art."""
    if audio_format == "m4a" and quality == "best":
        preferred_quality = "0"
    elif quality in {"320", "192", "best"}:
        preferred_quality = "0" if quality == "best" else quality
    else:
        preferred_quality = "192"

    postprocessors: list[dict[str, Any]] = []
    if audio_format in {"mp3", "m4a"}:
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_format,
                "preferredquality": preferred_quality,
            }
        )
    postprocessors.extend(
        [
            {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
            {"key": "FFmpegMetadata", "add_metadata": True},
            {"key": "EmbedThumbnail"},
        ]
    )
    return postprocessors


def _apply_optional_ytdlp_options(
    opts: dict[str, Any],
    request: DownloadRequest,
    logger: Any,
) -> None:
    """Attach optional logger, playlist selection, loudness, and cookie settings."""
    if logger is not None:
        opts["logger"] = logger
    if request.is_playlist and request.selected_tracks:
        opts["playlist_items"] = ",".join(str(idx) for idx in request.selected_tracks)
    if getattr(request, "normalize", False) and request.audio_format in {"mp3", "m4a"}:
        opts["postprocessor_args"] = {"extractaudio": ["-af", "loudnorm"]}
    if getattr(request, "cookies_file", None):
        resolved_cookies = resolve_cookies_file(request.cookies_file)
        if resolved_cookies:
            opts["cookiefile"] = resolved_cookies


def build_ytdlp_options(
    *,
    request: DownloadRequest,
    staging_dir: Path,
    archive_path: Path,
    progress_hook: Callable[[dict[str, Any]], None],
    logger: Any = None,
    extractor_args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct yt-dlp configuration for single tracks or playlists."""
    if request.audio_format not in ALLOWED_AUDIO_FORMATS:
        raise ValueError(f"Unsupported audio format: {request.audio_format!r}")

    opts: dict[str, Any] = {
        "format": "bestaudio/best",
        "outtmpl": _build_outtmpl(staging_dir, request.is_playlist),
        "download_archive": str(archive_path),
        "writethumbnail": True,
        "noplaylist": not request.is_playlist,
        "ignoreerrors": request.is_playlist,
        "quiet": True,
        "no_warnings": True,
        "sleep_interval_requests": 0.75,
        "sleep_interval": 1,
        "max_sleep_interval": 2.5,
        "retries": 3,
        "fragment_retries": 3,
        "progress_hooks": [progress_hook],
        "postprocessors": _build_postprocessors(request.audio_format, request.quality),
        "extractor_args": (
            extractor_args
            if extractor_args is not None
            else {"youtube": {"player_client": ["android_vr", "ios"]}}
        ),
    }
    _apply_optional_ytdlp_options(opts, request, logger)
    return opts


class YtDlpAdapter:
    """DownloaderPort implementation backed by yt_dlp.YoutubeDL."""

    def __init__(
        self,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        *,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        preview_cache_ttl: float = 300.0,
        preview_cache_max_entries: int = 128,
        watchdog_timeout_s: float = 20.0,
        network_workers: int = 3,
        ffmpeg_concurrency: int = FFMPEG_CONCURRENCY,
    ) -> None:
        self._ydl_factory = ydl_factory or _default_ydl_factory
        self._max_retries = max(0, int(max_retries))
        self._backoff_base = max(0.01, float(backoff_base))
        self._preview_cache_ttl = max(0.0, float(preview_cache_ttl))
        self._preview_cache_max_entries = max(0, int(preview_cache_max_entries))
        self._watchdog_timeout_s = max(0.0, float(watchdog_timeout_s))
        self._network_workers = max(1, min(int(network_workers), 6))
        self._ffmpeg_concurrency = max(1, int(ffmpeg_concurrency))
        self._ffmpeg_semaphore = threading.Semaphore(self._ffmpeg_concurrency)
        self._preview_cache_lock = threading.Lock()
        self._preview_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._cover_cache_lock = threading.Lock()
        self._cover_cache: OrderedDict[str, str] = OrderedDict()

    @property
    def network_workers(self) -> int:
        return self._network_workers

    @network_workers.setter
    def network_workers(self, value: int) -> None:
        self._network_workers = max(1, min(int(value), 6))

    def _cache_cover_key(self, thumb_url: str | None, album: str | None = None) -> str | None:
        key = (album or "").strip() or (thumb_url or "").strip()
        if not key or not thumb_url:
            return thumb_url
        with self._cover_cache_lock:
            if key in self._cover_cache:
                self._cover_cache.move_to_end(key)
                return self._cover_cache[key]
            self._cover_cache[key] = thumb_url
            if len(self._cover_cache) > 256:
                self._cover_cache.popitem(last=False)
            return thumb_url

    def _emit_cookie_lock_warning(
        self,
        exc: Exception,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> None:
        warn_msg = (
            "Aviso: Windows bloqueó la lectura de cookies de Brave "
            f"({exc}). Continuando sin cookies de navegador; usa cookies.txt si persiste el bloqueo."
        )
        logger.warning(warn_msg)
        if on_progress is not None:
            on_progress(
                ProgressSnapshot(
                    job_id="",
                    status="downloading",
                    message=warn_msg,
                )
            )

    @staticmethod
    def _emit_strategy_log(
        on_progress: Callable[[ProgressSnapshot], None] | None,
        message: str,
        current_track: str | None = None,
    ) -> None:
        """Emit a Live Log strategy message through the progress callback."""
        if on_progress is not None:
            on_progress(
                ProgressSnapshot(
                    job_id="",
                    status="downloading",
                    phase="downloading",
                    current_track=current_track,
                    message=message,
                )
            )

    def _run_yt_search_fallback(
        self,
        *,
        yt_query: str,
        title: str,
        track_id: str,
        track_opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> dict[str, Any] | None:
        """Step 4 fallback: search YouTube by title without cookies."""
        self._emit_strategy_log(
            on_progress,
            f"[YT Búsqueda por Título] Buscando alternativa libre: ytsearch5:{yt_query}",
            current_track=title,
        )
        yt_entry, _yt_err = self._try_yt_search_client(
            yt_url=f"ytsearch5:{yt_query}",
            client_list=["android_vr", "ios"],
            track_opts=track_opts,
            track_id=track_id,
            playlist_id=None,
            capture_logger=capture_logger,
            is_cancelled=is_cancelled,
            allow_cookies_retry=False,
        )
        if yt_entry is None:
            return None
        return {
            "id": str(yt_entry.get("id") or track_id),
            "title": str(yt_entry.get("title") or title),
        }

    def _run_soundcloud_fallback(
        self,
        *,
        sc_query: str,
        title: str,
        track_id: str,
        track_opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> dict[str, Any] | None:
        """Step 5 fallback: search SoundCloud by title/artist."""
        self._emit_strategy_log(
            on_progress,
            f"[SoundCloud] Buscando respaldo en SoundCloud: scsearch5:{sc_query}",
            current_track=title,
        )
        sc_entry = self._try_soundcloud_search(
            sc_url=f"scsearch5:{sc_query}",
            track_opts=track_opts,
            playlist_id=None,
            capture_logger=capture_logger,
        )
        if sc_entry is None:
            return None
        return {
            "id": str(sc_entry.get("id") or track_id),
            "title": str(sc_entry.get("title") or title),
        }

    def _resolve_track_metadata_for_search(
        self,
        *,
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
    ) -> tuple[str, str, str]:
        """Resolve (title, artist, track_id) from request metadata or lightweight extract."""
        meta0 = _first_track_metadata(request)
        title = str(meta0.get("title") or "").strip()
        artist = str(meta0.get("artist") or meta0.get("uploader") or "").strip()
        track_id = str(meta0.get("id") or "track")
        if title or request.url.lower().startswith(("ytsearch", "scsearch")):
            return title, artist, track_id
        flat_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extractor_args": {"youtube": {"player_client": ["android_vr", "ios"]}},
            "logger": capture_logger,
        }
        try:
            with self._ydl_factory(flat_opts) as ydl:
                info = ydl.extract_info(request.url, download=False)
            if isinstance(info, dict):
                raw_title = str(info.get("title") or "").strip()
                title = clean_track_title(raw_title) or raw_title
                artist = str(info.get("artist") or info.get("uploader") or "").strip()
                track_id = str(info.get("id") or track_id)
        except Exception:
            pass
        return title, artist, track_id

    def _escalate_direct_url_via_search(
        self,
        *,
        request: DownloadRequest,
        staging_dir: Path | None,
        opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> dict[str, Any] | None:
        """Step 4 (ytsearch5) and Step 5 (scsearch5) fallback when direct URL fails."""
        if staging_dir is None:
            return None
        title, artist, track_id = self._resolve_track_metadata_for_search(
            request=request,
            capture_logger=capture_logger,
        )
        if not title:
            return None
        yt_query, sc_query = self._prepare_search_queries(title, artist)
        track_opts = self._build_search_track_options(
            orig_index=1, playlist_folder=None, staging_dir=staging_dir, base_opts=opts
        )
        track_opts.pop("cookiefile", None)

        yt_result = self._run_yt_search_fallback(
            yt_query=yt_query, title=title, track_id=track_id, track_opts=track_opts,
            capture_logger=capture_logger, is_cancelled=is_cancelled, on_progress=on_progress,
        )
        if yt_result is not None:
            return yt_result
        if is_cancelled():
            raise CancelledDownloadError("Download cancelled by user.")
        return self._run_soundcloud_fallback(
            sc_query=sc_query, title=title, track_id=track_id, track_opts=track_opts,
            capture_logger=capture_logger, on_progress=on_progress,
        )

    def _try_alt_client_escalation(
        self,
        *,
        state: dict[str, Any],
        opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> bool:
        """Step 2 fallback: retry with alternative YouTube player clients."""
        if state.get("used_alt_client"):
            return False
        state["used_alt_client"] = True
        self._emit_strategy_log(
            on_progress,
            "[YT Cliente Alternativo] Reintentando con player_client=android_vr,tv",
            current_track=state.get("track_label"),
        )
        alt_opts = dict(opts)
        alt_opts.pop("cookiefile", None)
        alt_opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "tv"]}}
        state["current_opts"] = alt_opts
        capture_logger.reset()
        return True

    def _try_cookies_escalation(
        self,
        *,
        state: dict[str, Any],
        opts: dict[str, Any],
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> bool:
        """Step 3 fallback: retry direct URL with cookies.txt if available."""
        if state.get("used_cookies_file"):
            return False
        state["used_cookies_file"] = True
        cookies_path = resolve_cookies_file(getattr(request, "cookies_file", None))
        if not cookies_path or state["current_opts"].get("cookiefile") == cookies_path:
            return False
        self._emit_strategy_log(
            on_progress,
            f"[YT + Cookies] Reintentando URL directa con cookies: {cookies_path}",
            current_track=state.get("track_label"),
        )
        cookie_opts = {k: v for k, v in opts.items() if k != "extractor_args"}
        cookie_opts["cookiefile"] = cookies_path
        state["current_opts"] = cookie_opts
        capture_logger.reset()
        return True

    def _escalate_single_track_exception(
        self,
        *,
        exc: Exception,
        msg: str,
        state: dict[str, Any],
        opts: dict[str, Any],
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> bool | str:
        """Escalate single-track failures through alt client, cookies, and search."""
        can_escalate = (
            _is_extraction_or_format_error(msg)
            or _is_bot_or_403_error(msg)
            or _is_age_or_unavailable_error(msg)
        )
        if not can_escalate:
            raise FatalDownloadError(msg) from exc

        if self._try_alt_client_escalation(
            state=state, opts=opts, capture_logger=capture_logger, on_progress=on_progress
        ):
            return True

        if self._try_cookies_escalation(
            state=state,
            opts=opts,
            request=request,
            capture_logger=capture_logger,
            on_progress=on_progress,
        ):
            return True

        # Steps 4 & 5: YT Búsqueda por Título -> SoundCloud
        return "escalate_search"

    def _handle_playlist_extract_exception(
        self,
        *,
        exc: Exception,
        msg: str,
        state: dict[str, Any],
        opts: dict[str, Any],
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
        failed: list[dict[str, str]],
    ) -> bool:
        """Handle playlist-level extract_info exceptions with cookie/client fallbacks."""
        current_opts = state["current_opts"]
        if (
            (_is_bot_or_403_error(msg) or _is_age_or_unavailable_error(msg))
            and not current_opts.get("cookiefile")
            and not state.get("used_cookies_file")
        ):
            cookies_path = resolve_cookies_file(getattr(request, "cookies_file", None))
            if cookies_path:
                state["used_cookies_file"] = True
                capture_logger.reset()
                state["current_opts"] = {**current_opts, "cookiefile": cookies_path}
                return True

        if _is_bot_or_403_error(msg) and not state["used_secondary_client"]:
            state["used_secondary_client"] = True
            capture_logger.reset()
            state["current_opts"] = {
                **opts,
                "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
            }
            return True

        lower = msg.lower()
        if any(marker in lower for marker in _FATAL_ERROR_MARKERS):
            raise FatalDownloadError(msg) from exc
        failed.append({"id": "playlist", "reason": _clean_ytdlp_error_line(msg) or msg})
        return False

    def _handle_extract_exception(
        self,
        *,
        exc: Exception,
        state: dict[str, Any],
        opts: dict[str, Any],
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        failed: list[dict[str, str]],
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> bool | str:
        """Handle an extract_info exception; return True to retry, 'escalate_search', or False."""
        msg = str(exc)
        current_opts = state["current_opts"]
        if (
            current_opts.get("cookiesfrombrowser") is not None
            and _is_cookie_lock_error(exc)
            and not state["retried_without_cookies"]
        ):
            state["retried_without_cookies"] = True
            self._emit_cookie_lock_warning(exc, on_progress)
            opts.pop("cookiesfrombrowser", None)
            state["current_opts"] = {
                k: v for k, v in current_opts.items() if k != "cookiesfrombrowser"
            }
            capture_logger.reset()
            return True

        if _is_transient_error(msg) and state["attempt"] < self._max_retries:
            delay = self._backoff_base * (2 ** state["attempt"])
            state["attempt"] += 1
            time.sleep(delay)
            if is_cancelled():
                raise CancelledDownloadError("Download cancelled by user.")
            return True

        if not request.is_playlist:
            return self._escalate_single_track_exception(
                exc=exc,
                msg=msg,
                state=state,
                opts=opts,
                request=request,
                capture_logger=capture_logger,
                on_progress=on_progress,
            )
        return self._handle_playlist_extract_exception(
            exc=exc,
            msg=msg,
            state=state,
            opts=opts,
            request=request,
            capture_logger=capture_logger,
            failed=failed,
        )

    @staticmethod
    def _init_extract_retry_state(
        request: DownloadRequest,
        opts: dict[str, Any],
    ) -> dict[str, Any]:
        """Build mutable retry/escalation state for _extract_info_with_retries."""
        meta0 = _first_track_metadata(request)
        track_label = str(meta0.get("title") or "").strip() or None
        return {
            "current_opts": dict(opts),
            "used_secondary_client": False,
            "used_alt_client": False,
            "used_cookies_file": False,
            "retried_without_cookies": False,
            "logged_direct": False,
            "track_label": track_label,
            "attempt": 0,
        }

    def _run_extract_once(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        opts: dict[str, Any],
        retry_state: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        stalled_flag: threading.Event,
        on_progress: Callable[[ProgressSnapshot], None] | None,
    ) -> tuple[Any, bool]:
        """Execute one yt-dlp extract_info attempt; return (info, should_retry)."""
        if (
            not request.is_playlist
            and not retry_state["logged_direct"]
            and not target_url.lower().startswith(("ytsearch", "scsearch"))
        ):
            retry_state["logged_direct"] = True
            self._emit_strategy_log(
                on_progress,
                f"[YT Directo] Descargando URL directa: {target_url}",
                current_track=retry_state.get("track_label"),
            )
        with self._ydl_factory(retry_state["current_opts"]) as ydl:
            info = ydl.extract_info(target_url, download=True)
        if stalled_flag.is_set():
            raise StalledDownloadError("Stalled heartbeat (>20s sin avance)")

        entries_check = info.get("entries") if isinstance(info, dict) else None
        if (
            entries_check is not None
            and any(e is None for e in entries_check)
            and capture_logger.has_bot_or_403_error()
            and not retry_state["used_secondary_client"]
        ):
            retry_state["used_secondary_client"] = True
            capture_logger.reset()
            retry_state["current_opts"] = {
                **opts,
                "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
            }
            return None, True
        return info, False

    def _extract_info_with_retries(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        stalled_flag: threading.Event,
        touch_heartbeat: Callable[[], None],
        is_cancelled: Callable[[], bool],
        failed: list[dict[str, str]],
        on_progress: Callable[[ProgressSnapshot], None] | None = None,
        staging_dir: Path | None = None,
    ) -> Any:
        """Run yt-dlp extract_info with cookie fallback, client fallback, and retries."""
        retry_state = self._init_extract_retry_state(request, opts)
        while True:
            if is_cancelled():
                raise CancelledDownloadError("Download cancelled by user.")
            if stalled_flag.is_set():
                stalled_flag.clear()
                touch_heartbeat()
            try:
                info, should_retry = self._run_extract_once(
                    target_url=target_url,
                    request=request,
                    opts=opts,
                    retry_state=retry_state,
                    capture_logger=capture_logger,
                    stalled_flag=stalled_flag,
                    on_progress=on_progress,
                )
                if should_retry:
                    continue
                return info
            except CancelledDownloadError:
                raise
            except StalledDownloadError as exc:
                if retry_state["attempt"] < self._max_retries:
                    retry_state["attempt"] += 1
                    stalled_flag.clear()
                    touch_heartbeat()
                    continue
                raise FatalDownloadError(str(exc)) from exc
            except Exception as exc:
                action = self._handle_extract_exception(
                    exc=exc,
                    state=retry_state,
                    opts=opts,
                    request=request,
                    capture_logger=capture_logger,
                    is_cancelled=is_cancelled,
                    failed=failed,
                    on_progress=on_progress,
                )
                if action is True:
                    continue
                if action == "escalate_search":
                    rescued = self._escalate_direct_url_via_search(
                        request=request,
                        staging_dir=staging_dir,
                        opts=opts,
                        capture_logger=capture_logger,
                        is_cancelled=is_cancelled,
                        on_progress=on_progress,
                    )
                    if rescued is not None:
                        return rescued
                    raise FatalDownloadError(str(exc)) from exc
                return None

    def _handle_missing_playlist_entry(
        self,
        *,
        orig_index: int,
        meta: dict[str, Any],
        info: dict[str, Any],
        playlist_folder: str,
        capture_logger: _YtdlpCaptureLogger,
        staging_dir: Path,
        base_opts: dict[str, Any],
        is_cancelled: Callable[[], bool],
        downloaded: list[str],
        failed: list[dict[str, str]],
        tracks: list[TrackResult],
    ) -> None:
        """Handle a None playlist entry by attempting search rescue or recording failure."""
        err_id = str(meta.get("id") or f"track-{orig_index}")
        real_title = str(meta.get("title") or f"Pista {orig_index}")
        track_url = meta.get("url")
        reason = _resolve_captured_error(
            capture_logger, err_id, "Video unavailable or private"
        )
        can_rescue = (
            classify_error(reason) == "UNAVAILABLE_VIDEO"
            and not _is_bot_or_403_error(reason)
            and real_title
            and not real_title.startswith("Pista ")
            and not is_cancelled()
        )
        if can_rescue:
            rescued = self._rescue_unavailable_track(
                meta=meta,
                real_title=real_title,
                orig_index=orig_index,
                playlist_folder=playlist_folder,
                playlist_id=info.get("id"),
                staging_dir=staging_dir,
                base_opts=base_opts,
            )
            if rescued is not None:
                rescued_vid = str(rescued.get("id") or err_id)
                rescued_title = (
                    clean_track_title(str(rescued.get("title") or real_title)) or real_title
                )
                rescued_url = rescued.get("webpage_url") or rescued.get("url") or track_url
                downloaded.append(rescued_title)
                tracks.append(
                    TrackResult(
                        track_id=rescued_vid,
                        title=rescued_title,
                        status="downloaded",
                        url=str(rescued_url) if rescued_url else None,
                    )
                )
                return
        failed.append({"id": err_id, "title": real_title, "reason": reason})
        tracks.append(
            TrackResult(
                track_id=err_id,
                title=real_title,
                status="failed",
                reason=reason,
                url=str(track_url) if track_url else None,
            )
        )

    def _process_playlist_entry(
        self,
        *,
        idx: int,
        entry: Any,
        request: DownloadRequest,
        info: dict[str, Any],
        playlist_folder: str,
        metadata_by_index: dict[int, dict[str, Any]],
        metadata_by_pos: dict[int, dict[str, Any]],
        capture_logger: _YtdlpCaptureLogger,
        seen_archive_before: set[str],
        staging_dir: Path,
        base_opts: dict[str, Any],
        is_cancelled: Callable[[], bool],
        downloaded: list[str],
        skipped_archive: list[str],
        failed: list[dict[str, str]],
        tracks: list[TrackResult],
    ) -> None:
        """Process a single playlist entry, rescuing unavailable tracks when possible."""
        orig_index = _resolve_orig_index(request, idx)
        meta = metadata_by_index.get(orig_index) or metadata_by_pos.get(idx) or {}
        if entry is None:
            self._handle_missing_playlist_entry(
                orig_index=orig_index,
                meta=meta,
                info=info,
                playlist_folder=playlist_folder,
                capture_logger=capture_logger,
                staging_dir=staging_dir,
                base_opts=base_opts,
                is_cancelled=is_cancelled,
                downloaded=downloaded,
                failed=failed,
                tracks=tracks,
            )
            return

        vid = str(entry.get("id") or meta.get("id") or f"track-{orig_index}")
        raw_title = str(entry.get("title") or meta.get("title") or vid)
        title = clean_track_title(raw_title) or raw_title
        track_url = entry.get("webpage_url") or entry.get("url") or meta.get("url")
        status = "skipped" if vid in seen_archive_before else "downloaded"
        if status == "skipped":
            skipped_archive.append(vid)
        else:
            downloaded.append(title)
        tracks.append(
            TrackResult(
                track_id=vid,
                title=title,
                status=status,
                url=str(track_url) if track_url else None,
            )
        )

    def _build_manifest_from_info(
        self,
        *,
        info: Any,
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
        seen_archive_before: set[str],
        staging_dir: Path,
        base_opts: dict[str, Any],
        is_cancelled: Callable[[], bool],
        failed: list[dict[str, str]],
    ) -> DownloadManifest:
        """Assemble DownloadManifest from extracted yt-dlp info."""
        downloaded: list[str] = []
        skipped_archive: list[str] = []
        tracks: list[TrackResult] = []
        metadata_by_index, metadata_by_pos = self._build_metadata_lookups(
            request.track_metadata
        )

        entries = info.get("entries") if isinstance(info, dict) else None
        if entries is not None:
            playlist_folder = clean_track_title(str(info.get("title") or "")) or str(
                info.get("title") or "Playlist"
            )
            for idx, entry in enumerate(entries, start=1):
                self._process_playlist_entry(
                    idx=idx,
                    entry=entry,
                    request=request,
                    info=info,
                    playlist_folder=playlist_folder,
                    metadata_by_index=metadata_by_index,
                    metadata_by_pos=metadata_by_pos,
                    capture_logger=capture_logger,
                    seen_archive_before=seen_archive_before,
                    staging_dir=staging_dir,
                    base_opts=base_opts,
                    is_cancelled=is_cancelled,
                    downloaded=downloaded,
                    skipped_archive=skipped_archive,
                    failed=failed,
                    tracks=tracks,
                )
        elif isinstance(info, dict):
            vid = str(info.get("id") or "track")
            raw_title = str(info.get("title") or vid)
            title = clean_track_title(raw_title) or raw_title
            if vid in seen_archive_before:
                skipped_archive.append(vid)
                tracks.append(TrackResult(track_id=vid, title=title, status="skipped"))
            else:
                downloaded.append(title)
                tracks.append(TrackResult(track_id=vid, title=title, status="downloaded"))

        return DownloadManifest(
            downloaded=tuple(downloaded),
            skipped_archive=tuple(skipped_archive),
            failed=tuple(failed),
            tracks=tuple(tracks),
        )

    @staticmethod
    def _init_download_state() -> dict[str, Any]:
        now_mono = time.monotonic()
        return {
            "phase_start_mono": now_mono,
            "current_phase": "extracting",
            "last_heartbeat_mono": now_mono,
            "last_heartbeat_epoch": time.time(),
            "last_bytes": -1,
            "last_out_time_ms": -1,
            "t_extract_ms": 0.0,
            "t_download_ms": 0.0,
            "t_ffmpeg_ms": 0.0,
        }

    @staticmethod
    def _touch_heartbeat(state: dict[str, Any]) -> None:
        state["last_heartbeat_mono"] = time.monotonic()
        state["last_heartbeat_epoch"] = time.time()

    def _emit_downloading_progress(
        self,
        *,
        data: dict[str, Any],
        state: dict[str, Any],
        title: str,
        thumb: str | None,
        pl_prefix: str,
        on_progress: Callable[[ProgressSnapshot], None],
    ) -> None:
        now_mono = time.monotonic()
        if state["current_phase"] == "extracting":
            state["t_extract_ms"] += (now_mono - state["phase_start_mono"]) * 1000.0
            state["current_phase"] = "downloading"
            state["phase_start_mono"] = now_mono
            self._touch_heartbeat(state)

        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        downloaded_bytes = int(data.get("downloaded_bytes") or 0)
        out_time_ms = int(data.get("out_time_ms") or 0)
        speed_raw = data.get("speed")
        speed_bps = float(speed_raw) if isinstance(speed_raw, (int, float)) else None

        if downloaded_bytes > state["last_bytes"] or out_time_ms > state["last_out_time_ms"]:
            state["last_bytes"] = max(state["last_bytes"], downloaded_bytes)
            state["last_out_time_ms"] = max(state["last_out_time_ms"], out_time_ms)
            self._touch_heartbeat(state)

        phase_elapsed = now_mono - state["phase_start_mono"]
        idle_s = now_mono - state["last_heartbeat_mono"]
        lat_state, lat_label = compute_latency_state(
            phase_elapsed_s=phase_elapsed,
            heartbeat_idle_s=idle_s,
            speed_bps=speed_bps,
        )
        pct = (downloaded_bytes / total * 100.0) if total > 0 else 0.0
        on_progress(
            ProgressSnapshot(
                job_id="",
                status="downloading",
                progress=round(min(max(pct, 0.0), 99.0), 1),
                current_track=str(title),
                thumbnail_url=thumb,
                message=f"{pl_prefix}Descargando {title}",
                latency_state=lat_state,
                latency_label=lat_label,
                speed_bps=speed_bps,
                last_heartbeat_at=state["last_heartbeat_epoch"],
                phase="downloading",
                t_extract_ms=round(state["t_extract_ms"], 1),
                t_download_ms=round(state["t_download_ms"] + phase_elapsed * 1000.0, 1),
                t_ffmpeg_ms=round(state["t_ffmpeg_ms"], 1),
            )
        )

    def _make_progress_hook(
        self,
        *,
        state: dict[str, Any],
        stalled_flag: threading.Event,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
    ) -> Callable[[dict[str, Any]], None]:
        def progress_hook(data: dict[str, Any]) -> None:
            if is_cancelled():
                raise CancelledDownloadError("Download cancelled by user.")
            if stalled_flag.is_set():
                raise StalledDownloadError("Stalled heartbeat (>20s sin avance)")

            now_mono = time.monotonic()
            status = data.get("status")
            info = data.get("info_dict") or {}
            raw_title = info.get("title") or data.get("filename") or "Track"
            title = clean_track_title(str(raw_title)) or str(raw_title)
            thumb = self._cache_cover_key(info.get("thumbnail"), info.get("album"))
            pl_index = info.get("playlist_index")
            pl_count = info.get("n_entries") or info.get("playlist_count")
            pl_prefix = f"Canción {pl_index} de {pl_count} • " if pl_index and pl_count else ""

            if status == "downloading":
                self._emit_downloading_progress(
                    data=data,
                    state=state,
                    title=title,
                    thumb=thumb,
                    pl_prefix=pl_prefix,
                    on_progress=on_progress,
                )
            elif status == "finished":
                if state["current_phase"] == "downloading":
                    state["t_download_ms"] += (now_mono - state["phase_start_mono"]) * 1000.0
                state["current_phase"] = "postprocessing"
                state["phase_start_mono"] = now_mono
                self._touch_heartbeat(state)
                on_progress(
                    ProgressSnapshot(
                        job_id="",
                        status="postprocessing",
                        progress=99.0,
                        current_track=str(title),
                        thumbnail_url=thumb,
                        message=f"{pl_prefix}Procesando audio: {title}",
                        latency_state="HEALTHY",
                        latency_label="Normal",
                        last_heartbeat_at=state["last_heartbeat_epoch"],
                        phase="postprocessing",
                        t_extract_ms=round(state["t_extract_ms"], 1),
                        t_download_ms=round(state["t_download_ms"], 1),
                        t_ffmpeg_ms=round(state["t_ffmpeg_ms"], 1),
                    )
                )
            elif status == "error":
                raise FatalDownloadError(str(data.get("error") or "Download error"))

        return progress_hook

    def _make_postprocessor_hook(
        self,
        *,
        state: dict[str, Any],
        stalled_flag: threading.Event,
        is_cancelled: Callable[[], bool],
    ) -> Callable[[dict[str, Any]], None]:
        def postprocessor_hook(data: dict[str, Any]) -> None:
            if is_cancelled():
                raise CancelledDownloadError("Download cancelled by user.")
            if stalled_flag.is_set():
                raise StalledDownloadError("Stalled heartbeat (>20s sin avance)")

            now_mono = time.monotonic()
            pp_status = data.get("status")
            out_time_ms = int(data.get("out_time_ms") or 0)
            if pp_status == "started":
                state["current_phase"] = "postprocessing"
                state["phase_start_mono"] = now_mono
                self._touch_heartbeat(state)
            elif pp_status == "processing":
                if out_time_ms > state["last_out_time_ms"] or out_time_ms == 0:
                    state["last_out_time_ms"] = max(state["last_out_time_ms"], out_time_ms)
                    self._touch_heartbeat(state)
            elif pp_status == "finished":
                state["t_ffmpeg_ms"] += (now_mono - state["phase_start_mono"]) * 1000.0
                self._touch_heartbeat(state)

        return postprocessor_hook

    def _start_watchdog(
        self,
        *,
        state: dict[str, Any],
        stalled_flag: threading.Event,
        stop_watchdog: threading.Event,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        if self._watchdog_timeout_s <= 0:
            return
        poll_s = min(1.0, max(0.05, self._watchdog_timeout_s / 4.0))

        def _watchdog_loop() -> None:
            while not stop_watchdog.wait(timeout=poll_s) and not is_cancelled():
                if time.monotonic() - state["last_heartbeat_mono"] > self._watchdog_timeout_s:
                    stalled_flag.set()
                    on_progress(
                        ProgressSnapshot(
                            job_id="",
                            status="downloading",
                            progress=0.0,
                            message="Atascado · Reintentando",
                            latency_state="STALLED",
                            latency_label="Atascado · Reintentando",
                            last_heartbeat_at=state["last_heartbeat_epoch"],
                            phase=state["current_phase"],
                        )
                    )
                    break

        threading.Thread(
            target=_watchdog_loop,
            name="yt-music-dl-heartbeat-watchdog",
            daemon=True,
        ).start()

    @staticmethod
    def _extract_first_search_entry(
        search_info: Any,
        playlist_id: Any = None,
    ) -> dict[str, Any] | None:
        if not isinstance(search_info, dict):
            return None
        search_entries = search_info.get("entries")
        if isinstance(search_entries, list):
            for item in search_entries:
                if isinstance(item, dict):
                    return item
            return None
        if search_info.get("id"):
            return search_info
        return None

    @staticmethod
    def _build_search_track_options(
        *,
        orig_index: int,
        playlist_folder: str | None,
        staging_dir: Path,
        base_opts: dict[str, Any],
        temp_dir: Path | None = None,
    ) -> dict[str, Any]:
        track_opts: dict[str, Any] = {
            k: v
            for k, v in base_opts.items()
            if k not in {"playlist_items", "ignoreerrors", "cookiesfrombrowser"}
        }
        track_opts["noplaylist"] = True
        track_opts["ignoreerrors"] = False
        track_opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "ios"]}}
        track_opts["sleep_interval"] = 1
        track_opts["max_sleep_interval"] = 2.5
        track_opts["sleep_interval_requests"] = 0.75
        if temp_dir is not None:
            raw_dir = temp_dir / f"track_{orig_index}"
            track_opts["outtmpl"] = str(raw_dir / f"{orig_index:02d} - %(title)s.%(ext)s")
            track_opts["postprocessors"] = []
            track_opts.pop("postprocessor_hooks", None)
        elif playlist_folder:
            track_opts["outtmpl"] = str(
                staging_dir / playlist_folder / f"{orig_index:02d} - %(title)s.%(ext)s"
            )
        else:
            track_opts["outtmpl"] = str(staging_dir / "Sencillos" / "%(title)s.%(ext)s")
        return track_opts

    @staticmethod
    def _apply_player_client_opts(
        track_opts: dict[str, Any],
        client_list: list[str] | None,
        socket_timeout: float | None,
    ) -> dict[str, Any]:
        """Return a copy of track_opts configured for a specific player_client list."""
        attempt_opts = dict(track_opts)
        if client_list is not None:
            attempt_opts["extractor_args"] = {"youtube": {"player_client": client_list}}
        else:
            ext_args = dict(attempt_opts.get("extractor_args") or {})
            yt_args = dict(ext_args.get("youtube") or {})
            yt_args.pop("player_client", None)
            if yt_args:
                ext_args["youtube"] = yt_args
            else:
                ext_args.pop("youtube", None)
            if ext_args:
                attempt_opts["extractor_args"] = ext_args
            else:
                attempt_opts.pop("extractor_args", None)
        attempt_opts["ignoreerrors"] = True
        attempt_opts["max_downloads"] = 1
        attempt_opts["match_filter"] = _build_yt_search_match_filter()
        if socket_timeout is not None:
            attempt_opts["socket_timeout"] = socket_timeout
        return attempt_opts

    def _try_yt_search_client(
        self,
        *,
        yt_url: str,
        client_list: list[str] | None,
        track_opts: dict[str, Any],
        track_id: str,
        playlist_id: Any,
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        cookies_file_hint: str | None = None,
        socket_timeout: float | None = None,
        allow_cookies_retry: bool = False,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Execute a single ytsearch client attempt with optional cookies and transient retries."""
        attempt_opts = self._apply_player_client_opts(track_opts, client_list, socket_timeout)
        attempt = 0
        tried_cookies_file = bool(attempt_opts.get("cookiefile"))
        while True:
            if is_cancelled():
                raise CancelledDownloadError("Download cancelled by user.")
            capture_logger.reset()
            try:
                with self._ydl_factory(dict(attempt_opts)) as ydl:
                    yt_info = ydl.extract_info(yt_url, download=True)
                entry = self._extract_first_search_entry(yt_info, playlist_id)
                if entry is not None:
                    return entry, None
                reason = _resolve_captured_error(
                    capture_logger, track_id, "Video unavailable"
                )
                if (
                    allow_cookies_retry
                    and not tried_cookies_file
                    and _is_age_or_unavailable_error(reason)
                ):
                    cookies_path = resolve_cookies_file(cookies_file_hint)
                    if cookies_path:
                        tried_cookies_file = True
                        attempt_opts["cookiefile"] = cookies_path
                        continue
                return None, reason
            except (CancelledDownloadError, StalledDownloadError):
                raise
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if (
                    allow_cookies_retry
                    and not tried_cookies_file
                    and _is_age_or_unavailable_error(msg)
                ):
                    cookies_path = resolve_cookies_file(cookies_file_hint)
                    if cookies_path:
                        tried_cookies_file = True
                        attempt_opts["cookiefile"] = cookies_path
                        continue
                if (
                    _is_transient_error(msg)
                    and not _is_bot_or_403_error(msg)
                    and attempt < self._max_retries
                ):
                    delay = self._backoff_base * (2**attempt)
                    attempt += 1
                    time.sleep(delay)
                    if is_cancelled():
                        raise CancelledDownloadError("Download cancelled by user.") from exc
                    continue
                return None, _clean_ytdlp_error_line(msg) or msg

    def _try_soundcloud_search(
        self,
        *,
        sc_url: str,
        track_opts: dict[str, Any],
        playlist_id: Any,
        capture_logger: _YtdlpCaptureLogger,
    ) -> dict[str, Any] | None:
        capture_logger.reset()
        sc_opts = {
            k: v
            for k, v in track_opts.items()
            if k not in {"playlistend", "playlist_end", "match_filter"}
        }
        sc_opts["ignoreerrors"] = True
        sc_opts["max_downloads"] = 1
        try:
            with self._ydl_factory(sc_opts) as ydl:
                sc_info = ydl.extract_info(sc_url, download=True)
            return self._extract_first_search_entry(sc_info, playlist_id)
        except (CancelledDownloadError, StalledDownloadError):
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("SoundCloud fallback failed for %s: %s", sc_url, exc)
            return None

    @staticmethod
    def _prepare_search_queries(title: str, artist: str) -> tuple[str, str]:
        """Build normalized YouTube and SoundCloud search queries for a track."""
        clean_artist = artist.strip()
        search_title = _clean_search_title(title) or title.strip()
        if clean_artist:
            return f"{clean_artist} - {search_title} audio", f"{clean_artist} - {search_title}"
        return f"{search_title} audio", search_title

    def _try_search_fallbacks(
        self,
        *,
        yt_url: str,
        sc_url: str,
        initial_reason: str | None,
        track_opts: dict[str, Any],
        track_id: str,
        playlist_id: Any,
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        cookies_file_hint: str | None,
        local_fatal: tuple[str, ...],
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Run ytsearch5: client fallbacks, scsearch5:, and optional cookies.txt retry."""
        yt_reason = initial_reason
        for client_list in (["android_vr", "ios"], ["tv", "web"]):
            if (
                client_list == ["tv", "web"]
                and "failed to extract media information" not in (yt_reason or "").lower()
            ):
                break
            entry, yt_reason = self._try_yt_search_client(
                yt_url=yt_url,
                client_list=client_list,
                track_opts=track_opts,
                track_id=track_id,
                playlist_id=playlist_id,
                capture_logger=capture_logger,
                is_cancelled=is_cancelled,
                cookies_file_hint=cookies_file_hint,
            )
            if entry is not None:
                return entry, None
            if any(marker in (yt_reason or "").lower() for marker in local_fatal):
                return None, yt_reason

        if is_cancelled():
            raise CancelledDownloadError("Download cancelled by user.")

        sc_entry = self._try_soundcloud_search(
            sc_url=sc_url,
            track_opts=track_opts,
            playlist_id=playlist_id,
            capture_logger=capture_logger,
        )
        if sc_entry is not None:
            return sc_entry, None

        if not track_opts.get("cookiefile") and _is_age_or_unavailable_error(yt_reason or ""):
            cookies_path = resolve_cookies_file(cookies_file_hint)
            if cookies_path:
                cookie_opts = {**track_opts, "cookiefile": cookies_path}
                entry, cookie_reason = self._try_yt_search_client(
                    yt_url=yt_url,
                    client_list=None,
                    track_opts=cookie_opts,
                    track_id=track_id,
                    playlist_id=playlist_id,
                    capture_logger=capture_logger,
                    is_cancelled=is_cancelled,
                    cookies_file_hint=cookies_file_hint,
                )
                if entry is not None:
                    return entry, None
                if cookie_reason:
                    yt_reason = cookie_reason
                if any(marker in (yt_reason or "").lower() for marker in local_fatal):
                    return None, yt_reason

        return None, yt_reason or "Video unavailable"

    def _download_track_via_search(
        self,
        *,
        title: str,
        artist: str,
        track_id: str,
        orig_index: int,
        playlist_folder: str | None,
        playlist_id: Any,
        staging_dir: Path,
        base_opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
        temp_dir: Path | None = None,
        cookies_file_hint: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Fast-path ytsearch1: (15s timeout) before ytsearch5: and scsearch5: fallbacks."""
        yt_query, sc_query = self._prepare_search_queries(title, artist)
        track_opts = self._build_search_track_options(
            orig_index=orig_index,
            playlist_folder=playlist_folder,
            staging_dir=staging_dir,
            base_opts=base_opts,
            temp_dir=temp_dir,
        )
        local_fatal = (
            "ffmpeg",
            "ffprobe",
            "permission denied",
            "no space left",
            "read-only file system",
        )

        fast_entry, fast_reason = self._try_yt_search_client(
            yt_url=f"ytsearch1:{yt_query}",
            client_list=["tv", "web_safari"],
            track_opts=track_opts,
            track_id=track_id,
            playlist_id=playlist_id,
            capture_logger=capture_logger,
            is_cancelled=is_cancelled,
            cookies_file_hint=cookies_file_hint,
            socket_timeout=15,
        )
        if fast_entry is not None:
            return fast_entry, None
        if any(marker in (fast_reason or "").lower() for marker in local_fatal):
            return None, fast_reason

        return self._try_search_fallbacks(
            yt_url=f"ytsearch5:{yt_query}",
            sc_url=f"scsearch5:{sc_query}",
            initial_reason=fast_reason,
            track_opts=track_opts,
            track_id=track_id,
            playlist_id=playlist_id,
            capture_logger=capture_logger,
            is_cancelled=is_cancelled,
            cookies_file_hint=cookies_file_hint,
            local_fatal=local_fatal,
        )

    def _extract_playlist_entries(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        capture_logger: _YtdlpCaptureLogger,
    ) -> tuple[dict[str, Any] | None, list[Any] | None, str | None]:
        flat_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "ignoreerrors": True,
            "sleep_interval_requests": 0.75,
            "sleep_interval": 1,
            "max_sleep_interval": 2.5,
            "extractor_args": {"youtube": {"player_client": ["android_vr", "ios"]}},
            "logger": capture_logger,
        }
        flat_info: Any = None
        flat_error: str | None = None
        try:
            with self._ydl_factory(flat_opts) as ydl:
                flat_info = ydl.extract_info(target_url, download=False)
        except (CancelledDownloadError, StalledDownloadError):
            raise
        except Exception as exc:
            flat_error = _clean_ytdlp_error_line(str(exc)) or str(exc)
            if (
                any(m in flat_error.lower() for m in _FATAL_ERROR_MARKERS)
                and not request.track_metadata
            ):
                raise FatalDownloadError(flat_error) from exc

        raw_entries = flat_info.get("entries") if isinstance(flat_info, dict) else None
        if raw_entries is None and request.track_metadata:
            raw_entries = list(request.track_metadata)
        info_dict = flat_info if isinstance(flat_info, dict) else None
        return info_dict, raw_entries, flat_error

    @staticmethod
    def _build_metadata_lookups(
        track_metadata: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    ) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
        metadata_by_index: dict[int, dict[str, Any]] = {}
        metadata_by_pos: dict[int, dict[str, Any]] = {}
        for pos, meta in enumerate(track_metadata, start=1):
            if isinstance(meta, dict):
                metadata_by_pos[pos] = meta
                raw_idx = meta.get("index")
                if isinstance(raw_idx, int):
                    metadata_by_index[raw_idx] = meta
        return metadata_by_index, metadata_by_pos

    def _process_cookie_free_item(
        self,
        *,
        idx: int,
        entry: Any,
        request: DownloadRequest,
        metadata_by_index: dict[int, dict[str, Any]],
        metadata_by_pos: dict[int, dict[str, Any]],
        seen_archive_before: set[str],
        playlist_folder: str,
        playlist_id: Any,
        staging_dir: Path,
        base_opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
    ) -> tuple[str, Any, TrackResult]:
        orig_index = _resolve_orig_index(request, idx)
        meta = metadata_by_index.get(orig_index) or metadata_by_pos.get(idx) or {}
        entry_dict = entry if isinstance(entry, dict) else {}

        vid = str(entry_dict.get("id") or meta.get("id") or f"track-{orig_index}")
        raw_title = str(entry_dict.get("title") or meta.get("title") or f"Pista {orig_index}")
        title = clean_track_title(raw_title) or raw_title
        artist = str(
            entry_dict.get("artist")
            or entry_dict.get("uploader")
            or entry_dict.get("channel")
            or meta.get("artist")
            or meta.get("uploader")
            or meta.get("channel")
            or ""
        ).strip()
        track_url = entry_dict.get("webpage_url") or entry_dict.get("url") or meta.get("url")
        url_str = str(track_url) if track_url else None

        if vid in seen_archive_before:
            return (
                "skipped",
                vid,
                TrackResult(track_id=vid, title=title, status="skipped", url=url_str),
            )

        if not title or title.startswith("Pista "):
            reason = _resolve_captured_error(
                capture_logger, vid, "Video unavailable or private"
            )
            return (
                "failed",
                {"id": vid, "title": title, "reason": reason},
                TrackResult(track_id=vid, title=title, status="failed", reason=reason, url=url_str),
            )

        found_entry, err_reason = self._download_track_via_search(
            title=title,
            artist=artist,
            track_id=vid,
            orig_index=orig_index,
            playlist_folder=playlist_folder,
            playlist_id=playlist_id,
            staging_dir=staging_dir,
            base_opts=base_opts,
            capture_logger=capture_logger,
            is_cancelled=is_cancelled,
            temp_dir=staging_dir / "temp_downloads",
            cookies_file_hint=getattr(request, "cookies_file", None),
        )
        if found_entry is not None:
            final_vid = str(found_entry.get("id") or vid)
            final_url = found_entry.get("webpage_url") or found_entry.get("url") or track_url
            return (
                "downloaded",
                title,
                TrackResult(
                    track_id=final_vid,
                    title=title,
                    status="downloaded",
                    url=str(final_url) if final_url else None,
                ),
            )

        reason = err_reason or "Video unavailable"
        return (
            "failed",
            {"id": vid, "title": title, "reason": reason},
            TrackResult(track_id=vid, title=title, status="failed", reason=reason, url=url_str),
        )

    @staticmethod
    def _find_staged_track_files(raw_dir: Path) -> tuple[Path | None, list[Path]]:
        """Locate the primary raw audio file and any thumbnail images in raw_dir."""
        if not raw_dir.exists():
            return None, []
        ignored_exts = {".jpg", ".jpeg", ".png", ".webp", ".part", ".ytdl", ".txt"}
        thumb_exts = {".jpg", ".jpeg", ".png", ".webp"}
        raw_files = [
            p for p in raw_dir.iterdir() if p.is_file() and p.suffix.lower() not in ignored_exts
        ]
        if not raw_files:
            return None, []
        thumb_files = [
            p for p in raw_dir.iterdir()
            if p.is_file() and p.suffix.lower() in thumb_exts
        ]
        return raw_files[0], thumb_files

    @staticmethod
    def _build_ffmpeg_convert_cmd(
        *,
        raw_file: Path,
        thumb_files: list[Path],
        final_file: Path,
        orig_index: int,
        title: str,
        playlist_folder: str,
        request: DownloadRequest,
        track_meta: dict[str, Any] | None,
    ) -> list[str]:
        """Build the ffmpeg CLI argument list for converting a raw track."""
        ext = request.audio_format
        bitrate = "320" if request.quality == "320" else "192"
        cmd: list[str] = ["ffmpeg", "-y", "-i", str(raw_file)]
        if thumb_files and ext == "mp3":
            cmd.extend(
                ["-i", str(thumb_files[0]), "-map", "0:a", "-map", "1:v", "-id3v2_version", "3"]
            )
        else:
            cmd.append("-vn")

        if ext == "mp3":
            cmd.extend(["-c:a", "libmp3lame", "-b:a", f"{bitrate}k"])
        elif ext == "m4a":
            cmd.extend(["-c:a", "aac", "-b:a", f"{bitrate}k"])
        else:
            cmd.extend(["-c:a", "copy"])

        cmd.extend(["-metadata", f"title={title}", "-metadata", f"track={orig_index}"])
        meta = track_meta or {}
        artist = str(
            meta.get("artist") or meta.get("uploader") or meta.get("channel") or ""
        ).strip()
        album = str(meta.get("album") or playlist_folder or "").strip()
        raw_date = _extract_release_date(meta)
        date_val = raw_date.strip()[:4] if raw_date else ""
        if artist:
            cmd.extend(["-metadata", f"artist={artist}"])
        if album:
            cmd.extend(["-metadata", f"album={album}"])
        if date_val:
            cmd.extend(["-metadata", f"date={date_val}"])
        cmd.append(str(final_file))
        return cmd

    def _convert_raw_track_with_ffmpeg(
        self,
        *,
        orig_index: int,
        title: str,
        playlist_folder: str,
        staging_dir: Path,
        temp_dir: Path,
        request: DownloadRequest,
        track_meta: dict[str, Any] | None = None,
    ) -> str | None:
        """Convert a staged raw audio stream to the target format under FFMPEG_CONCURRENCY."""
        raw_file, thumb_files = self._find_staged_track_files(temp_dir / f"track_{orig_index}")
        if raw_file is None:
            return None

        final_dir = staging_dir / playlist_folder
        final_dir.mkdir(parents=True, exist_ok=True)
        safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .") or f"Pista_{orig_index}"
        final_file = final_dir / f"{orig_index:02d} - {safe_title}.{request.audio_format}"
        cmd = self._build_ffmpeg_convert_cmd(
            raw_file=raw_file,
            thumb_files=thumb_files,
            final_file=final_file,
            orig_index=orig_index,
            title=title,
            playlist_folder=playlist_folder,
            request=request,
            track_meta=track_meta,
        )

        with self._ffmpeg_semaphore:
            try:
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )
            except subprocess.TimeoutExpired:
                return "FFmpeg error (timeout after 300s)"

        if res.returncode != 0:
            return f"FFmpeg error (exit {res.returncode})"
        try:
            if final_file.exists():
                raw_file.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("No se pudo eliminar archivo temporal %s: %s", raw_file, exc)
        return None

    def _run_cookie_free_pool(
        self,
        *,
        raw_entries: list[Any],
        request: DownloadRequest,
        metadata_by_index: dict[int, dict[str, Any]],
        metadata_by_pos: dict[int, dict[str, Any]],
        seen_archive_before: set[str],
        playlist_folder: str,
        playlist_id: Any,
        staging_dir: Path,
        temp_downloads_dir: Path,
        base_opts: dict[str, Any],
        is_cancelled: Callable[[], bool],
    ) -> dict[int, tuple[str, Any, TrackResult]]:
        """Run network downloads and FFmpeg conversions concurrently in two bounded pools."""
        results_by_idx: dict[int, tuple[str, Any, TrackResult]] = {}
        with (
            ThreadPoolExecutor(max_workers=self._network_workers) as net_pool,
            ThreadPoolExecutor(max_workers=self._ffmpeg_concurrency) as ff_pool,
        ):
            net_futures: dict[Any, int] = {}
            for idx, entry in enumerate(raw_entries, start=1):
                if is_cancelled():
                    raise CancelledDownloadError("Download cancelled by user.")
                fut = net_pool.submit(
                    self._process_cookie_free_item,
                    idx=idx,
                    entry=entry,
                    request=request,
                    metadata_by_index=metadata_by_index,
                    metadata_by_pos=metadata_by_pos,
                    seen_archive_before=seen_archive_before,
                    playlist_folder=playlist_folder,
                    playlist_id=playlist_id,
                    staging_dir=staging_dir,
                    base_opts=base_opts,
                    capture_logger=_YtdlpCaptureLogger(),
                    is_cancelled=is_cancelled,
                )
                net_futures[fut] = idx

            ff_futures: dict[Any, int] = {}
            for fut, idx in net_futures.items():
                outcome, payload, track_result = fut.result()
                results_by_idx[idx] = (outcome, payload, track_result)
                if outcome == "downloaded":
                    orig_index = _resolve_orig_index(request, idx)
                    track_meta = metadata_by_index.get(orig_index) or metadata_by_pos.get(idx) or {}
                    ff_fut = ff_pool.submit(
                        self._convert_raw_track_with_ffmpeg,
                        orig_index=orig_index,
                        title=track_result.title,
                        playlist_folder=playlist_folder,
                        staging_dir=staging_dir,
                        temp_dir=temp_downloads_dir,
                        request=request,
                        track_meta=track_meta,
                    )
                    ff_futures[ff_fut] = idx

            for ff_fut, idx in ff_futures.items():
                ff_err = ff_fut.result()
                if ff_err:
                    _, _, tr = results_by_idx[idx]
                    results_by_idx[idx] = (
                        "failed",
                        {"id": tr.track_id, "title": tr.title, "reason": ff_err},
                        TrackResult(
                            track_id=tr.track_id,
                            title=tr.title,
                            status="failed",
                            reason=ff_err,
                            url=tr.url,
                        ),
                    )
        return results_by_idx

    @staticmethod
    def _aggregate_cookie_free_manifest(
        results_by_idx: dict[int, tuple[str, Any, TrackResult]],
    ) -> DownloadManifest:
        """Aggregate indexed worker outcomes into an ordered DownloadManifest."""
        downloaded: list[str] = []
        skipped_archive: list[str] = []
        failed: list[dict[str, str]] = []
        tracks: list[TrackResult] = []
        for idx in sorted(results_by_idx):
            outcome, payload, track_result = results_by_idx[idx]
            tracks.append(track_result)
            if outcome == "downloaded":
                downloaded.append(payload)
            elif outcome == "skipped":
                skipped_archive.append(payload)
            else:
                failed.append(payload)
        return DownloadManifest(
            downloaded=tuple(downloaded),
            skipped_archive=tuple(skipped_archive),
            failed=tuple(failed),
            tracks=tuple(tracks),
        )

    def _download_playlist_cookie_free(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        staging_dir: Path,
        base_opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        seen_archive_before: set[str],
        is_cancelled: Callable[[], bool],
    ) -> DownloadManifest:
        """Producer-Consumer: network workers download raw audio to temp_downloads/, FFmpeg pool converts."""
        flat_info, raw_entries, flat_error = self._extract_playlist_entries(
            target_url=target_url,
            request=request,
            capture_logger=capture_logger,
        )
        if raw_entries is None:
            if flat_error:
                return DownloadManifest(
                    downloaded=(),
                    skipped_archive=(),
                    failed=({"id": "playlist", "reason": flat_error},),
                    tracks=(),
                )
            raise FatalDownloadError("Failed to extract playlist metadata.")

        metadata_by_index, metadata_by_pos = self._build_metadata_lookups(request.track_metadata)
        playlist_id = flat_info.get("id") if flat_info else None
        raw_pl_title = (flat_info.get("title") if flat_info else None) or "Playlist"
        playlist_folder = clean_track_title(str(raw_pl_title)) or str(raw_pl_title)

        temp_downloads_dir = staging_dir / "temp_downloads"
        temp_downloads_dir.mkdir(parents=True, exist_ok=True)
        try:
            results_by_idx = self._run_cookie_free_pool(
                raw_entries=raw_entries,
                request=request,
                metadata_by_index=metadata_by_index,
                metadata_by_pos=metadata_by_pos,
                seen_archive_before=seen_archive_before,
                playlist_folder=playlist_folder,
                playlist_id=playlist_id,
                staging_dir=staging_dir,
                temp_downloads_dir=temp_downloads_dir,
                base_opts=base_opts,
                is_cancelled=is_cancelled,
            )
        finally:
            shutil.rmtree(temp_downloads_dir, ignore_errors=True)

        return self._aggregate_cookie_free_manifest(results_by_idx)

    def _build_ytdlp_options(
        self,
        *,
        request: DownloadRequest,
        staging_dir: Path,
        archive_path: Path,
        state: dict[str, Any],
        stalled_flag: threading.Event,
        capture_logger: _YtdlpCaptureLogger,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        opts = build_ytdlp_options(
            request=request,
            staging_dir=staging_dir,
            archive_path=archive_path,
            progress_hook=self._make_progress_hook(
                state=state,
                stalled_flag=stalled_flag,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            ),
            logger=capture_logger,
        )
        opts["postprocessor_hooks"] = [
            self._make_postprocessor_hook(
                state=state,
                stalled_flag=stalled_flag,
                is_cancelled=is_cancelled,
            )
        ]
        return opts

    def _should_use_cookie_free_playlist(
        self,
        request: DownloadRequest,
        target_url: str,
    ) -> bool:
        if not request.is_playlist or request.selected_tracks:
            return False
        is_ytm = "music.youtube.com" in request.url.lower()
        if is_ytm and not request.track_metadata and self._get_cached_preview(target_url) is None:
            return True
        return bool(
            request.track_metadata
            and not is_ytm
            and any(isinstance(m, dict) and m.get("artist") for m in request.track_metadata)
        )

    def _download_single_ytmusic_track(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        staging_dir: Path,
        opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        is_cancelled: Callable[[], bool],
    ) -> DownloadManifest | None:
        meta0 = _first_track_metadata(request)
        title = str(meta0.get("title") or "").strip()
        artist = str(meta0.get("artist") or meta0.get("uploader") or "").strip()
        vid = str(meta0.get("id") or "track")
        if not title:
            flat_opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "extractor_args": {"youtube": {"player_client": ["android_vr", "ios"]}},
                "logger": capture_logger,
            }
            with self._ydl_factory(flat_opts) as ydl:
                single_info = ydl.extract_info(target_url, download=False)
            if isinstance(single_info, dict):
                title = clean_track_title(str(single_info.get("title") or "")) or str(
                    single_info.get("title") or ""
                )
                artist = str(single_info.get("artist") or single_info.get("uploader") or "").strip()
                vid = str(single_info.get("id") or vid)
        if not title:
            return None

        found_entry, err_reason = self._download_track_via_search(
            title=title,
            artist=artist,
            track_id=vid,
            orig_index=1,
            playlist_folder=None,
            playlist_id=None,
            staging_dir=staging_dir,
            base_opts=opts,
            capture_logger=capture_logger,
            is_cancelled=is_cancelled,
        )
        if found_entry is not None:
            return DownloadManifest(
                downloaded=(title,),
                skipped_archive=(),
                failed=(),
                tracks=(
                    TrackResult(
                        track_id=str(found_entry.get("id") or vid), title=title, status="downloaded"
                    ),
                ),
            )
        raise FatalDownloadError(err_reason or "Video unavailable")

    def _execute_download_strategy(
        self,
        *,
        target_url: str,
        request: DownloadRequest,
        staging_dir: Path,
        opts: dict[str, Any],
        capture_logger: _YtdlpCaptureLogger,
        seen_archive_before: set[str],
        state: dict[str, Any],
        stalled_flag: threading.Event,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
        failed: list[dict[str, str]],
    ) -> tuple[DownloadManifest | None, Any]:
        """Run cookie-free playlist, single YT Music track, or standard extraction."""
        if self._should_use_cookie_free_playlist(request, target_url):
            return (
                self._download_playlist_cookie_free(
                    target_url=target_url,
                    request=request,
                    staging_dir=staging_dir,
                    base_opts=opts,
                    capture_logger=capture_logger,
                    seen_archive_before=seen_archive_before,
                    is_cancelled=is_cancelled,
                ),
                None,
            )

        if "music.youtube.com" in target_url.lower():
            ytm_manifest = self._download_single_ytmusic_track(
                target_url=target_url,
                request=request,
                staging_dir=staging_dir,
                opts=opts,
                capture_logger=capture_logger,
                is_cancelled=is_cancelled,
            )
            if ytm_manifest is not None:
                return ytm_manifest, None

        info = self._extract_info_with_retries(
            target_url=target_url,
            request=request,
            opts=opts,
            capture_logger=capture_logger,
            stalled_flag=stalled_flag,
            touch_heartbeat=lambda: self._touch_heartbeat(state),
            is_cancelled=is_cancelled,
            failed=failed,
            on_progress=on_progress,
            staging_dir=staging_dir,
        )
        return None, info

    def _prepare_download_context(
        self,
        *,
        request: DownloadRequest,
        staging_dir: Path,
        archive_path: Path,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        """Initialize download state, capture logger, yt-dlp opts, and watchdog."""
        state = self._init_download_state()
        stalled_flag = threading.Event()
        stop_watchdog = threading.Event()
        capture_logger = _YtdlpCaptureLogger()
        opts = self._build_ytdlp_options(
            request=request,
            staging_dir=staging_dir,
            archive_path=archive_path,
            state=state,
            stalled_flag=stalled_flag,
            capture_logger=capture_logger,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
        self._start_watchdog(
            state=state,
            stalled_flag=stalled_flag,
            stop_watchdog=stop_watchdog,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )
        return {
            "state": state,
            "stalled_flag": stalled_flag,
            "stop_watchdog": stop_watchdog,
            "capture_logger": capture_logger,
            "opts": opts,
            "target_url": normalize_youtube_url(request.url),
        }

    def download(
        self,
        request: DownloadRequest,
        staging_dir: Path,
        archive_path: Path,
        on_progress: Callable[[ProgressSnapshot], None],
        is_cancelled: Callable[[], bool],
    ) -> DownloadManifest:
        """Download a single track or playlist into ``staging_dir``."""
        failed: list[dict[str, str]] = []
        seen_archive_before = self._read_archive_ids(archive_path)
        ctx = self._prepare_download_context(
            request=request, staging_dir=staging_dir, archive_path=archive_path,
            on_progress=on_progress, is_cancelled=is_cancelled,
        )
        try:
            early_manifest, info = self._execute_download_strategy(
                target_url=ctx["target_url"], request=request, staging_dir=staging_dir,
                opts=ctx["opts"], capture_logger=ctx["capture_logger"],
                seen_archive_before=seen_archive_before, state=ctx["state"],
                stalled_flag=ctx["stalled_flag"], on_progress=on_progress,
                is_cancelled=is_cancelled, failed=failed,
            )
            if early_manifest is not None:
                return early_manifest
        finally:
            ctx["stop_watchdog"].set()

        if is_cancelled():
            raise CancelledDownloadError("Download cancelled by user.")
        if info is None and not failed:
            raise FatalDownloadError("Failed to extract media information.")

        return self._build_manifest_from_info(
            info=info, request=request, capture_logger=ctx["capture_logger"],
            seen_archive_before=seen_archive_before, staging_dir=staging_dir,
            base_opts=ctx["opts"], is_cancelled=is_cancelled, failed=failed,
        )

    def _get_cached_preview(self, target_url: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._preview_cache_lock:
            cached = self._preview_cache.get(target_url)
            if cached is None:
                return None
            cached_at, cached_payload = cached
            if (now - cached_at) < self._preview_cache_ttl:
                self._preview_cache.move_to_end(target_url)
                return copy.deepcopy(cached_payload)
            del self._preview_cache[target_url]
        return None

    def _store_cached_preview(self, target_url: str, result: dict[str, Any]) -> None:
        now = time.monotonic()
        with self._preview_cache_lock:
            if target_url in self._preview_cache:
                del self._preview_cache[target_url]
            self._preview_cache[target_url] = (now, copy.deepcopy(result))
            while len(self._preview_cache) > self._preview_cache_max_entries:
                self._preview_cache.popitem(last=False)

    @staticmethod
    def _extract_preview_thumbnail(info: dict[str, Any], entries: list[Any]) -> str | None:
        thumbnail = _pick_thumbnail_url(info)
        if not thumbnail and entries and isinstance(entries[0], dict):
            thumbnail = _pick_thumbnail_url(entries[0])
        return thumbnail

    @staticmethod
    def _build_preview_tracks(entries: list[Any]) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        for idx, entry in enumerate(entries, start=1):
            if not isinstance(entry, dict):
                continue
            entry_thumb = _pick_thumbnail_url(entry)
            entry_id = entry.get("id") or f"track-{idx}"
            entry_url = (
                entry.get("webpage_url")
                or entry.get("url")
                or (f"https://www.youtube.com/watch?v={entry['id']}" if entry.get("id") else None)
            )
            track_item: dict[str, Any] = {
                "index": idx,
                "id": entry_id,
                "title": clean_track_title(str(entry.get("title") or f"Pista {idx}"))
                or f"Pista {idx}",
                "artist": str(
                    entry.get("artist") or entry.get("uploader") or entry.get("channel") or ""
                ),
                "url": entry_url,
                "duration": entry.get("duration"),
                "thumbnail": entry_thumb,
                "thumbnail_url": entry_thumb,
            }
            if entry.get("album"):
                track_item["album"] = str(entry["album"])
            release_date = _extract_release_date(entry)
            if release_date:
                track_item["release_date"] = release_date
            tracks.append(track_item)
        return tracks

    @staticmethod
    def _extract_preview_summary(
        info: dict[str, Any],
        entries: list[Any],
        is_playlist: bool,
    ) -> tuple[int, str, str]:
        """Extract (track_count, title, author) for a preview payload."""
        if is_playlist:
            track_count = int(info.get("playlist_count") or len(entries))
            title = clean_track_title(str(info.get("title") or "Playlist de YouTube")) or "Playlist de YouTube"
            author = str(
                info.get("uploader")
                or info.get("channel")
                or info.get("playlist_uploader")
                or "YouTube"
            )
            return track_count, title, author

        title = clean_track_title(str(info.get("title") or "Pista de YouTube")) or "Pista de YouTube"
        author = str(
            info.get("uploader")
            or info.get("channel")
            or info.get("artist")
            or "YouTube"
        )
        return 1, title, author

    def _build_preview_payload(self, info: dict[str, Any]) -> dict[str, Any]:
        """Build the normalized preview response dictionary from yt-dlp info."""
        entries_raw = info.get("entries")
        is_playlist = info.get("_type") == "playlist" or entries_raw is not None
        entries = [e for e in entries_raw if e is not None] if entries_raw is not None else []
        track_count, title, author = self._extract_preview_summary(info, entries, is_playlist)
        thumbnail = self._extract_preview_thumbnail(info, entries)
        tracks = self._build_preview_tracks(entries) if is_playlist else []

        result: dict[str, Any] = {
            "id": info.get("id"),
            "title": title,
            "author": author,
            "channel": author,
            "uploader": author,
            "thumbnail": thumbnail,
            "thumbnail_url": thumbnail,
            "track_count": track_count,
            "is_playlist": is_playlist,
            "duration": info.get("duration"),
            "tracks": tracks,
        }
        if info.get("album"):
            result["album"] = str(info["album"])
        release_date = _extract_release_date(info)
        if release_date:
            result["release_date"] = release_date
        return result

    def search_alternatives(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Search YouTube Music / YouTube for alternative tracks matching a query."""
        cleaned = _clean_search_title(query) or query.strip()
        if not cleaned:
            return []
        search_url = f"ytsearch{max(1, min(limit, 8))}:{cleaned}"
        flat_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "ignoreerrors": True,
        }
        try:
            with self._ydl_factory(flat_opts) as ydl:
                info = ydl.extract_info(search_url, download=False)
        except Exception:
            return []
        if not isinstance(info, dict):
            return []
        entries = info.get("entries") or []
        results: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = str(entry.get("id") or "").strip()
            if not vid:
                continue
            title = clean_track_title(str(entry.get("title") or "")) or str(entry.get("title") or vid)
            artist = str(entry.get("artist") or entry.get("uploader") or entry.get("channel") or "").strip()
            duration = entry.get("duration")
            thumb = _pick_thumbnail_url(entry)
            results.append(
                {
                    "id": vid,
                    "title": title,
                    "artist": artist,
                    "duration": duration,
                    "url": f"https://music.youtube.com/watch?v={vid}",
                    "thumbnail_url": thumb,
                }
            )
            if len(results) >= limit:
                break
        return results

    def preview(self, url: str, *, refresh: bool = False) -> dict[str, Any]:
        """Extract metadata for a YouTube video or playlist without downloading.

        Results are cached in memory for ``preview_cache_ttl`` seconds (up to
        ``preview_cache_max_entries`` entries) unless ``refresh=True`` is passed.
        """
        target_url = normalize_youtube_url(url)
        cache_enabled = self._preview_cache_ttl > 0 and self._preview_cache_max_entries > 0
        if cache_enabled and not refresh:
            cached = self._get_cached_preview(target_url)
            if cached is not None:
                return cached

        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
        }
        with self._ydl_factory(opts) as ydl:
            info = ydl.extract_info(target_url, download=False)

        if not isinstance(info, dict):
            raise FatalDownloadError("No se pudieron obtener metadatos de la URL.")

        result = self._build_preview_payload(info)
        if cache_enabled:
            self._store_cached_preview(target_url, result)
        return result

    @staticmethod
    def _build_rescue_search_opts(
        *,
        staging_dir: Path,
        playlist_folder: str,
        orig_index: int,
        base_opts: dict[str, Any],
    ) -> dict[str, Any]:
        """Build yt-dlp options for rescuing an unavailable track via ytsearch5:."""
        search_opts = {
            k: v
            for k, v in base_opts.items()
            if k not in {"playlist_items", "ignoreerrors"}
        }
        search_opts["noplaylist"] = True
        search_opts["ignoreerrors"] = True
        search_opts["max_downloads"] = 1
        search_opts["match_filter"] = _build_yt_search_match_filter()
        search_opts["outtmpl"] = str(
            staging_dir / playlist_folder / f"{orig_index:02d} - %(title)s.%(ext)s"
        )
        return search_opts

    def _rescue_unavailable_track(
        self,
        *,
        meta: dict[str, Any],
        real_title: str,
        orig_index: int,
        playlist_folder: str,
        playlist_id: Any = None,
        staging_dir: Path,
        base_opts: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Attempt to rescue an UNAVAILABLE_VIDEO track via standard YouTube ytsearch5:."""
        artist = str(
            meta.get("artist") or meta.get("uploader") or meta.get("channel") or ""
        ).strip()
        search_title = _clean_search_title(real_title) or real_title.strip()
        query = f"{artist} - {search_title} audio" if artist else f"{search_title} audio"
        search_url = f"ytsearch5:{query}"
        search_opts = self._build_rescue_search_opts(
            staging_dir=staging_dir,
            playlist_folder=playlist_folder,
            orig_index=orig_index,
            base_opts=base_opts,
        )

        for use_cookies in (True, False):
            attempt_opts = dict(search_opts)
            if not use_cookies:
                attempt_opts.pop("cookiesfrombrowser", None)
            try:
                with self._ydl_factory(attempt_opts) as ydl:
                    search_info = ydl.extract_info(search_url, download=True)
            except CancelledDownloadError:
                raise
            except Exception as exc:  # noqa: BLE001
                if (
                    use_cookies
                    and attempt_opts.get("cookiesfrombrowser") is not None
                    and _is_cookie_lock_error(exc)
                ):
                    logger.warning(
                        "Aviso: Windows bloqueó la lectura de cookies de Brave en rescate (%s). Continuando sin ellas.",
                        exc,
                    )
                    continue
                return None

            if not isinstance(search_info, dict):
                return None
            if playlist_id and search_info.get("id") == playlist_id:
                return None
            return self._extract_first_search_entry(search_info, playlist_id)
        return None

    @staticmethod
    def _read_archive_ids(archive_path: Path) -> set[str]:
        if not archive_path.exists():
            return set()
        ids: set[str] = set()
        for line in archive_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2:
                ids.add(parts[1])
        return ids
