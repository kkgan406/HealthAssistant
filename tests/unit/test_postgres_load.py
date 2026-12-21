import pytest

from examples.load_postgres import loopback_port


def test_docker_binding_requires_a_single_loopback_port() -> None:
    assert loopback_port("127.0.0.1:54320\n") == 54320
    for unexpected in (
        "0.0.0.0:54320",
        "127.0.0.1:0",
        "127.0.0.1:65536",
        "::1:54320",
        "",
    ):
        with pytest.raises(ValueError):
            loopback_port(unexpected)
