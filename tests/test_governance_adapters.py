"""Real existing consumers operate only on source-bound, admitted synthetic inputs."""

from dataclasses import replace
from datetime import timedelta

import pytest
from governance_cases import model_options, with_permission

from quantpilot.backtest.engine import run_backtest
from quantpilot.governance import adapters
from quantpilot.governance.adapters import (
    build_governed_dataset,
    build_governed_fusion,
    fit_governed_fusion,
    fit_governed_model,
    query_governed_information,
    run_governed_backtest,
)
from quantpilot.governance.contracts import GovernanceError, IntendedUse
from quantpilot.governance.sources import SourceRegistry
from quantpilot.governance.synthetic import DEMO_AS_OF, make_demo
from quantpilot.information.store import information_as_of
from quantpilot.research.contracts import ModelConfig, ModelKind
from quantpilot.research.dataset import audit_dataset, build_dataset


@pytest.fixture(scope="module")
def demo():
    return make_demo(scenario="noise")


def test_m5_m6_m7_m8_compatibility_and_full_binding(demo):
    built = build_governed_dataset(demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF)
    audit_dataset(built.value)
    assert built.value == build_dataset(demo.sources, label_spec=built.value.label_spec)
    assert len(built.value.feature_spec.columns) == 7
    backtest = run_governed_backtest(demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF)
    assert backtest.value == run_backtest(demo.sources)
    at = demo.information.events[0].received_at
    assert query_governed_information(
        demo.information, demo.event_bindings, demo.context, DEMO_AS_OF, at
    ) == information_as_of(demo.information, at)
    fusion = build_governed_fusion(
        demo.sources,
        demo.price_bindings,
        demo.information,
        demo.event_bindings,
        demo.context,
        DEMO_AS_OF,
    )
    assert fusion.value.information.base == built.value
    assert len(fusion.value.samples[0].feature_values) == 14


def test_denial_precedes_consumer_or_model_invocation(demo, monkeypatch):
    def must_not_run(*args, **kwargs):
        pytest.fail("denied consumer was invoked")

    monkeypatch.setattr(adapters, "build_dataset", must_not_run)
    with pytest.raises(GovernanceError, match="rejected"):
        build_governed_dataset(
            demo.sources,
            demo.price_bindings,
            with_permission(demo, IntendedUse.RESEARCH),
            DEMO_AS_OF,
        )
    monkeypatch.setattr(adapters, "build_dataset", build_dataset)
    monkeypatch.setattr(adapters, "fit_model", must_not_run)
    with pytest.raises(GovernanceError, match="rejected"):
        fit_governed_model(
            demo.sources,
            demo.price_bindings,
            with_permission(demo, IntendedUse.TRAIN),
            DEMO_AS_OF,
            **model_options(demo),
        )


def test_denied_news_never_enters_old_query(demo, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unauthorized event reached as-of consumer")

    monkeypatch.setattr(adapters, "information_as_of", forbidden)
    with pytest.raises(GovernanceError, match="rejected"):
        query_governed_information(
            demo.information,
            demo.event_bindings,
            with_permission(demo, IntendedUse.RESEARCH),
            DEMO_AS_OF,
            demo.information.events[0].received_at,
        )


@pytest.mark.parametrize("case", ["missing", "duplicate", "wrong_payload", "wrong_provider"])
def test_source_binding_attacks(demo, case):
    bindings, sources = demo.price_bindings, demo.sources
    if case == "missing":
        bindings = ()
    elif case == "duplicate":
        bindings = (*bindings, bindings[0])
    elif case == "wrong_payload":
        bindings = (replace(bindings[0], asset_ids=tuple(reversed(bindings[0].asset_ids))),)
    else:
        sources = (replace(sources[0], data=replace(sources[0].data, provider="forged")),)
    with pytest.raises(GovernanceError):
        build_governed_dataset(sources, bindings, demo.context, DEMO_AS_OF)


def test_missing_snapshot_is_governance_error(demo):
    context = replace(demo.context, snapshots=())
    with pytest.raises(GovernanceError, match="snapshot_missing"):
        build_governed_dataset(demo.sources, demo.price_bindings, context, DEMO_AS_OF)


def test_multi_security_and_news_lineage_and_mixed_training_permission():
    multi = make_demo(scenario="multi")
    built = build_governed_dataset(multi.sources, multi.price_bindings, multi.context, DEMO_AS_OF)
    assert len({s.symbol for s in built.value.samples}) == 2
    conflict = make_demo(scenario="conflict")
    assert len({e.source_id for e in conflict.information.events}) == 2
    with pytest.raises(GovernanceError, match="rejected"):
        fit_governed_fusion(
            conflict.sources,
            conflict.price_bindings,
            conflict.information,
            conflict.event_bindings,
            with_permission(conflict, IntendedUse.TRAIN, source_id="information-other"),
            DEMO_AS_OF,
            **model_options(conflict),
        )


def test_actual_cpu_fusion_fit_has_exact_fold_model_lineage(demo):
    options = model_options(demo)
    options["config"] = ModelConfig(ModelKind.LIGHTGBM, rounds=3)
    built = fit_governed_fusion(
        demo.sources,
        demo.price_bindings,
        demo.information,
        demo.event_bindings,
        demo.context,
        DEMO_AS_OF,
        **options,
    )
    assert built.value.model_text
    assert built.lineage.nodes[-1].model_id == built.value.model_hash
    assert built.lineage.nodes[-2].training_hash == built.value.training_hash


def test_future_append_does_not_change_fitted_lineage(demo):
    options = model_options(demo)
    first = fit_governed_fusion(
        demo.sources,
        demo.price_bindings,
        demo.information,
        demo.event_bindings,
        demo.context,
        DEMO_AS_OF,
        **options,
    )
    future = make_demo(scenario="noise", observations=42)
    second = fit_governed_fusion(
        future.sources,
        future.price_bindings,
        future.information,
        future.event_bindings,
        future.context,
        DEMO_AS_OF,
        **options,
    )
    assert first.value == second.value
    assert first.lineage == second.lineage


def test_late_news_not_admitted_before_receipt(demo):
    at = demo.information.events[0].received_at - timedelta(microseconds=1)
    result = query_governed_information(
        demo.information, demo.event_bindings, demo.context, DEMO_AS_OF, at
    )
    assert not result.events


def test_arbitrary_backtest_callbacks_refused(demo):
    with pytest.raises(GovernanceError, match="builtin"):
        run_governed_backtest(
            demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF, strategy=object()
        )


def test_denied_real_source_cannot_be_renamed_to_permitted_fixture(demo):
    from quantpilot.governance.contracts import DataClass

    record = demo.context.registry.records[0]
    changed = replace(record, data_class=DataClass.REAL_UNVERIFIED)
    context = replace(
        demo.context, registry=SourceRegistry((changed, *demo.context.registry.records[1:]))
    )
    with pytest.raises(GovernanceError, match="rejected"):
        build_governed_dataset(demo.sources, demo.price_bindings, context, DEMO_AS_OF)


def test_prediction_requires_model_lineage_and_simulated_fit_boundary(demo):
    from decimal import Decimal

    from quantpilot.governance.adapters import predict_governed_model

    fitted = fit_governed_model(
        demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF, **model_options(demo)
    )
    day = demo.sources[0].data.bars[20].trade_date
    predicted = predict_governed_model(
        fitted, demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF, prediction_date=day
    )
    assert predicted.value == (("000000.SH", day, fitted.value.constant),)
    assert predicted.lineage.nodes[-1].model_id == fitted.value.model_hash
    with pytest.raises(GovernanceError, match="precedes"):
        predict_governed_model(
            fitted,
            demo.sources,
            demo.price_bindings,
            demo.context,
            DEMO_AS_OF,
            prediction_date=day - timedelta(days=1),
        )
    forged = replace(fitted, value=replace(fitted.value, constant=Decimal(99)))
    with pytest.raises(GovernanceError, match="differs"):
        predict_governed_model(
            forged, demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF, prediction_date=day
        )


def test_prediction_only_source_does_not_inherit_training_operation():
    from quantpilot.governance.adapters import predict_governed_model
    from quantpilot.governance.lineage import audit_lineage

    demo = make_demo(scenario="multi")
    context = with_permission(demo, IntendedUse.TRAIN, source_id="price-1")
    fitted = fit_governed_model(
        (demo.sources[0],), (demo.price_bindings[0],), context, DEMO_AS_OF, **model_options(demo)
    )
    predicted = predict_governed_model(
        fitted,
        demo.sources,
        demo.price_bindings,
        context,
        DEMO_AS_OF,
        prediction_date=demo.sources[0].data.bars[21].trade_date,
    )
    assert len(predicted.value) == 2
    assert audit_lineage(
        predicted.lineage, context, predicted.artifact_id, IntendedUse.RESEARCH, DEMO_AS_OF
    ).allowed


def test_prediction_cannot_drop_or_substitute_its_restricted_input():
    from quantpilot.governance.adapters import predict_governed_model
    from quantpilot.governance.lineage import ArtifactKind, DataLineage, audit_lineage

    demo = make_demo(scenario="multi")
    fitted = fit_governed_model(
        demo.sources[:1],
        demo.price_bindings[:1],
        demo.context,
        DEMO_AS_OF,
        **model_options(demo),
    )
    predicted = predict_governed_model(
        fitted,
        demo.sources,
        demo.price_bindings,
        demo.context,
        DEMO_AS_OF,
        prediction_date=demo.sources[0].data.bars[21].trade_date,
    )
    denied = with_permission(demo, IntendedUse.DISPLAY, source_id="price-1")
    assert not audit_lineage(
        predicted.lineage, denied, predicted.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    nodes = predicted.lineage.nodes
    prediction = nodes[-1]
    with pytest.raises(GovernanceError, match="prediction"):
        DataLineage((*fitted.lineage.nodes, replace(prediction, parents=(fitted.artifact_id,))))
    training_data = next(n for n in fitted.lineage.nodes if n.kind is ArtifactKind.DATASET)
    with pytest.raises(GovernanceError, match="prediction"):
        DataLineage(
            (
                *nodes[:-1],
                replace(prediction, parents=(fitted.artifact_id, training_data.artifact_id)),
            )
        )
    inputs = nodes[-2]
    feature_id = inputs.parents[0]
    with pytest.raises(GovernanceError, match="feature"):
        DataLineage(
            tuple(
                replace(n, parents=n.parents[:-1]) if n.artifact_id == feature_id else n
                for n in nodes
            )
        )


def test_empty_information_checks_historical_boundary(demo):
    empty = replace(demo.information, events=())
    assert query_governed_information(
        empty, (), demo.context, DEMO_AS_OF, DEMO_AS_OF
    ) == information_as_of(empty, DEMO_AS_OF)
    with pytest.raises(GovernanceError, match="historical_time_after_operation"):
        query_governed_information(
            empty, (), demo.context, DEMO_AS_OF, DEMO_AS_OF + timedelta(seconds=1)
        )


def test_backtest_keeps_restricted_source_in_the_exact_input_manifest():
    from quantpilot.governance.lineage import DataLineage, audit_lineage

    demo = make_demo(scenario="multi")
    built = run_governed_backtest(demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF)
    denied = with_permission(demo, IntendedUse.DISPLAY, source_id="price-1")
    assert not audit_lineage(
        built.lineage, denied, built.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    roots, run = built.lineage.nodes[:-1], built.lineage.nodes[-1]
    allowed = tuple(n for n in roots if denied.asset(n.asset_id).source_id != "price-1")
    with pytest.raises(GovernanceError, match="backtest"):
        DataLineage((*allowed, replace(run, parents=tuple(n.artifact_id for n in allowed))))
    with pytest.raises(GovernanceError, match="raw"):
        renamed = tuple(
            n if n in allowed else replace(allowed[0], artifact_id=n.artifact_id) for n in roots
        )
        DataLineage((*renamed, run))
