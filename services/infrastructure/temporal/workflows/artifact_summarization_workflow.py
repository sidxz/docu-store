import asyncio
import contextlib
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

from infrastructure.temporal.workflows.rerun import RerunIfTriggered

LAST_PAGE_WAIT = timedelta(minutes=2)


@workflow.defn(name="ArtifactSummarizationWorkflow")
class ArtifactSummarizationWorkflow(RerunIfTriggered):
    """Temporal workflow for generating an LLM summary of an entire artifact.

    Runs the sliding-window summarization chain over all page summaries.
    Timeout is longer than the page workflow because it makes multiple LLM calls
    (one per batch + synthesis + refinement).
    """

    @workflow.run
    async def run(self, artifact_id: str, wait_for_last_page: bool = False) -> dict:
        if wait_for_last_page:
            # One page has no summary yet. Its arrival triggers this workflow again;
            # a page that failed for good never does, so stop waiting at some point.
            with contextlib.suppress(asyncio.TimeoutError):
                await workflow.wait_condition(
                    lambda: self._triggered_again, timeout=LAST_PAGE_WAIT
                )

        retry_policy = RetryPolicy(
            initial_interval=timedelta(seconds=5),
            maximum_interval=timedelta(seconds=120),
            maximum_attempts=3,
            backoff_coefficient=2.0,
        )

        result = await self.run_until_current(
            "summarize_artifact",
            artifact_id,
            start_to_close_timeout=timedelta(minutes=60),
            retry_policy=retry_policy,
        )

        workflow.logger.info(
            f"Artifact summarization workflow completed for artifact_id={artifact_id}, result={result}",
        )

        return result
