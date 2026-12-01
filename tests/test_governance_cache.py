"""M2 records retain their actual identity/revision; governance never rewrites a cache."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from quantpilot.data import DailyBarsRequest, DateRange, StockSymbol, SyntheticDailyBarsProvider
from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.codec import make_record
from quantpilot.errors import CacheCorruptError
from quantpilot.governance.adapters import admit_cache_record
from quantpilot.governance.contracts import AssetRecord, DataClass, GovernanceError, IntendedUse
from quantpilot.governance.gate import GovernanceContext
from quantpilot.governance.retention import RetentionPolicy, RetentionStatus
from quantpilot.governance.sources import SourceRegistry
from quantpilot.governance.synthetic import DEMO_AS_OF, FIXTURE_EPOCH, synthetic_source_record
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
)
from quantpilot.research.contracts import content_hash


def fixture():
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    identity = synthetic_identity(request)
    received = datetime(2024, 1, 6, tzinfo=UTC)
    record = make_record(
        identity,
        SyntheticDailyBarsProvider().fetch_daily(request),
        received,
        refresh_reason="explicit synthetic test",
    )
    source = synthetic_source_record("cache-fixture", identity.source, "600000.SH")
    source_identity = replace(source.identity, source_version=identity.provider_version)
    source = replace(
        source,
        identity=source_identity,
        evidence=tuple(
            replace(e, source_identity=source_identity.identity_hash) for e in source.evidence
        ),
    )
    evidence = AvailabilityEvidence(
        date(2024, 1, 5),
        None,
        None,
        received,
        received,
        None,
        None,
        received,
        AvailabilityBasis.SYNTHETIC,
        "synthetic-receipt",
    )
    snapshot = PointInTimeSnapshot(
        "cache-record",
        source.source_id,
        source_identity.identity_hash,
        content_hash(record),
        "1",
        DataClass.SYNTHETIC,
        1,
        None,
        evidence,
        received,
    )
    asset = AssetRecord(
        "cache-record",
        source.source_id,
        source_identity.identity_hash,
        "1",
        DataClass.SYNTHETIC,
        snapshot.content_hash,
        snapshot.snapshot_id,
        received,
        "cache-retention",
    )
    policy = RetentionPolicy(
        "cache-retention", "1", RetentionStatus.PERMANENT, FIXTURE_EPOCH, "cache-fixture:terms"
    )
    context = GovernanceContext(SourceRegistry((source,)), (asset,), (snapshot,), (policy,))
    return record, asset, context


def test_exact_cache_record_admission_has_no_filesystem_side_effects(tmp_path):
    record, asset, context = fixture()
    sentinel = tmp_path / "existing-real-cache-sentinel"
    sentinel.write_bytes(b"do not touch")
    assert admit_cache_record(record, asset.asset_id, context, DEMO_AS_OF) is record
    assert sentinel.read_bytes() == b"do not touch"
    assert list(tmp_path.iterdir()) == [sentinel]


def test_record_revision_hash_and_origin_are_bound():
    record, asset, context = fixture()
    with pytest.raises(CacheCorruptError):
        admit_cache_record(replace(record, revision="f" * 32), asset.asset_id, context, DEMO_AS_OF)
    with pytest.raises(GovernanceError, match="binding"):
        admit_cache_record(
            record,
            asset.asset_id,
            replace(context, assets=(replace(asset, acquired_at=DEMO_AS_OF),)),
            DEMO_AS_OF,
        )


def test_short_cache_permission_does_not_grant_long_retention():
    from quantpilot.governance.contracts import PermissionStatus

    record, asset, context = fixture()
    source = context.registry.records[0]
    source = replace(
        source,
        permissions=tuple(
            replace(p, status=PermissionStatus.VERIFIED_DENIED)
            if p.intended_use is IntendedUse.RETAIN
            else p
            for p in source.permissions
        ),
    )
    context = replace(context, registry=SourceRegistry((source,)))
    assert admit_cache_record(record, asset.asset_id, context, DEMO_AS_OF) is record
    with pytest.raises(GovernanceError, match="use_explicitly_denied"):
        admit_cache_record(record, asset.asset_id, context, DEMO_AS_OF, use=IntendedUse.RETAIN)
