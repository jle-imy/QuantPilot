"""Explicit synthetic daily decision clock, never an exchange clock approximation."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from quantpilot.backtest.contracts import EventTime, Phase
from quantpilot.information.contracts import InformationError, utc


@dataclass(frozen=True, slots=True)
class SyntheticInformationClock:
    version: str = "synthetic-close-1600-plus08-v1"

    def __post_init__(self) -> None:
        if self.version != "synthetic-close-1600-plus08-v1":
            raise InformationError("unsupported information clock")

    def on_date(self, day: date) -> datetime:
        self.__post_init__()
        if type(day) is not date:
            raise InformationError("decision day requires date")
        result = datetime.combine(day, time(16), timezone(timedelta(hours=8)))
        utc(result)
        return result

    def at(self, event_time: EventTime) -> datetime:
        if not isinstance(event_time, EventTime):
            raise InformationError("decision clock requires EventTime")
        event_time.__post_init__()
        if event_time.phase is not Phase.DECIDE:
            raise InformationError("only synthetic DECIDE has an information clock mapping")
        return self.on_date(event_time.day)
