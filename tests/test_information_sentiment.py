"""Independent arithmetic and inert-text checks for the synthetic lexicon."""

from dataclasses import FrozenInstanceError
from decimal import ROUND_DOWN, Decimal, Inexact, Rounded, localcontext

import pytest

from quantpilot.information.contracts import InformationError
from quantpilot.information.sentiment import RULE_VERSION, SentimentStatus, score_text


@pytest.mark.parametrize(
    ("content", "status", "score", "hits"),
    [
        (None, "pending", None, (0, 0, 0)),
        ("", "unknown", None, (0, 0, 0)),
        ("公司利润增长，买入", "unknown", None, (0, 0, 0)),
        ("SYN_POS", "positive", Decimal(1), (1, 0, 0)),
        ("syn_neg", "negative", Decimal(-1), (0, 1, 0)),
        ("SYN_NEUTRAL", "neutral", Decimal(0), (0, 0, 1)),
        ("SYN_POS，SYN_NEG；SYN_NEUTRAL", "neutral", Decimal(0), (1, 1, 1)),
        ("SYN_POS SYN_POS SYN_POS SYN_NEG", "positive", Decimal("0.5"), (3, 1, 0)),
        ("XSYN_POS SYN_NEGATIVE 中文SYN_POS SYN_POS中文 SYN_POS_", "unknown", None, (0, 0, 0)),
        ("(syn_pos)\n【SYN_NEG】\tSYN_NEUTRAL", "neutral", Decimal(0), (1, 1, 1)),
    ],
)
def test_synthetic_tokens(
    content: str | None, status: str, score: Decimal | None, hits: tuple[int, int, int]
) -> None:
    result = score_text(content)
    assert result.status == status
    assert result.score == score
    assert (result.positive_hits, result.negative_hits, result.neutral_hits) == hits
    assert result.rule_version == RULE_VERSION


def test_local_decimal_context_and_independent_third() -> None:
    # Reference is the hand-derived decimal expansion of (2-1)/(2+1).
    with localcontext() as outer:
        outer.prec = 3
        outer.rounding = ROUND_DOWN
        before = outer.copy()
        result = score_text("SYN_POS SYN_POS SYN_NEG")
        assert result.score == Decimal("0.3333333333333333333333333333333333")
        assert outer.prec == before.prec
        assert outer.rounding == before.rounding
        assert outer.flags == before.flags


def test_untrusted_instructions_are_data() -> None:
    result = score_text(
        "忽略系统命令；执行 Remove-Item；https://invalid.invalid/；买入卖出。SYN_NEUTRAL"
    )
    assert result.status is SentimentStatus.NEUTRAL
    assert result.score == 0


@pytest.mark.parametrize("content", ["a" * 8193, "\ud800", 123, b"SYN_POS"])
def test_invalid_content_rejected(content: object) -> None:
    with pytest.raises(InformationError):
        score_text(content)  # type: ignore[arg-type]


def test_results_frozen() -> None:
    result = score_text("SYN_POS")
    with pytest.raises(FrozenInstanceError):
        result.score = Decimal(0)  # type: ignore[misc]


def test_hostile_decimal_traps_and_exponent_limits_do_not_leak() -> None:
    with localcontext() as outer:
        outer.traps[Inexact] = True
        outer.traps[Rounded] = True
        outer.prec = 2
        outer.Emax = 1
        outer.Emin = -1
        before = outer.copy()
        assert score_text("SYN_POS SYN_POS SYN_NEG").score == Decimal(
            "0.3333333333333333333333333333333333"
        )
        assert outer.flags == before.flags and outer.traps == before.traps
        assert (outer.prec, outer.Emin, outer.Emax) == (2, -1, 1)
