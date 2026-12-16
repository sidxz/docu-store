"""Shared base for workflows that must not miss a change that arrives mid-run."""

from typing import Any

from temporalio import workflow

TRIGGERED_AGAIN = "triggered_again"


class RerunIfTriggered:
    """Runs its activity again when the workflow was triggered while it ran.

    Temporal refuses a second start of a running workflow id, but that trigger
    may be about data the running activity has already read past. The orchestrator
    sends it as a signal instead. Any number of triggers cost one more run.
    """

    def __init__(self) -> None:
        self._triggered_again = False

    @workflow.signal(name=TRIGGERED_AGAIN)
    def triggered_again(self) -> None:
        self._triggered_again = True

    async def run_until_current(self, activity: str, arg: str, **options: Any) -> dict:
        while True:
            self._triggered_again = False
            result = await workflow.execute_activity(activity, arg, **options)
            if not self._triggered_again:
                return result
