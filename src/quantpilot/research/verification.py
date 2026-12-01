"""Research JSON is evidence only after exact replay against actual inputs."""

from quantpilot.research.contracts import (
    ModelConfig,
    ResearchDataset,
    ResearchValidationError,
    SplitPlan,
)
from quantpilot.research.runner import ResearchRunSummary, run_research


def verify_run(
    summary: ResearchRunSummary,
    dataset: ResearchDataset,
    plan: SplitPlan,
    configs: tuple[ModelConfig, ...],
) -> None:
    """Reject shallow/forged/mixed run records by same-environment deterministic replay."""
    if not isinstance(summary, ResearchRunSummary):
        raise ResearchValidationError("verification requires ResearchRunSummary")
    summary.__post_init__()
    replay = run_research(dataset, plan, configs)
    if summary.record_json != replay.record_json:
        raise ResearchValidationError("research record does not match exact input/config replay")
