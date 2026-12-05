"""Flask application factory, local security middleware, and Waitress entrypoint."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import (
    SystemPreflightAdapter,
    YtDlpAdapter,
    _check_ytdlp_status,
)
from yt_music_dl.controllers import register_blueprints
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.ports import EventBusPort, FileSystemPort, PreflightPort

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_LOGGER = logging.getLogger(__name__)


def _is_valid_local_host(host_header: str | None) -> bool:
    if not host_header:
        return False
    hostname = host_header.split(":", 1)[0].strip().lower()
    return hostname in ALLOWED_LOCAL_HOSTS


def _is_same_origin(origin_header: str | None, host_header: str | None) -> bool:
    if not origin_header:
        return True
    if not host_header:
        return False
    parsed = urlparse(origin_header)
    return parsed.netloc.lower() == host_header.lower()


def _run_startup_preflight(app: Flask, preflight: PreflightPort) -> dict[str, Any]:
    ffmpeg_info = preflight.check_ffmpeg()
    ytdlp_checker = getattr(preflight, "check_ytdlp", None)
    ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()
    summary = {
        "ffmpeg": bool(ffmpeg_info.get("ffmpeg", ffmpeg_info.get("available"))),
        "ffprobe": bool(ffmpeg_info.get("ffprobe", ffmpeg_info.get("available"))),
        "yt_dlp": bool(ytdlp_info.get("available")),
        "yt_dlp_in_path": bool(ytdlp_info.get("path") or shutil.which("yt-dlp")),
    }
    missing = [name for name in ("ffmpeg", "ffprobe") if not summary[name]]
    if not summary["yt_dlp"]:
        missing.append("yt-dlp")
    if missing:
        app.logger.warning(
            "Dependencias faltantes al iniciar yt-music-dl: %s",
            ", ".join(missing),
        )
    return summary


def _register_security_middleware(app: Flask, token: str) -> None:
    """Attach local Host, Origin, and CSRF validation to the Flask app."""

    @app.before_request
    def _enforce_local_security() -> Response | tuple[Response, int] | None:
        host_header = request.headers.get("Host")
        if host_header and not _is_valid_local_host(host_header):
            return jsonify({"error": "Invalid Host header"}), 403

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if not _is_same_origin(origin, host_header):
                return jsonify({"error": "Cross-origin request rejected"}), 403
            if not secrets.compare_digest(request.headers.get("X-CSRF-Token", ""), token):
                return jsonify({"error": "Invalid CSRF token"}), 403
        return None


def create_app(
    *,
    job_manager: JobManager,
    event_bus: EventBusPort,
    fs: FileSystemPort,
    preflight: PreflightPort,
    csrf_token: str | None = None,
    preview_adapter: YtDlpAdapter | None = None,
) -> Flask:
    """Construct and configure the Flask application without global side effects."""
    app = Flask(__name__, template_folder="templates")
    token = csrf_token or secrets.token_hex(24)
    app.config["CSRF_TOKEN"] = token
    app.config["STARTUP_PREFLIGHT"] = _run_startup_preflight(app, preflight)

    _register_security_middleware(app, token)

    register_blueprints(
        app,
        job_manager=job_manager,
        event_bus=event_bus,
        fs=fs,
        preflight=preflight,
        preview_adapter=preview_adapter or YtDlpAdapter(),
        csrf_token=token,
    )
    return app


def _trigger_ytdlp_auto_update() -> None:
    """Launch a non-blocking background yt-dlp upgrade via pip with an explicit timeout."""

    def _run_upgrade() -> None:
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
                check=False,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            _LOGGER.warning("No se pudo iniciar la actualización automática de yt-dlp: %s", exc)

    threading.Thread(
        target=_run_upgrade,
        name="ytdlp-auto-update",
        daemon=True,
    ).start()


def _parse_int_env(
    raw: str,
    default: int,
    *,
    name: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Parse an integer environment value with optional bounds and safe fallback."""
    try:
        value = int(raw)
    except ValueError:
        _LOGGER.warning("Valor inválido para %s=%r; usando %d", name, raw, default)
        value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _create_runtime_job_manager(
    *,
    fs: FileSystemPort,
    downloader: YtDlpAdapter,
    event_bus: InMemoryEventBus,
) -> JobManager:
    """Build the runtime JobManager backed by local SQLite persistence."""
    staging_root = Path(tempfile.gettempdir()) / "yt_music_dl_staging"
    store_path = Path(
        os.environ.get("YT_MUSIC_DL_STATE_DB", str(Path.home() / ".yt_music_dl" / "state.db"))
    )
    store = SqlitePersistenceAdapter(store_path)
    max_workers = _parse_int_env(
        os.environ.get("YT_MUSIC_DL_MAX_WORKERS", "2"),
        2,
        name="YT_MUSIC_DL_MAX_WORKERS",
        minimum=1,
        maximum=6,
    )
    return JobManager(
        downloader=downloader,
        fs=fs,
        event_bus=event_bus,
        staging_root=staging_root,
        store=store,
        max_workers=max_workers,
    )


def main() -> None:
    """Start the local Waitress server strictly bound to 127.0.0.1."""
    from waitress import serve

    _trigger_ytdlp_auto_update()

    fs = LocalFileSystemAdapter()
    preflight = SystemPreflightAdapter()
    downloader = YtDlpAdapter()
    event_bus = InMemoryEventBus()
    job_manager = _create_runtime_job_manager(
        fs=fs,
        downloader=downloader,
        event_bus=event_bus,
    )
    app = create_app(
        job_manager=job_manager,
        event_bus=event_bus,
        fs=fs,
        preflight=preflight,
        preview_adapter=downloader,
    )
    host = os.environ.get("HOST", "127.0.0.1")
    port = _parse_int_env(
        os.environ.get("PORT", "8081"),
        8081,
        name="PORT",
        minimum=1,
        maximum=65535,
    )
    try:
        serve(app, host=host, port=port)
    finally:
        job_manager.shutdown()


if __name__ == "__main__":
    main()
