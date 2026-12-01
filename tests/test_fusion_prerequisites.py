"""M8 narrows M7 permission checks to actually consumed source records."""

from quantpilot.information.contracts import PermissionState, SourcePolicy, SourceSpec
from quantpilot.information.research import build_information_dataset
from quantpilot.information.store import InformationStore
from quantpilot.information.synthetic import synthetic_store
from quantpilot.research.dataset import build_dataset
from quantpilot.research.synthetic import synthetic_sources


def test_unused_pending_source_cannot_block_historical_features():
    base = build_dataset(synthetic_sources(observations=40))
    store = synthetic_store("decision")
    unused = SourceSpec(
        "unused", "Future synthetic source", policy=SourcePolicy(training=PermissionState.PENDING)
    )
    first = build_information_dataset(base, store)
    extended = build_information_dataset(
        base, InformationStore(store.sources + (unused,), store.events)
    )
    assert extended.rows == first.rows
    assert extended.dataset_hash == first.dataset_hash
