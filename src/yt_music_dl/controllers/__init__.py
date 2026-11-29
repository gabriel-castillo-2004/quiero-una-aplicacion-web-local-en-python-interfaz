"""Modular Flask Blueprints for yt_music_dl HTTP and SSE endpoints."""

from __future__ import annotations

from flask import Flask

from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.controllers.downloads_controller import create_downloads_blueprint
from yt_music_dl.controllers.library_controller import create_library_blueprint
from yt_music_dl.controllers.preview_controller import create_preview_blueprint
from yt_music_dl.controllers.system_controller import create_system_blueprint
from yt_music_dl.controllers.telemetry_controller import create_telemetry_blueprint
from yt_music_dl.job_manager import JobManager
from yt_music_dl.ports import EventBusPort, FileSystemPort, PreflightPort


def register_blueprints(
    app: Flask,
    *,
    job_manager: JobManager,
    event_bus: EventBusPort,
    fs: FileSystemPort,
    preflight: PreflightPort,
    preview_adapter: YtDlpAdapter,
    csrf_token: str,
) -> None:
    """Register all domain Blueprints on the Flask application."""
    app.register_blueprint(
        create_system_blueprint(
            app_ref=app,
            fs=fs,
            preflight=preflight,
            csrf_token=csrf_token,
        )
    )
    app.register_blueprint(create_telemetry_blueprint(job_manager=job_manager, fs=fs))
    app.register_blueprint(
        create_library_blueprint(
            job_manager=job_manager,
            fs=fs,
            preview_adapter=preview_adapter,
        )
    )
    app.register_blueprint(
        create_preview_blueprint(
            job_manager=job_manager,
            preview_adapter=preview_adapter,
        )
    )
    app.register_blueprint(
        create_downloads_blueprint(
            job_manager=job_manager,
            event_bus=event_bus,
            fs=fs,
        )
    )
