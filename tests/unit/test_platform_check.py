import pytest

from examples.check_platform import validate_origin


def test_platform_check_accepts_https_origins_and_http_loopback() -> None:
    assert (
        validate_origin("https://staging.example.invalid/")
        == "https://staging.example.invalid"
    )
    assert validate_origin("http://127.0.0.1:8080") == "http://127.0.0.1:8080"


@pytest.mark.parametrize(
    "value",
    [
        "http://staging.example.invalid",
        "https://name@staging.example.invalid",
        "https://staging.example.invalid/path",
        "https://staging.example.invalid/?debug=1",
    ],
)
def test_platform_check_rejects_insecure_or_ambiguous_destination(value: str) -> None:
    with pytest.raises(ValueError):
        validate_origin(value)
