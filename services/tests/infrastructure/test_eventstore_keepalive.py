"""Event-store connections ping the server, so a dead connection errors out.

2026-12-09: the infra stack restarted under the workers; their subscriptions sat
on half-open gRPC streams for two days because keepalive was off.
"""

from types import SimpleNamespace

from kurrentdbclient import KurrentDBClient

from infrastructure.config import with_keepalive


def test_adds_keepalive_to_uri_with_query() -> None:
    assert with_keepalive("esdb://h:2113?tls=false") == (
        "esdb://h:2113?tls=false&KeepAliveInterval=10000&KeepAliveTimeout=10000"
    )


def test_adds_keepalive_to_uri_without_query() -> None:
    assert with_keepalive("esdb+discover://h:2113") == (
        "esdb+discover://h:2113?KeepAliveInterval=10000&KeepAliveTimeout=10000"
    )


def test_keeps_values_the_uri_already_sets_in_any_case() -> None:
    assert with_keepalive("esdb://h?keepaliveinterval=5000") == (
        "esdb://h?keepaliveinterval=5000&KeepAliveTimeout=10000"
    )


def test_keepalive_reaches_the_grpc_channel(monkeypatch) -> None:
    monkeypatch.setattr(KurrentDBClient, "_connect", lambda self: SimpleNamespace(close=lambda: None))
    client = KurrentDBClient(with_keepalive("esdb://localhost:2113?tls=false"))
    opts = dict(client.grpc_options)
    assert opts["grpc.keepalive_time_ms"] == 10000
    assert opts["grpc.keepalive_timeout_ms"] == 10000


def test_reuses_a_trailing_separator() -> None:
    assert with_keepalive("esdb://h:2113?") == (
        "esdb://h:2113?KeepAliveInterval=10000&KeepAliveTimeout=10000"
    )
    assert with_keepalive("esdb://h?tls=false&") == (
        "esdb://h?tls=false&KeepAliveInterval=10000&KeepAliveTimeout=10000"
    )
