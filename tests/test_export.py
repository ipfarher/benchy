"""Tests for the CSV writers shared by the GUI export button and `benchy log`."""

import csv
import io
import math
from datetime import datetime

import pytest

from benchy.core.export import (
    LogColumn,
    SampleLogger,
    timestamp_text,
    value_text,
    write_samples_csv,
)


def _read(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return fh.read()


def _rows(path):
    """CSV rows without the ``#`` comment lines; the first one is the header."""
    with open(path, newline="", encoding="utf-8") as fh:
        return [row for row in csv.reader(fh) if row and not row[0].startswith("#")]



def test_write_samples_csv_keeps_the_gui_layout(tmp_path):
    path = tmp_path / "monitor.csv"
    epoch = 1700000000.5
    rows = write_samples_csv(path, [epoch], [1.2345678901234],
                             name="CH1 Voltage", query="MEAS:VOLT? CH1", unit="V")
    assert rows == 1
    stamp = datetime.fromtimestamp(epoch).isoformat(timespec="milliseconds")
    assert _read(path) == (
        "# monitor,CH1 Voltage\r\n"
        "# query,MEAS:VOLT? CH1\r\n"
        "# unit,V\r\n"
        "timestamp,epoch_s,value\r\n"
        f"{stamp},1700000000.500000,1.2345678901234\r\n"
    )


def test_write_samples_csv_keeps_full_precision(tmp_path):
    path = tmp_path / "precise.csv"
    value = 1.0 / 3.0
    write_samples_csv(path, [1.0], [value], query="MEAS:VOLT?")
    last = _read(path).splitlines()[-1]
    assert csv.reader([last]).__next__()[2] == value_text(value)
    assert float(last.rsplit(",", 1)[1]) == value


def test_write_samples_csv_refuses_length_mismatch(tmp_path):
    with pytest.raises(ValueError, match="3 timestamps but 2 values"):
        write_samples_csv(tmp_path / "x.csv", [1.0, 2.0, 3.0], [1.0, 2.0])


def test_timestamp_text_has_milliseconds():
    assert timestamp_text(1700000000.1234).endswith(".123")


def test_sample_logger_writes_one_row_per_sample(tmp_path):
    path = tmp_path / "log.csv"
    columns = [LogColumn("CH1 Voltage", "MEAS:VOLT? CH1", "V"), LogColumn("CH1 Current", "MEAS:CURR? CH1", "A")]
    with SampleLogger(path, columns) as logger:
        logger.write(1000.0, [5.0, 0.25])
        logger.write(1001.0, [math.nan, 0.5])
        assert logger.rows == 2
    lines = _read(path).splitlines()
    assert lines[0] == "# benchy log"
    assert "# column,CH1 Voltage,MEAS:VOLT? CH1" in lines
    assert "# unit,CH1 Current,A" in lines
    assert lines[-3] == "timestamp,epoch_s,CH1 Voltage,CH1 Current"
    assert lines[-2] == f"{timestamp_text(1000.0)},1000.000000,5.0,0.25"
    assert lines[-1] == f"{timestamp_text(1001.0)},1001.000000,nan,0.5"


def test_sample_logger_flushes_each_row(tmp_path):
    path = tmp_path / "flush.csv"
    logger = SampleLogger(path, [LogColumn("v", "MEAS:VOLT?")])
    try:
        logger.write(1.0, [1.0])
        # A crash right now must not lose the row: read the file while it is open.
        assert _read(path).splitlines()[-1].endswith(",1.0")
        assert _rows(path)[1] == [f"{timestamp_text(1.0)}", "1.000000", "1.0"]
    finally:
        logger.close()


def test_sample_logger_quotes_queries_containing_commas(tmp_path):
    path = tmp_path / "quoted.csv"
    with SampleLogger(path, [LogColumn(":MEAS:ITEM? VPP,CHAN1")]) as logger:
        logger.write(1.0, [2.0])
    lines = _read(path).splitlines()
    header = next(csv.reader([lines[1]]))
    assert header == ["timestamp", "epoch_s", ":MEAS:ITEM? VPP,CHAN1"]
    row = next(csv.reader([lines[2]]))
    assert row[2] == "2.0"


def test_sample_logger_refuses_wrong_value_count(tmp_path):
    with SampleLogger(tmp_path / "x.csv", [LogColumn("a"), LogColumn("b")]) as logger, \
            pytest.raises(ValueError, match="2 columns but 1 values"):
        logger.write(1.0, [1.0])


def test_sample_logger_leaves_borrowed_streams_open():
    stream = io.StringIO()
    with SampleLogger(stream, [LogColumn("v", "MEAS:VOLT?")]) as logger:
        logger.write(1.0, [1.0])
    assert not stream.closed
    assert stream.getvalue().splitlines()[-1].endswith(",1.0")
