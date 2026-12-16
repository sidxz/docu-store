"""Log lines say how much text there was, not what it said."""

from __future__ import annotations

import logging

from infrastructure.chemistry.rdkit_smiles_validator import RdkitSmilesValidator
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


def test_errors_do_not_repeat_the_hidden_text() -> None:
    url = "https://www.ebi.ac.uk/search?query=InhA+inhibitors&format=json"
    event = hide_content(None, "warning", {
        "event": "europe_pmc_search_failed",
        "query": "InhA inhibitors",
        "error": "Europe PMC rejected the query (400): InhA inhibitors",
        "exception": f"httpx.HTTPStatusError: Client error '400' for url '{url}'",
    })
    assert "InhA" not in str(event)
    assert event["error"] == "Europe PMC rejected the query (400): [15]"
    assert event["exception"].endswith("for url 'https://www.ebi.ac.uk/search?[hidden]'")


def test_errors_do_not_repeat_hidden_text_from_a_url_path() -> None:
    event = hide_content(None, "warning", {
        "event": "pubchem_lookup_error",
        "smiles": "CC(=O)O",
        "error": "404 for url 'https://pubchem.example/smiles/CC%28%3DO%29O/JSON'",
    })
    assert event["error"] == "404 for url 'https://pubchem.example/smiles/[7]/JSON'"


def test_access_lines_lose_the_query_string() -> None:
    args = ("10.0.0.1:5", "GET", "/browse/tags/suggest?q=InhA", "1.1", 200)
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None
    )
    assert drop_query_string(record)
    assert record.getMessage() == '10.0.0.1:5 - "GET /browse/tags/suggest HTTP/1.1" 200'


def test_a_compound_name_is_hidden() -> None:
    event = hide_content(None, "info", {"event": "lookup", "extracted_id": "BRD-8000.3"})
    assert event["extracted_id"] == "[10]"


def test_rejected_structures_are_not_printed(capfd) -> None:
    validator = RdkitSmilesValidator()
    assert not validator.validate("Cmax")
    assert validator.canonicalize("Cmax") is None
    assert validator.canonicalize("OCC") == "CCO"
    assert "Cmax" not in "".join(capfd.readouterr())
