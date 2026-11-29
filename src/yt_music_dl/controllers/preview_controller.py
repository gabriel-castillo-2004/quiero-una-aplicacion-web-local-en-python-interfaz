"""URL inspection / metadata preview Blueprint."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, Response, jsonify, request

from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.job_manager import JobManager
from yt_music_dl.validation import ValidationError, validate_youtube_url


def create_preview_blueprint(
    *,
    job_manager: JobManager,
    preview_adapter: YtDlpAdapter,
) -> Blueprint:
    """Build the Blueprint for inspecting YouTube URLs and playlists."""
    bp = Blueprint("preview", __name__)

    @bp.post("/api/inspect")
    @bp.post("/api/preview")
    def preview_url() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_url = payload.get("url", "")
        raw_format = str(payload.get("format", "mp3")).strip().lower()
        refresh = bool(payload.get("refresh", False))
        try:
            clean_url = validate_youtube_url(raw_url)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            metadata = preview_adapter.preview(clean_url, refresh=refresh)
        except Exception as exc:
            return jsonify({"error": f"No se pudo obtener la vista previa: {exc}"}), 422

        get_ids_fn = getattr(job_manager, "get_downloaded_ids", None)
        known_ids: set[str] = (
            get_ids_fn(audio_format=raw_format) if callable(get_ids_fn) else set()
        )
        tracks = metadata.get("tracks")
        if isinstance(tracks, list):
            for track in tracks:
                if isinstance(track, dict):
                    tid = track.get("id")
                    track["already_downloaded"] = bool(tid and str(tid) in known_ids)
        if metadata.get("id"):
            metadata["already_downloaded"] = str(metadata["id"]) in known_ids

        resp = jsonify(metadata)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return resp, 200

    return bp
