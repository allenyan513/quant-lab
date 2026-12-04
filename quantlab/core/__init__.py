"""Foundations shared by all layers: configuration, database, run records, logging, error types."""
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")    # trading days and the pipeline's schedule are US Eastern dates and times
