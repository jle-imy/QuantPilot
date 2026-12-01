"""Shared authored M9 test fixtures; no externally obtained data or rights."""

from dataclasses import replace

from quantpilot.governance.contracts import IntendedUse, PermissionStatus
from quantpilot.governance.sources import SourceRegistry


def with_permission(demo, use, status=PermissionStatus.VERIFIED_DENIED, source_id=None):
    records = tuple(
        replace(
            record,
            permissions=tuple(
                replace(p, status=status) if p.intended_use is use else p
                for p in record.permissions
            ),
        )
        if source_id is None or source_id == record.source_id
        else record
        for record in demo.context.registry.records
    )
    return replace(demo.context, registry=SourceRegistry(records))


def model_options(demo):
    from quantpilot.data.contracts import DateRange
    from quantpilot.research.contracts import ModelConfig, ModelKind

    bars = demo.sources[0].data.bars
    return dict(
        train_start=bars[0].trade_date,
        evaluation_range=DateRange(bars[20].trade_date, bars[29].trade_date),
        config=ModelConfig(ModelKind.MEAN),
    )


def denied_training(demo):
    return with_permission(demo, IntendedUse.TRAIN)
