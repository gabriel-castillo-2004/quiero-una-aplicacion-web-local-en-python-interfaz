"""Offline unit tests for storage_manager, media_integrity, resilience_guard, and library_curator."""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.models import TrackResult
from yt_music_dl.services.library_curator import LibraryCurator
from yt_music_dl.services.media_integrity import MediaIntegrityService
from yt_music_dl.services.resilience_guard import ResilienceGuard
from yt_music_dl.services.storage_manager import (
    InsufficientDiskSpaceError,
    StorageManager,
    UnsafePathError,
)
from yt_music_dl.validation import ValidationError


def test_storage_manager_traversal_disk_space_and_orphan_parts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mgr = StorageManager(min_free_mb=100.0, orphan_max_age_s=60.0)
    base = tmp_path / "downloads"
    base.mkdir()

    assert mgr.sanitize_name("Track: One? / Live*")
    safe = mgr.resolve_safe_path(base, "Playlist/01 - Song.mp3")
    assert base.resolve() in safe.parents

    with pytest.raises(UnsafePathError):
        mgr.resolve_safe_path(base, "../outside/evil.mp3")
    with pytest.raises(UnsafePathError):
        mgr.resolve_safe_path(base, tmp_path / "other" / "evil.mp3")

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: SimpleNamespace(total=10**9, used=999_000_000, free=10 * 1024 * 1024),
    )
    with pytest.raises(InsufficientDiskSpaceError):
        mgr.verify_free_space(base)

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: SimpleNamespace(total=10**9, used=100_000_000, free=500 * 1024 * 1024),
    )
    assert mgr.verify_free_space(base) == 500 * 1024 * 1024

    now = time.time()
    stale_part = base / "stale.mp3.part"
    stale_part.write_bytes(b"partial")
    fresh_part = base / "fresh.mp3.part"
    fresh_part.write_bytes(b"partial")
    valid_mp3 = base / "ok.mp3"
    valid_mp3.write_bytes(b"ID3test")

    import os

    os.utime(stale_part, (now - 120.0, now - 120.0))
    os.utime(fresh_part, (now - 5.0, now - 5.0))

    removed = mgr.cleanup_orphan_parts(base, now=now)
    assert removed == [stale_part.resolve()]
    assert not stale_part.exists()
    assert fresh_part.exists()
    assert valid_mp3.exists()


def test_media_integrity_validates_headers_and_marks_corrupt_pending(tmp_path: Path) -> None:
    svc = MediaIntegrityService(min_bytes=4)
    db = SqlitePersistenceAdapter(tmp_path / "app.db")

    good_mp3 = tmp_path / "good.mp3"
    good_mp3.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
    res_good = svc.verify_track(good_mp3)
    assert res_good.ok is True
    assert good_mp3.exists()

    good_m4a = tmp_path / "good.m4a"
    good_m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
    assert svc.verify_track(good_m4a).ok is True

    corrupt_mp3 = tmp_path / "corrupt.mp3"
    corrupt_mp3.write_bytes(b"NOT_AUDIO_HTML")
    res_bad = svc.verify_and_mark_pending(
        corrupt_mp3,
        db,
        job_id="job-1",
        track_index=2,
        video_id="vid2",
        title="Corrupt Track",
        url="https://www.youtube.com/watch?v=vid2",
        dest_dir=str(tmp_path),
        audio_format="mp3",
    )
    assert res_bad.ok is False
    assert res_bad.removed is True
    assert res_bad.retry_pending is True
    assert not corrupt_mp3.exists()

    rows = [r for r in db.list_queue_items() if r.get("job_id") == "job-1"]
    assert len(rows) == 1
    assert rows[0]["status"] == "PENDING"
    assert rows[0]["error_category"] == "CORRUPT_MEDIA"


def test_resilience_guard_url_domain_backoff_and_track_isolation() -> None:
    delays: list[float] = []
    guard = ResilienceGuard(
        max_attempts=3, base_delay_s=1.0, max_delay_s=8.0, sleep_fn=delays.append
    )

    assert "youtube.com" in guard.validate_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert "music.youtube.com" in guard.validate_url(
        "https://music.youtube.com/playlist?list=PL123"
    )
    with pytest.raises(ValidationError):
        guard.validate_url("https://evil-youtube.com/watch?v=123")
    with pytest.raises(ValidationError):
        guard.validate_url("https://youtube.com.attacker.org/watch?v=123")

    attempts = 0

    def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("HTTP Error 429: Too Many Requests")
        return "ok"

    assert guard.run_with_backoff(_flaky) == "ok"
    assert delays == [1.0, 2.0]

    def _unavailable() -> TrackResult:
        raise RuntimeError("Video unavailable")

    isolated = guard.run_isolated_track(
        _unavailable, track_index=4, track_id="v4", track_title="Unavailable Song"
    )
    assert isolated.status == "failed"
    assert isolated.track_id == "v4"
    assert "unavailable" in (isolated.reason or "").lower()


def test_library_curator_reconciles_disk_corrupt_and_sqlite(tmp_path: Path) -> None:
    fs = LocalFileSystemAdapter()
    db = SqlitePersistenceAdapter(tmp_path / "lib.db")
    curator = LibraryCurator(integrity=MediaIntegrityService(min_bytes=4))

    pl_dir = tmp_path / "My Playlist"
    pl_dir.mkdir()
    (pl_dir / "01 - Track One.mp3").write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
    (pl_dir / "02 - Corrupt Track.mp3").write_bytes(b"GARBAGE")
    db.record_downloaded_ids(
        ["v1", "v2"], audio_format="mp3"
    )  # Even if in SQLite, corrupt file on disk must be retried!

    tracks = [
        {"index": 1, "id": "v1", "title": "Track One", "url": "https://youtube.com/watch?v=v1"},
        {"index": 2, "id": "v2", "title": "Corrupt Track", "url": "https://youtube.com/watch?v=v2"},
        {"index": 3, "id": "v3", "title": "Missing Track", "url": "https://youtube.com/watch?v=v3"},
    ]
    res = curator.reconcile_playlist_missing(
        tracks,
        pl_dir,
        fs,
        persistence=db,
        audio_format="mp3",
        verify_integrity=True,
    )
    assert res["present_count"] == 1
    assert res["corrupt_removed"] == ["02 - Corrupt Track.mp3"]
    assert res["missing_indices"] == [2, 3]
    assert not (pl_dir / "02 - Corrupt Track.mp3").exists()
