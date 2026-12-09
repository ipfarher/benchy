"""CSV export of sampled values.

The GUI's *Export* button and the headless ``benchy log`` command write the
same files, so the layout (comment header, timestamps, full precision values)
lives here once.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO


@dataclass(frozen=True)
class LogColumn:
    """One CSV column of a log: what to call it and which query produced it."""

    title: str
    query: str = ""
    unit: str = ""


def timestamp_text(epoch: float) -> str:
    """Local time of ``epoch`` with millisecond resolution (as the GUI writes it)."""
    return datetime.fromtimestamp(epoch).isoformat(timespec="milliseconds")


def value_text(value: float) -> str:
    """Full precision text of a value (``repr``, not a rounded format)."""
    return repr(float(value))


def _open(destination: str | Path | TextIO) -> tuple[TextIO, bool]:
    if isinstance(destination, (str, Path)):
        return open(destination, "w", newline="", encoding="utf-8"), True
    return destination, False


def write_samples_csv(destination: str | Path | TextIO, times: Iterable[float], values: Iterable[float],
                      *, name: str = "", query: str = "", unit: str = "") -> int:
    """Write one monitor's samples; returns the number of rows written.

    ``times`` and ``values`` must have the same length: a shorter value list
    would silently cut the log short (the tail would look like a quiet period).
    """
    times = list(times)
    values = list(values)
    if len(times) != len(values):
        raise ValueError(f"{len(times)} timestamps but {len(values)} values")
    stream, owned = _open(destination)
    try:
        writer = csv.writer(stream)
        writer.writerow(["# monitor", name])
        writer.writerow(["# query", query])
        writer.writerow(["# unit", unit])
        writer.writerow(["timestamp", "epoch_s", "value"])
        for epoch, value in zip(times, values):
            writer.writerow([timestamp_text(epoch), f"{epoch:.6f}", value_text(value)])
    finally:
        if owned:
            stream.close()
    return len(times)


class SampleLogger:
    """Streaming CSV writer for ``benchy log``: one row per sample, flushed.

    Flushing every row costs little at instrument rates and means a crash or a
    Ctrl+C keeps everything logged so far.
    """

    def __init__(self, destination: str | Path | TextIO, columns: Iterable[LogColumn]) -> None:
        self.columns = list(columns)
        if not self.columns:
            raise ValueError("a log needs at least one column")
        self.stream, self._owned = _open(destination)
        self.rows = 0
        self._writer = csv.writer(self.stream)
        self._writer.writerow(["# benchy log"])
        for column in self.columns:
            if column.query and column.title and column.title != column.query:
                self._writer.writerow(["# column", column.title, column.query])
            if column.unit and column.title:
                self._writer.writerow(["# unit", column.title, column.unit])
        self._writer.writerow(["timestamp", "epoch_s", *(c.title for c in self.columns)])
        self._flush()

    def write(self, epoch: float, values: Iterable[float]) -> None:
        values = list(values)
        if len(values) != len(self.columns):
            raise ValueError(f"{len(self.columns)} columns but {len(values)} values")
        self._writer.writerow([timestamp_text(epoch), f"{epoch:.6f}",
                               *(value_text(v) for v in values)])
        self.rows += 1
        self._flush()

    def _flush(self) -> None:
        try:
            self.stream.flush()
        except (OSError, ValueError):  # closed pipe: the data is already out of our hands
            pass

    def close(self) -> None:
        if self._owned:
            self.stream.close()

    def __enter__(self) -> SampleLogger:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
