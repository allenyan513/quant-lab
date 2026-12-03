"""Foundations shared by all layers: configuration, database, run records, logging, error types."""
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")    # the rating day and the deadline are both US Eastern dates and times
