import math

import pytest

from healthassist.knowledge_semantic import (
    EMBEDDING_DIMENSIONS,
    SemanticUnavailable,
    normalize_embedding,
)


def test_embedding_is_normalized_for_cosine_comparison() -> None:
    vector = [3.0, 4.0, *([0.0] * (EMBEDDING_DIMENSIONS - 2))]
    assert normalize_embedding(vector)[:2] == pytest.approx([0.6, 0.8])


@pytest.mark.parametrize(
    "vector",
    [
        [1.0],
        [0.0] * EMBEDDING_DIMENSIONS,
        [math.nan] + [0.0] * (EMBEDDING_DIMENSIONS - 1),
        [math.inf] + [0.0] * (EMBEDDING_DIMENSIONS - 1),
    ],
)
def test_invalid_embeddings_are_rejected(vector: list[float]) -> None:
    with pytest.raises(SemanticUnavailable):
        normalize_embedding(vector)
