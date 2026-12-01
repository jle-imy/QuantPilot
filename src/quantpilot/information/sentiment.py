"""Deterministic synthetic tokens; no Chinese financial-language inference."""

import unicodedata
from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum

from quantpilot.indicators.precision import indicator_context
from quantpilot.information.contracts import text_value

RULE_VERSION = "synthetic-lexicon-v1"


class SentimentStatus(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    UNKNOWN = "unknown"
    PENDING = "pending"


@dataclass(frozen=True, slots=True)
class SentimentResult:
    status: SentimentStatus
    score: Decimal | None
    positive_hits: int
    negative_hits: int
    neutral_hits: int
    rule_version: str = RULE_VERSION


def score_text(content: str | None) -> SentimentResult:
    """Score complete synthetic tokens separated by whitespace or punctuation.

    Underscores belong to tokens; all other Unicode punctuation splits tokens.
    Chinese prose, URLs and instructions are inert text. None means no body yet.
    """
    if content is None:
        return SentimentResult(SentimentStatus.PENDING, None, 0, 0, 0)
    text_value(content, "content")
    separated = "".join(
        " " if char != "_" and (char.isspace() or unicodedata.category(char)[0] == "P") else char
        for char in content
    )
    tokens = separated.upper().split()
    positive, negative, neutral = (
        tokens.count(token) for token in ("SYN_POS", "SYN_NEG", "SYN_NEUTRAL")
    )
    if positive + negative:
        with localcontext(indicator_context()):
            score = Decimal(positive - negative) / Decimal(positive + negative)
    elif neutral:
        score = Decimal(0)
    else:
        return SentimentResult(SentimentStatus.UNKNOWN, None, positive, negative, neutral)
    status = (
        SentimentStatus.POSITIVE
        if score > 0
        else SentimentStatus.NEGATIVE
        if score < 0
        else SentimentStatus.NEUTRAL
    )
    return SentimentResult(status, score, positive, negative, neutral)
