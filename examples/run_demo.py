"""Run the built web application with an isolated, temporary synthetic database."""

import argparse
from datetime import UTC, datetime
from os import environ
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from uuid import UUID

import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import URL, create_engine

from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.main import create_app
from healthassist.m2_evaluation import FixtureOrderPlanner
from healthassist.query_limits import QueryRateLimiter
from healthassist.seed_orders import seed_demo_orders

ROOT = Path(__file__).resolve().parents[1]
DEMO_SUBJECTS = {
    "user_a": UUID(int=1),
    "user_b": UUID(int=2),
    "reviewer": UUID(int=3),
    "operator": UUID(int=4),
}


def prepare_database(database: Path) -> str:
    database.touch(exist_ok=False)
    url = URL.create("sqlite", database=database.resolve().as_posix())
    engine = create_engine(url)
    now = datetime.now(UTC)
    try:
        with engine.connect() as connection:
            config = Config(str(ROOT / "alembic.ini"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        seed_demo_orders(engine, now)
        draft = KnowledgeDraft.model_validate_json(
            (ROOT / "examples" / "knowledge-demo.json").read_bytes()
        )
        document = import_draft(engine, draft)
        for status in (PublicationStatus.REVIEWED, PublicationStatus.PUBLISHED):
            change_status(engine, document, status, now)
    finally:
        engine.dispose()
    return url.render_as_string()


def build_demo(
    database: Path, dist: Path, *, query_limiter: QueryRateLimiter | None = None
) -> tuple[FastAPI, dict[str, str]]:
    entry = dist / "index.html"
    assets = dist / "assets"
    if not entry.is_file() or not assets.is_dir():
        raise FileNotFoundError("请先执行 npm run build 生成前端产物。")

    database_url = prepare_database(database)
    tokens = {role: token_urlsafe(32) for role in DEMO_SUBJECTS}
    app = create_app(
        database_url=database_url,
        order_database_url=database_url,
        identity=DemoIdentity(
            {subject: tokens[role] for role, subject in DEMO_SUBJECTS.items()}
        ),
        message_key=Fernet.generate_key(),
        profile_key=Fernet.generate_key(),
        knowledge_reviewers={DEMO_SUBJECTS["reviewer"]},
        operations_admins={DEMO_SUBJECTS["operator"]},
        order_planner=FixtureOrderPlanner(),
        query_limiter=query_limiter,
    )

    @app.get("/", include_in_schema=False)
    @app.get("/admin", include_in_schema=False)
    def web_entry() -> FileResponse:
        return FileResponse(entry, headers={"Cache-Control": "no-store"})

    app.mount("/assets", StaticFiles(directory=assets))
    return app, tokens


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 必须在 1 到 65535 之间")

    with TemporaryDirectory(prefix="healthassist-demo-") as directory:
        workspace = Path(directory)
        try:
            app, tokens = build_demo(
                workspace / "demo.sqlite3",
                ROOT / "frontend/dist",
                query_limiter=QueryRateLimiter.from_environment(environ),
            )
        except FileNotFoundError as error:
            parser.exit(1, f"{error}\n")
        credentials = workspace / "demo-tokens.txt"
        credentials.write_text(
            "\n".join(f"{role}={token}" for role, token in tokens.items()) + "\n",
            encoding="utf-8",
        )
        print(f"用户端：http://127.0.0.1:{args.port}/", flush=True)
        print(f"后台：http://127.0.0.1:{args.port}/admin", flush=True)
        print(f"本次演示令牌文件：{credentials}", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
