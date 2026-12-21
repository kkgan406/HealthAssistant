from pathlib import Path

import pytest

from examples.run_demo import build_demo


def test_missing_frontend_is_reported_before_creating_database(tmp_path: Path) -> None:
    database = tmp_path / "demo.sqlite3"
    with pytest.raises(FileNotFoundError, match="npm run build"):
        build_demo(database, tmp_path / "dist")
    assert not database.exists()


def test_existing_database_is_left_untouched(tmp_path: Path) -> None:
    database = tmp_path / "existing.sqlite3"
    database.write_bytes(b"existing data")
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>Demo</title>", encoding="utf-8")

    with pytest.raises(FileExistsError):
        build_demo(database, dist)
    assert database.read_bytes() == b"existing data"
