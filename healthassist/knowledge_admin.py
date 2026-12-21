import argparse
from datetime import UTC, datetime
from functools import partial
from os import environ
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.knowledge import (
    PUBLICATION_TARGETS,
    KnowledgeConflict,
    KnowledgeDraft,
    KnowledgeNotFound,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_models import configured_embedder
from healthassist.knowledge_semantic import (
    SemanticUnavailable,
    index_document,
    require_ready_index,
)
from healthassist.model_control import ModelControl, ModelDisabled


def main() -> None:
    parser = argparse.ArgumentParser(description="管理本地知识版本")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("import", help="导入草稿").add_argument("manifest", type=Path)
    commands.add_parser("index", help="生成向量索引").add_argument(
        "document_id", type=UUID
    )
    for name in PUBLICATION_TARGETS:
        commands.add_parser(name).add_argument("document_id", type=UUID)
    args = parser.parse_args()
    database_url = environ.get("HEALTHASSIST_DATABASE_URL")
    if not database_url:
        parser.error("请配置 HEALTHASSIST_DATABASE_URL")

    try:
        engine = create_engine(database_url)
        try:
            if args.command == "import":
                document = KnowledgeDraft.model_validate_json(
                    args.manifest.read_bytes()
                )
                print(import_draft(engine, document))
            elif args.command == "index":
                embedder = configured_embedder(environ)
                if embedder is None:
                    parser.error("请配置知识向量模型")
                count = index_document(
                    engine,
                    args.document_id,
                    embedder,
                    model_control=ModelControl(engine),
                )
                print(f"{args.document_id} {count}")
            else:
                target = PUBLICATION_TARGETS[args.command]
                embedder = (
                    configured_embedder(environ)
                    if target is PublicationStatus.PUBLISHED
                    else None
                )
                check_index = (
                    partial(require_ready_index, model_id=embedder.model_id)
                    if embedder is not None
                    else None
                )
                change_status(
                    engine,
                    args.document_id,
                    target,
                    datetime.now(UTC),
                    check_index=check_index,
                )
                print(f"{args.document_id} {target.value}")
        finally:
            engine.dispose()
    except (OSError, ValidationError):
        parser.exit(1, "无法读取知识清单或清单格式无效\n")
    except KnowledgeNotFound:
        parser.exit(1, "知识版本不存在\n")
    except KnowledgeConflict as error:
        parser.exit(1, f"{error}\n")
    except ModelDisabled:
        parser.exit(1, "模型停用或控制状态不可用，索引结果未写入\n")
    except (ValueError, SemanticUnavailable):
        parser.exit(1, "知识向量服务暂不可用或配置无效\n")
    except SQLAlchemyError:
        parser.exit(1, "知识数据库暂不可用\n")


if __name__ == "__main__":
    main()
