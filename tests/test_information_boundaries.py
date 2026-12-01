"""Independent explicit receipt-time answers for late news and permission boundaries."""

from dataclasses import replace
from datetime import timedelta

import pytest

from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.contracts import (
    InformationError,
    MappingStatus,
    PermissionState,
    SourcePolicy,
    SourceSpec,
    SymbolMapping,
)
from quantpilot.information.store import information_as_of
from quantpilot.information.synthetic import instant, synthetic_store


@pytest.mark.parametrize(
    "scenario,arrived",
    [
        ("delay", instant(hour=20)),
        ("crossday", instant(day=2, hour=9)),
    ],
)
def test_source_publication_never_substitutes_for_late_receipt(scenario, arrived):
    store = synthetic_store(scenario)
    assert store.events[0].published_at == instant()
    assert information_as_of(store, arrived - timedelta(microseconds=1)).events == ()
    feature = aggregate_information(information_as_of(store, arrived), "000000.SH")
    assert feature.net_score == 1 and feature.active_count == 1


@pytest.mark.parametrize(
    "minute,version,score,withdrawn",
    [
        (1, None, None, 0),
        (5, 1, 1, 0),
        (9, 1, 1, 0),
        (10, 2, -1, 0),
        (22, 2, -1, 0),
        (25, 3, None, 1),
    ],
)
def test_exact_user_revision_withdrawal_reference(minute, version, score, withdrawn):
    snapshot = information_as_of(synthetic_store(), instant(minute=minute))
    assert (snapshot.events[0].content_version if snapshot.events else None) == version
    features = aggregate_information(snapshot, "000000.SH")
    assert features.net_score == score and features.withdrawn_count == withdrawn


def test_unknown_publication_stays_unknown():
    snapshot = information_as_of(synthetic_store("unknown"), instant(hour=16))
    assert all(
        event.published_at is None and event.first_visible_at is None for event in snapshot.events
    )


@pytest.mark.parametrize("symbol", ["600000.SH", "Company Name", "000000.XX", ["000000.SH"]])
def test_bad_symbol_or_nonidentity_mapping_is_rejected(symbol):
    with pytest.raises(InformationError):
        SymbolMapping(MappingStatus.EXPLICIT, (symbol,), instant())


def test_permission_metadata_is_not_external_source_authorization():
    from datetime import date

    with pytest.raises(InformationError, match="dated evidence"):
        SourcePolicy(training=PermissionState.VERIFIED)
    policy = SourcePolicy(
        storage=PermissionState.VERIFIED,
        evidence="synthetic assertion",
        checked_on=date(2026, 11, 14),
    )
    source = SourceSpec("test", "Self-authored", policy=policy)
    with pytest.raises(InformationError, match="external access disabled"):
        replace(source, is_synthetic=False)
    with pytest.raises(InformationError, match="external access disabled"):
        replace(source, access_method="https")
