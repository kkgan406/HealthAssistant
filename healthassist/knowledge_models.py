import json
from collections.abc import Mapping
from time import monotonic
from urllib.parse import urlsplit

import httpx

from healthassist.knowledge_semantic import SemanticRetriever, SemanticUnavailable

EMBED_PREFIX = "HEALTHASSIST_EMBEDDING"
RERANK_PREFIX = "HEALTHASSIST_RERANK"
MINIMUM_SCORE_ENV = "HEALTHASSIST_RERANK_MIN_SCORE"
SERVICE_TIMEOUT_SECONDS = 3.0
MAX_RESPONSE_BYTES = 2_097_152
LOOPBACK = ("localhost", "127.0.0.1", "::1")


class ModelEndpoint:
    def __init__(self, url: str, model_id: str, api_key: str) -> None:
        try:
            address = urlsplit(url)
            port = address.port
        except ValueError:
            raise ValueError("知识模型服务地址无效") from None
        local = address.hostname in LOOPBACK
        if (
            not address.hostname
            or (address.scheme != "https" and not (local and address.scheme == "http"))
            or address.username is not None
            or address.password is not None
            or address.fragment
            or port == 0
            or any(char.isspace() for char in url)
            or not 1 <= len(model_id.strip()) <= 120
        ):
            raise ValueError("知识模型需要 HTTPS 或本机 HTTP 地址，并配置模型标识")
        self._url = url
        self._model_id = model_id.strip()
        self._api_key = api_key
        self._local = local

    @property
    def model_id(self) -> str:
        return self._model_id

    def post(self, body: dict[str, object]) -> dict[str, object]:
        deadline = monotonic() + SERVICE_TIMEOUT_SECONDS
        document = bytearray()
        headers = {"Accept-Encoding": "identity"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            with httpx.stream(
                "POST",
                self._url,
                headers=headers,
                json={"model": self.model_id, **body},
                timeout=httpx.Timeout(SERVICE_TIMEOUT_SECONDS, connect=1.5),
                follow_redirects=False,
                trust_env=not self._local,
            ) as response:
                response.raise_for_status()
                for part in response.iter_bytes():
                    if (
                        monotonic() > deadline
                        or len(document) + len(part) > MAX_RESPONSE_BYTES
                    ):
                        raise SemanticUnavailable
                    document.extend(part)
            payload = json.loads(document)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            raise SemanticUnavailable from None
        if not isinstance(payload, dict):
            raise SemanticUnavailable
        return payload


def ordered_values(entries: object, count: int, field: str) -> list[object]:
    if not isinstance(entries, list) or len(entries) != count:
        raise SemanticUnavailable
    results: dict[int, object] = {}
    for entry in entries:
        if not isinstance(entry, dict) or field not in entry:
            raise SemanticUnavailable
        index = entry.get("index")
        if type(index) is not int or not 0 <= index < count or index in results:
            raise SemanticUnavailable
        results[index] = entry[field]
    return [results[index] for index in range(count)]


class HttpEmbedder(ModelEndpoint):
    def embed(self, texts: list[str]) -> list[list[float]]:
        response = self.post({"input": texts})
        vectors = ordered_values(response.get("data"), len(texts), "embedding")
        result = []
        for vector in vectors:
            if not isinstance(vector, list):
                raise SemanticUnavailable
            result.append(vector)
        return result


class HttpReranker(ModelEndpoint):
    def score(self, query: str, passages: list[str]) -> list[float]:
        response = self.post(
            {"query": query, "documents": passages, "top_n": len(passages)}
        )
        scores = ordered_values(
            response.get("results"), len(passages), "relevance_score"
        )
        result = []
        for score in scores:
            if (
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not 0 <= score <= 1
            ):
                raise SemanticUnavailable
            result.append(float(score))
        return result


def configured_embedder(settings: Mapping[str, str]) -> HttpEmbedder | None:
    url_key, model_key, credential_key = (
        f"{EMBED_PREFIX}_{name}" for name in ("URL", "MODEL", "API_KEY")
    )
    if not any(name in settings for name in (url_key, model_key, credential_key)):
        return None
    return HttpEmbedder(
        settings.get(url_key, ""),
        settings.get(model_key, ""),
        settings.get(credential_key, ""),
    )


def configured_semantic(settings: Mapping[str, str]) -> SemanticRetriever | None:
    embedder = configured_embedder(settings)
    url_key, model_key, credential_key = (
        f"{RERANK_PREFIX}_{name}" for name in ("URL", "MODEL", "API_KEY")
    )
    if embedder is None and not any(
        name in settings
        for name in (url_key, model_key, credential_key, MINIMUM_SCORE_ENV)
    ):
        return None
    if embedder is None:
        raise ValueError("语义检索需要同时配置向量模型和精排模型")
    reranker = HttpReranker(
        settings.get(url_key, ""),
        settings.get(model_key, ""),
        settings.get(credential_key, ""),
    )
    try:
        minimum_score = float(settings.get(MINIMUM_SCORE_ENV, "0.5"))
    except ValueError:
        raise ValueError("精排阈值必须在 0 到 1 之间") from None
    return SemanticRetriever(embedder, reranker, minimum_score)
