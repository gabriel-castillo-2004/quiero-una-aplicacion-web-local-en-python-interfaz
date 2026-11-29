"""System, UI, health, and OS folder-helper Blueprint."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import shutil
import sys

from flask import Blueprint, Flask, Response, jsonify, render_template, request

from yt_music_dl.adapters.ytdlp_adapter import _check_ytdlp_status
from yt_music_dl.ports import FileSystemPort, PreflightPort
from yt_music_dl.validation import ValidationError, validate_destination_dir


def _open_folder_via_app_module(dest_path: Path) -> None:
    """Open a directory using OS primitives referenced on yt_music_dl.app."""
    app_mod = sys.modules.get("yt_music_dl.app")
    if app_mod is not None:
        platform = app_mod.sys.platform
        if platform == "win32":
            app_mod.os.startfile(str(dest_path))
        elif platform == "darwin":
            app_mod.subprocess.Popen(["open", str(dest_path)])
        else:
            app_mod.subprocess.Popen(["xdg-open", str(dest_path)])
        return

    import os
    import subprocess

    if sys.platform == "win32":
        os.startfile(str(dest_path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(dest_path)])
    else:
        subprocess.Popen(["xdg-open", str(dest_path)])


def create_system_blueprint(
    *,
    app_ref: Flask,
    fs: FileSystemPort,
    preflight: PreflightPort,
    csrf_token: str,
) -> Blueprint:
    """Build the Blueprint for root UI, health diagnostics, and directory helpers."""
    bp = Blueprint("system", __name__)

    @bp.get("/")
    def index() -> str:
        return render_template("index.html", csrf_token=csrf_token)

    @bp.get("/favicon.ico")
    def favicon_ico() -> Response:
        return app_ref.send_static_file("favicon.svg")

    @bp.get("/health")
    def liveness_health() -> tuple[Response, int]:
        check = preflight.check_ffmpeg()
        available = bool(check.get("available"))
        return (
            jsonify(
                {
                    "status": "ok",
                    "ffmpeg_available": available,
                    "details": check,
                }
            ),
            200,
        )

    @bp.get("/api/health")
    def health() -> tuple[Response, int]:
        check = preflight.check_ffmpeg()
        ffmpeg_available = bool(check.get("available"))

        ytdlp_checker = getattr(preflight, "check_ytdlp", None)
        ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()
        ytdlp_available = bool(ytdlp_info.get("available"))
        ytdlp_version = ytdlp_info.get("version")

        raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
        dest_writable = False
        dest_error: str | None = None
        resolved_dest_str = str(raw_dest)
        try:
            resolved_dest = fs.resolve_dir(str(raw_dest))
            resolved_dest_str = str(resolved_dest)
            fs.ensure_writable(resolved_dest)
            dest_writable = True
        except Exception as exc:
            dest_error = str(exc)

        all_ok = ffmpeg_available and ytdlp_available and dest_writable
        details = {
            **check,
            "yt_dlp": ytdlp_info,
            "download_dir": {
                "path": resolved_dest_str,
                "writable": dest_writable,
                "error": dest_error,
            },
        }
        return (
            jsonify(
                {
                    "status": "ok" if all_ok else "degraded",
                    "ffmpeg_available": ffmpeg_available,
                    "yt_dlp_available": ytdlp_available,
                    "yt_dlp_version": ytdlp_version,
                    "download_dir": resolved_dest_str,
                    "download_dir_writable": dest_writable,
                    "details": details,
                }
            ),
            200 if all_ok else 503,
        )

    @bp.get("/api/health/diagnostics")
    def health_diagnostics() -> tuple[Response, int]:
        ffmpeg_info = preflight.check_ffmpeg()
        ytdlp_checker = getattr(preflight, "check_ytdlp", None)
        ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()

        raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
        disk_path = Path(raw_dest)
        try:
            disk_path = fs.resolve_dir(str(raw_dest))
        except Exception:
            pass
        while not disk_path.exists() and disk_path.parent != disk_path:
            disk_path = disk_path.parent
        if not disk_path.exists():
            disk_path = Path.cwd()

        usage = shutil.disk_usage(str(disk_path))
        return (
            jsonify(
                {
                    "yt_dlp": ytdlp_info,
                    "yt_dlp_version": ytdlp_info.get("version"),
                    "ffmpeg": ffmpeg_info,
                    "disk_free_bytes": int(usage.free),
                    "disk_total_bytes": int(usage.total),
                    "disk": {
                        "path": str(disk_path),
                        "free_bytes": int(usage.free),
                        "total_bytes": int(usage.total),
                        "used_bytes": int(usage.used),
                    },
                }
            ),
            200,
        )

    @bp.get("/api/default-dir")
    def default_dir() -> tuple[Response, int]:
        return jsonify({"default_dir": str(fs.default_music_dir())}), 200

    @bp.post("/api/open-folder")
    def open_folder() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())
        try:
            dest_path = validate_destination_dir(str(raw_dest), fs)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            _open_folder_via_app_module(dest_path)
        except Exception as exc:
            return jsonify({"error": f"No se pudo abrir la carpeta: {exc}"}), 500
        return jsonify({"opened": str(dest_path)}), 200

    @bp.post("/api/pick-folder")
    def pick_folder() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        initial_dir = str(payload.get("initial_dir") or fs.default_music_dir())
        try:
            import _tkinter

            tcl_error_cls: type[BaseException] = _tkinter.TclError
        except Exception:
            tcl_error_cls = Exception

        root = None
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            chosen = filedialog.askdirectory(
                initialdir=initial_dir if Path(initial_dir).is_dir() else str(fs.default_music_dir()),
                title="Seleccionar carpeta de destino",
            )
        except (ImportError, tcl_error_cls, Exception):
            return (
                jsonify(
                    {
                        "error": (
                            "El selector nativo de carpetas no está disponible en este entorno. "
                            "Escribe la ruta de destino manualmente."
                        )
                    }
                ),
                501,
            )
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

        if not chosen:
            return jsonify({"cancelled": True}), 200
        return jsonify({"selected_dir": str(Path(chosen))}), 200

    @bp.post("/api/validate-dirs")
    def validate_dirs() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_paths = payload.get("paths") or []
        valid: list[str] = []
        if isinstance(raw_paths, list):
            for raw in raw_paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                try:
                    resolved = fs.resolve_dir(raw)
                    if resolved.is_dir():
                        valid.append(str(resolved))
                except Exception:
                    continue
        return jsonify({"valid": valid}), 200

    return bp
