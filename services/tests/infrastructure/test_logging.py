"""Log lines say how much text there was, not what it said."""

from __future__ import annotations

import logging

from infrastructure.logging import drop_query_string, hide_content


def test_content_fields_become_their_size() -> None:
    event = {"event": "searched", "query": "InhA inhibitors", "authors": ["Rath"], "hits": 3}
    assert hide_content(None, "info", event) == {
        "event": "searched",
        "query": "[15]",
        "authors": "[1]",
        "hits": 3,
    }


def test_errors_and_missing_values_are_left_alone() -> None:
    event = {"event": "failed", "error": "timed out", "exception": "Traceback", "query": None}
    assert hide_content(None, "error", dict(event)) == event


def test_access_lines_lose_the_query_string() -> None:
    args = ("10.0.0.1:5", "GET", "/browse/tags/suggest?q=InhA", "1.1", 200)
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None
    )
    assert drop_query_string(record)
    assert record.getMessage() == '10.0.0.1:5 - "GET /browse/tags/suggest HTTP/1.1" 200'
