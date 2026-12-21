"""Run a read-only platform-token and role check against a test deployment."""

import argparse
import json
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import UUID

import httpx

ROLES = ("user", "reviewer", "operator")
CONSENT = "/api/v1/consents/order_personalization"
REVIEW = "/api/v1/admin/knowledge?limit=1"
METRICS = "/api/v1/admin/metrics"


def validate_origin(value: str) -> str:
    url = urlsplit(value)
    port = url.port
    secure = url.scheme == "https" or (
        url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
    )
    if (
        not secure
        or not url.hostname
        or (port is not None and port == 0)
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or any(char in value for char in "\\%?#")
        or not value.isascii()
        or not value.isprintable()
        or any(char.isspace() for char in value)
    ):
        raise ValueError("Expected an HTTPS origin or a numeric HTTP loopback origin")
    return f"{url.scheme}://{url.netloc}"


def load_credentials(path: Path) -> dict[str, str]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict) or value.keys() != set(ROLES):
        raise ValueError("Expected the user, reviewer, and operator token entries")
    tokens: dict[str, str] = {}
    for role in ROLES:
        token = value[role]
        if (
            not isinstance(token, str)
            or not 0 < len(token) <= 16_384
            or not token.isascii()
            or not token.isprintable()
            or any(char.isspace() for char in token)
        ):
            raise ValueError("Invalid token entry")
        tokens[role] = token
    if len(set(tokens.values())) != len(ROLES):
        raise ValueError("Each role needs a distinct test token")
    return tokens


class CheckResult(TypedDict):
    capability: str
    role: str
    expected_status: int
    actual_status: int | None
    no_store: bool
    passed: bool


def check_platform(
    client: httpx.Client, tokens: dict[str, str], thread_id: UUID | None
) -> list[CheckResult]:
    checks = [
        ("member_access", "guest", CONSENT, 401),
        ("member_access", "user", CONSENT, 200),
        *(
            ("knowledge_review", role, REVIEW, 200 if role == "reviewer" else 403)
            for role in ROLES
        ),
        *(
            ("operational_metrics", role, METRICS, 200 if role == "operator" else 403)
            for role in ROLES
        ),
    ]
    if thread_id is not None:
        path = f"/api/v1/conversations/{thread_id}"
        checks.extend(
            ("conversation_owner", role, path, 200 if role == "user" else 404)
            for role in ROLES
        )

    results: list[CheckResult] = []
    for capability, role, path, expected in checks:
        token = tokens.get(role)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        actual = None
        no_store = False
        try:
            with client.stream("GET", path, headers=headers) as response:
                actual = response.status_code
                no_store = "no-store" in {
                    directive.strip().lower()
                    for directive in response.headers.get("Cache-Control", "").split(
                        ","
                    )
                }
        except httpx.RequestError:
            pass
        results.append(
            {
                "capability": capability,
                "role": role,
                "expected_status": expected,
                "actual_status": actual,
                "no_store": no_store,
                "passed": actual == expected and no_store,
            }
        )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", required=True, type=Path)
    parser.add_argument("--thread-id")
    args = parser.parse_args()
    try:
        origin = validate_origin(args.base_url)
        tokens = load_credentials(args.credentials)
        thread_id = UUID(args.thread_id) if args.thread_id is not None else None
    except (OSError, ValueError):
        parser.exit(2, "Invalid destination, credentials file, or thread ID.\n")
    with httpx.Client(
        base_url=origin, follow_redirects=False, trust_env=False, timeout=5
    ) as client:
        results = check_platform(client, tokens, thread_id)
    passed = all(result["passed"] for result in results)
    print(
        json.dumps(
            {
                "passed": passed,
                "ownership_checked": thread_id is not None,
                "checks": results,
            },
            indent=2,
        )
    )
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
