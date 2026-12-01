"""Closed mode schemas, exact masks and original feature compatibility."""

from dataclasses import replace
from decimal import Decimal

import pytest

from quantpilot.fusion.contracts import ALL_COLUMNS, FeatureVector, FusionError, schema_for
from quantpilot.information.research import EVENT_COLUMNS
from quantpilot.research.contracts import FEATURE_COLUMNS, FeatureSpec, ResearchValidationError


@pytest.mark.parametrize(
    "mode,names",
    [("price", FEATURE_COLUMNS), ("information", EVENT_COLUMNS), ("fusion", ALL_COLUMNS)],
)
def test_registered_ordered_schemas(mode, names):
    schema = schema_for(mode)
    assert schema.ordered_feature_names == names
    assert len(schema.schema_hash) == 64
    values = (None,) + (Decimal(0),) * (len(names) - 1)
    vector = FeatureVector(schema, values, (False,) + (True,) * (len(names) - 1))
    assert vector.values[0] is None and vector.values[1] == 0


@pytest.mark.parametrize("mode", ["unknown", "PRICE", None, True, ["price"]])
def test_invalid_mode_rejected(mode):
    with pytest.raises(FusionError):
        schema_for(mode)


@pytest.mark.parametrize(
    "change",
    [
        {"ordered_feature_names": tuple(reversed(FEATURE_COLUMNS))},
        {"schema_version": "future"},
        {"missing_value_policy": "global-mean"},
        {"precision_policy": "float32"},
        {"information_as_of_policy": "published_at"},
        {"feature_types": ("float",) * 7},
    ],
)
def test_schema_changes_rejected(change):
    with pytest.raises(FusionError):
        replace(schema_for("price"), **change)


@pytest.mark.parametrize(
    "values,mask",
    [
        ((Decimal(0),) * 6, (True,) * 6),
        ((Decimal(0),) * 7, (False,) * 7),
        ((None,) * 7, (True,) * 7),
        ((Decimal("NaN"),) * 7, (True,) * 7),
        ((Decimal("Infinity"),) * 7, (True,) * 7),
        ((1.0,) * 7, (True,) * 7),
        ((Decimal(0),) * 7, (1,) * 7),
    ],
)
def test_vectors_reject_dimension_type_and_mask_errors(values, mask):
    with pytest.raises(FusionError):
        FeatureVector(schema_for("price"), values, mask)


def test_old_m5_feature_whitelist_remains_closed():
    assert FeatureSpec().columns == FEATURE_COLUMNS
    with pytest.raises(ResearchValidationError):
        FeatureSpec(ALL_COLUMNS)
    assert schema_for("price").schema_hash != schema_for("information").schema_hash
