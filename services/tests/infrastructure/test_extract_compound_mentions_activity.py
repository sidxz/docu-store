"""The compound activity reports a failed extraction as a Temporal failure, never as a completed activity."""

import asyncio
from uuid import uuid4

import pytest
from returns.result import Failure, Success
from temporalio.exceptions import ApplicationError

from application.dtos.errors import AppError
from infrastructure.temporal.activities.compound_activities import (
    create_extract_compound_mentions_activity,
)


class FakeUseCase:
    def __init__(self, result):
        self._result = result

    async def execute(self, page_id):
        return self._result


def _run(result):
    activity_fn = create_extract_compound_mentions_activity(use_case=FakeUseCase(result))
    return asyncio.run(activity_fn(str(uuid4())))


@pytest.mark.parametrize(
    ("category", "non_retryable"),
    [("concurrency", False), ("internal_error", False), ("not_found", True), ("validation", True)],
)
def test_failure_is_raised_with_the_retry_classification(category, non_retryable):
    with pytest.raises(ApplicationError) as raised:
        _run(Failure(AppError(category, "boom")))

    assert raised.value.type == category
    assert raised.value.non_retryable is non_retryable


def test_success_reports_the_compound_count():
    page = type("PageResponse", (), {"compound_mentions": [object(), object()]})()

    out = _run(Success(page))

    assert out["status"] == "success"
    assert out["num_compounds"] == 2
