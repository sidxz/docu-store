"""RerunIfTriggered: a trigger that arrives mid-run is never lost, and costs one run."""

from __future__ import annotations

import pytest
from temporalio import workflow

from infrastructure.temporal.workflows.rerun import TRIGGERED_AGAIN, RerunIfTriggered


@pytest.mark.parametrize(("triggers", "runs"), [([0], 1), ([1], 2), ([5], 2), ([1, 1], 3)])
async def test_runs_once_more_per_run_that_was_triggered(
    triggers: list[int], runs: int, monkeypatch
) -> None:
    """``triggers[i]``: how many signals arrive during run i."""
    wf, calls = RerunIfTriggered(), []

    async def execute_activity(name: str, arg: str, **_options: object) -> dict:
        arriving = triggers[len(calls)] if len(calls) < len(triggers) else 0
        calls.append((name, arg))
        for _ in range(arriving):
            wf.triggered_again()
        return {"run": len(calls)}

    monkeypatch.setattr(workflow, "execute_activity", execute_activity)
    # The trigger that ended a wait before the first run is not one more run.
    wf.triggered_again()
    assert await wf.run_until_current("do_it", "x") == {"run": runs}
    assert calls == [("do_it", "x")] * runs


def test_every_job_told_to_go_round_again_listens_for_it() -> None:
    """The orchestrator's ``rerun_if_running`` and the workflow classes must agree."""
    import inspect
    import re

    from infrastructure.temporal import orchestrator
    from infrastructure.temporal.workflows import (
        artifact_summarization_workflow,
        batch_reembed_workflow,
        ner_workflow,
        reconcile_compound_labels_workflow,
        smiles_embedding_workflow,
        summary_embedding_workflow,
    )

    source = inspect.getsource(orchestrator.TemporalWorkflowOrchestrator)
    started = re.findall(
        r'_start_workflow\(\s*"(\w+)",[^)]*?\)?[^)]*?rerun_if_running=True', source
    )
    listening = {
        name
        for module in (
            artifact_summarization_workflow,
            batch_reembed_workflow,
            ner_workflow,
            reconcile_compound_labels_workflow,
            smiles_embedding_workflow,
            summary_embedding_workflow,
        )
        for name, cls in vars(module).items()
        if inspect.isclass(cls)
        and (defn := getattr(cls, "__temporal_workflow_definition", None))
        and TRIGGERED_AGAIN in defn.signals
    }
    assert len(started) == 7
    assert set(started) == listening
