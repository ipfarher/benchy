"""Headless `benchy read` / `benchy log`: no GUI, simulated instruments only."""

import csv
import io
import json
import math

import pytest

from benchy import cli

SIM = ["-t", "sim", "-p", "model=PSU", "-p", "latency_ms=0"]


def _rows(source):
    """CSV rows without the ``#`` comment lines; the first one is the header."""
    if isinstance(source, str):
        lines = source.splitlines()
    else:
        with open(source, newline="", encoding="utf-8") as fh:
            lines = list(fh)
    return [row for row in csv.reader(lines) if row and not row[0].startswith("#")]


def test_read_prints_one_line_per_query(capsys):
    assert cli.main(["read", *SIM, "--unit", "V", "MEAS:VOLT? CH1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Benchy,SIM-PSU2")
    assert out[1].startswith("MEAS:VOLT? CH1  =  ")
    value = float(out[1].split("  =  ")[1].removesuffix(" V"))
    assert value == pytest.approx(5.0, abs=0.3)


def test_read_json_is_machine_readable(capsys):
    assert cli.main(["read", *SIM, "--json", "MEAS:VOLT? CH1", "MEAS:CURR? CH1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["transport"] == "sim"
    assert "SIM-PSU2" in payload["idn"]
    assert [v["query"] for v in payload["values"]] == ["MEAS:VOLT? CH1", "MEAS:CURR? CH1"]
    assert payload["values"][0]["value"] == pytest.approx(5.0, abs=0.3)
    assert payload["values"][0]["response"]


def test_read_reports_text_answers_as_text(capsys):
    # The IDN has digits in it; reporting 587846 as a measurement would be wrong.
    assert cli.main(["read", *SIM, "--json", "*IDN?"]) == 0
    value = json.loads(capsys.readouterr().out)["values"][0]
    assert value["value"] is None
    assert "SIM-PSU2" in value["response"]


def test_read_sends_commands_before_the_query(capsys):
    assert cli.main(["read", *SIM, "OUTP OFF", "OUTP?"]) == 0
    assert "OUTP?  =  0" in capsys.readouterr().out


def test_read_requires_a_query():
    with pytest.raises(SystemExit) as exc:  # argparse: queries are required
        cli.main(["read", "-t", "sim"])
    assert exc.value.code == 2


def test_read_rejects_only_writes(capsys):
    assert cli.main(["read", *SIM, "OUTP ON"]) == 2
    assert "ending with '?'" in capsys.readouterr().err


def test_read_unknown_transport(capsys):
    assert cli.main(["read", "-t", "nope", "MEAS:VOLT?"]) == 2
    assert "Unknown connection type" in capsys.readouterr().err


def test_read_rejects_unknown_transport_parameter(capsys):
    assert cli.main(["read", "-t", "sim", "-p", "latency=1", "MEAS:VOLT?"]) == 2
    err = capsys.readouterr().err
    assert "'latency' is not a setting of transport 'sim'" in err
    assert "latency_ms" in err  # the accepted names are listed


def test_read_rejects_a_bad_parameter_value(capsys):
    assert cli.main(["read", "-t", "sim", "-p", "latency_ms=soon", "MEAS:VOLT?"]) == 2
    assert "Invalid value" in capsys.readouterr().err


def test_read_reports_a_failed_connection(capsys):
    # Nothing listens on port 1: the CLI must say so instead of a traceback.
    assert cli.main(["read", "-t", "tcp", "-p", "host=127.0.0.1", "-p", "port=1",
                     "--timeout", "0.3", "MEAS:VOLT?"]) == 1
    assert "Cannot connect" in capsys.readouterr().err


def test_log_writes_count_samples(tmp_path, capsys):
    path = tmp_path / "log.csv"
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT? CH1", "-q", "MEAS:CURR? CH1",
                     "--rate", "200", "--count", "5", "-o", str(path)]) == 0
    rows = _rows(path)
    assert rows[0] == ["timestamp", "epoch_s", "MEAS:VOLT? CH1", "MEAS:CURR? CH1"]
    samples = rows[1:]
    assert len(samples) == 5
    assert all(float(r[2]) == pytest.approx(5.0, abs=0.3) for r in samples)
    times = [float(r[1]) for r in samples]
    assert times == sorted(times) and len(set(times)) == 5
    assert "5 sample(s), 0 error(s)" in capsys.readouterr().err


def test_log_defaults_to_stdout(capsys):
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT?", "--count", "2", "--rate", "200"]) == 0
    captured = capsys.readouterr()
    rows = _rows(captured.out)
    assert rows[0] == ["timestamp", "epoch_s", "MEAS:VOLT?"]
    assert len(rows) == 3  # header + two samples
    assert "-> stdout" in captured.err


def test_log_names_a_single_column(tmp_path):
    path = tmp_path / "named.csv"
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT? CH1", "--name", "CH1 Voltage",
                     "--count", "1", "-o", str(path)]) == 0
    text = path.read_text(encoding="utf-8")
    assert "# column,CH1 Voltage,MEAS:VOLT? CH1" in text
    assert _rows(path)[0] == ["timestamp", "epoch_s", "CH1 Voltage"]


@pytest.mark.parametrize("options,message", [
    (["--count", "0"], "--count must be at least 1"),
    (["--count", "2", "--duration", "0.1"], "either --count or --duration"),
    (["--rate", "0"], "--rate must be greater than zero"),
    (["--rate", "10", "--interval", "1"], "either --rate or --interval"),
    (["--interval", "0"], "--interval must be greater than zero"),
    (["--duration", "0"], "--duration must be greater than zero"),
])
def test_log_validates_its_timing_options(options, message, capsys):
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT?", *options]) == 2
    assert message in capsys.readouterr().err


def test_log_rejects_non_queries(capsys):
    assert cli.main(["log", *SIM, "-q", "OUTP ON", "--count", "1"]) == 2
    assert "is not a query" in capsys.readouterr().err


def test_log_rejects_a_name_for_several_queries(capsys):
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT?", "-q", "MEAS:CURR?",
                     "--name", "x", "--count", "1"]) == 2
    assert "--name only applies to a single --query" in capsys.readouterr().err


def test_log_clamps_to_the_link_speed(tmp_path, capsys):
    path = tmp_path / "slow.csv"
    # 20 ms per answer: asking for 500 Hz must warn and log at the link rate.
    assert cli.main(["log", "-t", "sim", "-p", "model=PSU", "-p", "latency_ms=20",
                     "-q", "MEAS:VOLT?", "--rate", "500", "--count", "2", "-o", str(path)]) == 0
    assert "logging at" in capsys.readouterr().err
    assert len(_rows(path)) == 3  # header + two samples


def test_log_keeps_the_file_on_ctrl_c(tmp_path, monkeypatch, capsys):
    path = tmp_path / "interrupted.csv"

    def interrupted(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_sleep", interrupted)

    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT?", "--rate", "1", "--count", "10",
                     "-o", str(path)]) == 130
    rows = _rows(path)
    assert len(rows) == 2  # header + the one sample taken before the interrupt
    assert "Interrupted." in capsys.readouterr().err


def test_log_keeps_going_after_a_non_numeric_answer(tmp_path):
    path = tmp_path / "text.csv"
    assert cli.main(["log", *SIM, "-q", "*IDN?", "--count", "2", "--rate", "200",
                     "-o", str(path)]) == 0
    values = [row[2] for row in _rows(path)[1:]]
    assert values == ["nan", "nan"]
    assert all(math.isnan(float(v)) for v in values)


def test_log_leaves_stdout_usable(capsys):
    # Writing the CSV to stdout must not close the stream the caller owns.
    assert cli.main(["log", *SIM, "-q", "MEAS:VOLT?", "--count", "1", "--rate", "200"]) == 0
    import sys

    sys.stdout.write("still open\n")
    assert "still open" in capsys.readouterr().out
    assert isinstance(sys.stdout, io.TextIOBase) or hasattr(sys.stdout, "write")
