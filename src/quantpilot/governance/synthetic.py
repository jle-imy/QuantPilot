"""Self-authored offline fixtures. No external payload is enrolled by this factory."""

from dataclasses import dataclass
from datetime import UTC, datetime

from quantpilot.fusion.synthetic import synthetic_inputs
from quantpilot.governance.adapters import EventBinding, PriceBinding
from quantpilot.governance.contracts import (
    AssetRecord,
    DataClass,
    IntendedUse,
    PermissionStatus,
    SourceIdentity,
)
from quantpilot.governance.gate import GovernanceContext
from quantpilot.governance.retention import RetentionPolicy, RetentionStatus
from quantpilot.governance.sources import (
    DataSourceRecord,
    SourceRegistry,
    TermsEvidence,
    UsePermission,
)
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
)
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.store import InformationStore
from quantpilot.research.contracts import ResearchSource, content_hash

DEMO_AS_OF = datetime(2026, 11, 15, tzinfo=UTC)
FIXTURE_EPOCH = datetime(2019, 1, 1, tzinfo=UTC)
DISCLAIMER = "Synthetic Governance Only — Not Authorization or Real Market Evidence"


@dataclass(frozen=True, slots=True)
class GovernanceDemo:
    sources: tuple[ResearchSource, ...]
    information: InformationStore
    price_bindings: tuple[PriceBinding, ...]
    event_bindings: tuple[EventBinding, ...]
    context: GovernanceContext


def synthetic_source_record(
    source_id: str,
    provider_name: str,
    dataset_name: str,
) -> DataSourceRecord:
    """Explicit test-license declaration, never a verifier for outside data."""
    identity = SourceIdentity(
        "QuantPilot synthetic fixture author",
        provider_name,
        dataset_name,
        "synthetic",
        "synthetic_fixture",
        "local-generator:quantpilot.fusion.synthetic",
        "fixture-v1",
    )
    authorship = TermsEvidence(
        source_id + ":author",
        identity.identity_hash,
        "1",
        "synthetic_authorship",
        identity.authority,
        "local:self-authored-fixture",
        "Artificial fixture authorship only",
        FIXTURE_EPOCH,
        FIXTURE_EPOCH,
    )
    terms = TermsEvidence(
        source_id + ":terms",
        identity.identity_hash,
        "1",
        "terms",
        identity.authority,
        "local:synthetic-test-license-v1",
        "Self-authored offline fixture; all ten test uses allowed",
        FIXTURE_EPOCH,
        FIXTURE_EPOCH,
        intended_uses=tuple(IntendedUse),
    )
    permissions = tuple(
        UsePermission(use, PermissionStatus.VERIFIED_PERMITTED, (terms.evidence_id,), FIXTURE_EPOCH)
        for use in IntendedUse
    )
    return DataSourceRecord(
        source_id,
        identity,
        DataClass.SYNTHETIC,
        "1",
        FIXTURE_EPOCH,
        (authorship, terms),
        permissions,
        notes="Synthetic timestamps and license evidence are fixtures.",
        derived_permissions=permissions,
    )


def make_demo(*, scenario: str = "multi", observations: int = 40) -> GovernanceDemo:
    """Generate bounded M8 synthetic inputs and exact per-observation/receipt provenance."""
    sources, store = synthetic_inputs(scenario, observations=observations, seed=197)
    records = []
    assets = []
    snapshots = []
    retention = []
    prices = []
    events = []

    def enroll(
        source: DataSourceRecord,
        asset_id: str,
        payload: object,
        received: datetime,
        economic: datetime,
    ) -> None:
        evidence = AvailabilityEvidence(
            economic.date(),
            None,
            None,
            received,
            received,
            None,
            None,
            received,
            AvailabilityBasis.SYNTHETIC,
            "synthetic-receipt:" + asset_id,
        )
        snapshot = PointInTimeSnapshot(
            asset_id,
            source.source_id,
            source.identity.identity_hash,
            content_hash(payload),
            source.policy_version,
            DataClass.SYNTHETIC,
            1,
            None,
            evidence,
            received,
        )
        snapshots.append(snapshot)
        assets.append(
            AssetRecord(
                asset_id,
                source.source_id,
                source.identity.identity_hash,
                source.policy_version,
                DataClass.SYNTHETIC,
                snapshot.content_hash,
                snapshot.snapshot_id,
                received,
                source.source_id + ":retention",
            )
        )

    for index, source in enumerate(sources):
        symbol = str(source.data.request.symbol)
        record = synthetic_source_record(f"price-{index}", source.data.provider, symbol)
        records.append(record)
        ids = []
        for bar in source.data.bars:
            asset_id = f"price:{symbol}:{bar.trade_date}"
            received = SyntheticInformationClock().on_date(bar.trade_date)
            enroll(record, asset_id, bar, received, received)
            ids.append(asset_id)
        prices.append(PriceBinding(symbol, tuple(ids)))
    for spec in store.sources:
        record = synthetic_source_record("information-" + spec.source_id, spec.name, spec.source_id)
        records.append(record)
        for event in store.events:
            if event.source_id == spec.source_id:
                asset_id = "event:" + event.event_id
                enroll(record, asset_id, (spec, event), event.received_at, event.received_at)
                events.append(EventBinding(event.event_id, asset_id))
    for record in records:
        retention.append(
            RetentionPolicy(
                record.source_id + ":retention",
                "1",
                RetentionStatus.PERMANENT,
                FIXTURE_EPOCH,
                record.source_id + ":terms",
            )
        )
    context = GovernanceContext(
        SourceRegistry(tuple(records)),
        tuple(assets),
        tuple(sorted(snapshots, key=lambda s: s.sealed_at)),
        tuple(retention),
    )
    return GovernanceDemo(sources, store, tuple(prices), tuple(events), context)
