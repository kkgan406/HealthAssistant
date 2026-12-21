"""Export the FastAPI operations consumed by the user-facing web application."""

import argparse
import json
from pathlib import Path
from typing import Any

from healthassist.main import create_app

WEB_PATHS = (
    "/api/v1/knowledge/answer",
    "/api/v1/evidence/{evidence_id}",
    "/api/v1/conversations",
    "/api/v1/conversations/{thread_id}/messages",
    "/api/v1/conversations/{thread_id}/messages/{request_id}/rating",
    "/api/v1/conversations/{thread_id}/messages/{request_id}/issue",
    "/api/v1/conversations/{thread_id}/messages/{request_id}/handoff",
    "/api/v1/consents/{scope}",
    "/api/v1/profile",
    "/api/v1/admin/knowledge",
    "/api/v1/admin/knowledge/{document_id}",
    "/api/v1/admin/knowledge/{document_id}/actions",
    "/api/v1/admin/model-control",
    "/api/v1/admin/model-control/events",
    "/api/v1/admin/metrics",
    "/api/v1/admin/audit/knowledge",
)
SCHEMA_PREFIX = "#/components/schemas/"


def export_contract() -> dict[str, Any]:
    spec = create_app().openapi()
    paths = {path: spec["paths"][path] for path in WEB_PATHS}
    schemas: dict[str, Any] = {}

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith(SCHEMA_PREFIX):
                name = reference.removeprefix(SCHEMA_PREFIX)
                if name not in schemas:
                    schemas[name] = spec["components"]["schemas"][name]
                    visit(schemas[name])
            for child in value.values():
                visit(child)

    visit(paths)
    return {
        "openapi": spec["openapi"],
        "info": spec["info"],
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": spec["components"]["securitySchemes"],
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(export_contract(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
