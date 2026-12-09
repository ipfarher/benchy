"""Command line entry point.

    benchy                      start the GUI
    benchy --demo               GUI with simulated instruments
    benchy read QUERY…          print values from an instrument (scripting)
    benchy log -q QUERY…        sample to CSV, no GUI needed
    benchy server               headless server (use it through SSH)
    benchy client user@host     GUI driving a remote server over SSH
    benchy simserver            simulated instrument on a TCP port
    benchy ports                list serial ports
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import time

from benchy import __version__
from benchy.core.export import LogColumn, SampleLogger
from benchy.core.instrument import Instrument
from benchy.core.models import InstrumentConfig
from benchy.core.parsing import parse_value
from benchy.core.transports import TransportError, get_transport_class
from benchy.core.units import format_eng
from benchy.remote.protocol import DEFAULT_PORT

log = logging.getLogger(__name__)

# A log aborts after this many failed samples in a row: one lost answer is
# noise, a dead link must not fill the file with empty rows.
MAX_CONSECUTIVE_ERRORS = 3


def _sleep(seconds: float) -> None:
    """Indirection so tests can interrupt the log loop without touching `time`."""
    time.sleep(seconds)


class UsageError(Exception):
    """Bad command line; ``main`` reports it and exits with status 2."""


# SCPI puts the channel after the question mark ("MEAS:VOLT? CH1"), so the
# command word, not the last character of the line, decides query vs command.
_NUMERIC_RESPONSE = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*[^\d\s]{0,6}$")
_BOOLEAN_RESPONSE = {"ON", "OFF", "TRUE", "FALSE", "1", "0"}


def _is_query(text: str) -> bool:
    """True for ``MEAS:VOLT?``, ``MEAS:VOLT? CH1`` and ``:MEAS:ITEM? VPP,CHAN1``."""
    words = text.split()
    return bool(words) and "?" in words[0]


def _looks_numeric(response: str) -> bool:
    """True when the whole answer is a number (with an optional unit).

    ``*IDN?`` answers like ``Benchy,SIM-PSU2,SIM587846,1.0.0`` contain digits,
    but handing that to ``parse_value`` would report 587846 as a measurement.
    """
    text = response.strip().strip('"')
    if text.upper() in _BOOLEAN_RESPONSE:
        return True
    return bool(_NUMERIC_RESPONSE.match(text))


def _quiet(args: argparse.Namespace) -> None:
    """Headless commands print their result, not connection chatter."""
    if not getattr(args, "verbose", False):
        logging.getLogger("benchy").setLevel(logging.WARNING)


def _number_text(value: float, unit: str) -> str:
    """Engineering text with a unit; without one, a prefix alone ("444.23 m") is noise."""
    return format_eng(value, unit) if unit else f"{value:.6g}"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="benchy", description="Monitor and control SCPI instruments.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    p.add_argument("--demo", action="store_true", help="start with simulated instruments")
    p.add_argument("--workspace", metavar="FILE", help="open a workspace file")
    sub = p.add_subparsers(dest="command")

    g = sub.add_parser("gui", help="start the graphical interface (default)")
    g.add_argument("--demo", action="store_true", help="start with simulated instruments")
    g.add_argument("--workspace", metavar="FILE", help="open a workspace file")

    r = sub.add_parser("read", help="query an instrument and print the values (no GUI)")
    r.add_argument("queries", nargs="+", metavar="QUERY", help="SCPI query, e.g. 'MEAS:VOLT? CH1'")
    r.add_argument("--unit", default="", help="unit shown after each number, e.g. V")
    r.add_argument("--json", action="store_true", help="machine readable output")
    _add_link_options(r)

    lg = sub.add_parser("log", help="sample SCPI queries into a CSV file (no GUI)")
    lg.add_argument("-q", "--query", action="append", required=True, metavar="QUERY",
                    help="SCPI query; repeat it to log several at once")
    lg.add_argument("-o", "--output", metavar="FILE", help="CSV file to write (default: stdout)")
    lg.add_argument("--name", help="column title (only with a single query)")
    lg.add_argument("--rate", type=float, metavar="HZ", help="samples per second (default 1)")
    lg.add_argument("--interval", type=float, metavar="S", help="seconds between samples")
    lg.add_argument("--count", type=int, metavar="N", help="stop after N samples (default 10)")
    lg.add_argument("--duration", type=float, metavar="S", help="stop after S seconds")
    _add_link_options(lg)

    s = sub.add_parser("server", help="run headless; GUIs connect with 'benchy client'")
    s.add_argument("--host", default="127.0.0.1",
                   help="listen address (default 127.0.0.1 = reachable only through SSH)")
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    s.add_argument("--token", help="require this shared secret from clients")
    s.add_argument("--demo", action="store_true", help="load the demo instruments")
    s.add_argument("--workspace", metavar="FILE", help="load a workspace file")
    s.add_argument("--exit-on-eof", action="store_true", help=argparse.SUPPRESS)

    c = sub.add_parser("client", help="GUI connected to a remote server")
    c.add_argument("target", nargs="?", default="", help="SSH target user@host (omit with --direct)")
    c.add_argument("--port", type=int, default=DEFAULT_PORT, help="server port on the remote side")
    c.add_argument("--ssh-port", type=int, default=22)
    c.add_argument("--no-start-server", action="store_true",
                   help="the server is already running remotely; only open the tunnel")
    c.add_argument("--remote-command", default="benchy", help="how to run benchy on the remote host")
    c.add_argument("--server-args", default="", help="extra args for the remote server, e.g. '--demo'")
    c.add_argument("--direct", metavar="HOST", help="connect without SSH to HOST:--port")
    c.add_argument("--token")

    ss = sub.add_parser("simserver", help="serve a simulated instrument over TCP")
    ss.add_argument("--model", default="PSU", help="PSU, DMM, SIGGEN, SCOPE or SA")
    ss.add_argument("--host", default="127.0.0.1")
    ss.add_argument("--port", type=int, default=5025)
    ss.add_argument("--prompt", default="", help="Telnet style prompt, e.g. 'SCPI> '")

    sub.add_parser("ports", help="list serial ports")
    return p


def _add_link_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("-t", "--transport", default="sim",
                   help="connection type: sim, serial, tcp or visa (default sim)")
    p.add_argument("-p", "--param", action="append", default=[], metavar="KEY=VALUE",
                   help="transport setting, e.g. -p port=/dev/ttyUSB0 -p baudrate=115200")
    p.add_argument("--init", action="append", default=[], metavar="SCPI",
                   help="command sent after connecting; repeatable")
    p.add_argument("--timeout", type=float, metavar="S", help="answer timeout in seconds")


def _instrument_from_args(args: argparse.Namespace) -> Instrument:
    """Build an Instrument from ``-t/-p/--init/--timeout``, checking every setting."""
    try:
        cls = get_transport_class(args.transport)
    except TransportError as exc:
        raise UsageError(str(exc)) from None
    known = {p.name: p for p in cls.parameters()}
    params: dict[str, object] = {}
    for spec in args.param:
        key, sep, raw = spec.partition("=")
        key = key.strip()
        if not sep or not key:
            raise UsageError(f"--param expects KEY=VALUE, got {spec!r}")
        if key not in known:
            raise UsageError(f"'{key}' is not a setting of transport '{args.transport}'. "
                             f"Available: {', '.join(sorted(known))}")
        try:
            params[key] = known[key].coerce(raw)
        except TransportError as exc:
            raise UsageError(str(exc)) from None
    if args.timeout is not None:
        if args.timeout <= 0:
            raise UsageError("--timeout must be greater than zero")
        params["timeout"] = float(args.timeout)
    config = InstrumentConfig(name="benchy-cli", transport=args.transport, params=params,
                              init_commands=list(args.init))
    return Instrument(config)


def _connect(inst: Instrument) -> str:
    try:
        return inst.connect()
    except TransportError as exc:
        raise TransportError(f"Cannot connect: {exc}") from None


def _cmd_read(args: argparse.Namespace) -> int:
    _quiet(args)
    queries = [q for q in args.queries if q.strip()]
    if not any(_is_query(q) for q in queries):
        raise UsageError("give at least one query ending with '?' (e.g. 'MEAS:VOLT?')")
    inst = _instrument_from_args(args)
    idn = _connect(inst)
    results = []
    try:
        for query in queries:
            if not _is_query(query):
                inst.write(query)
                continue
            try:
                response = inst.query(query)
            except TransportError as exc:
                print(f"error: {query}: {exc}", file=sys.stderr)
                return 1
            value = None
            if _looks_numeric(response):
                try:
                    value = parse_value(response)
                except ValueError:
                    value = None
            if value is not None and not math.isfinite(value):
                value = None  # 9.9E37 means "overload", not a reading
            results.append({"query": query, "response": response, "value": value})
    finally:
        inst.disconnect()

    if args.json:
        print(json.dumps({"transport": args.transport, "idn": idn, "values": results}, indent=2))
        return 0
    print(f"{idn}  ({args.transport})")
    for item in results:
        if item["value"] is None:
            print(f"{item['query']}  =  {item['response']}")
        else:
            print(f"{item['query']}  =  {_number_text(item['value'], args.unit)}")
    return 0


def _log_timing(args: argparse.Namespace) -> tuple[float, int | None, float | None]:
    """(period in seconds, sample count or None, duration or None) from the options."""
    if args.rate is not None and args.interval is not None:
        raise UsageError("use either --rate or --interval, not both")
    rate = args.rate
    if rate is None and args.interval is not None:
        if args.interval <= 0:
            raise UsageError("--interval must be greater than zero")
        rate = 1.0 / args.interval
    if rate is None:
        rate = 1.0
    if rate <= 0 or not math.isfinite(rate):
        raise UsageError("--rate must be greater than zero")
    if args.count is not None and args.count < 1:
        raise UsageError("--count must be at least 1")
    if args.duration is not None and args.duration <= 0:
        raise UsageError("--duration must be greater than zero")
    count = args.count
    duration = args.duration
    if count is None and duration is None:
        count = 10
    elif count is not None and duration is not None:
        raise UsageError("use either --count or --duration, not both")
    return 1.0 / rate, count, duration


def _cmd_log(args: argparse.Namespace) -> int:
    _quiet(args)
    queries = [q.strip() for q in args.query if q.strip()]
    if not queries:
        raise UsageError("-q/--query needs a SCPI query")
    for query in queries:
        if not _is_query(query):
            raise UsageError(f"'{query}' is not a query; logging reads values, "
                             f"so it must be written like 'MEAS:VOLT?'")
    if args.name and len(queries) > 1:
        raise UsageError("--name only applies to a single --query")
    period, count, duration = _log_timing(args)
    columns = [LogColumn(title=args.name or query, query=query) for query in queries]

    inst = _instrument_from_args(args)
    _connect(inst)
    try:
        cap, _measured = inst.max_rate()
        per_sample = cap / len(queries)  # every query costs one round trip
        if period < 1.0 / per_sample:
            period = 1.0 / per_sample
            print(f"warning: the link supports about {per_sample:g} samples/s, "
                  f"logging at {per_sample:g} Hz", file=sys.stderr)

        destination = args.output or sys.stdout
        logger = SampleLogger(destination, columns)
        if args.output:
            print(f"Logging {', '.join(queries)} at {1.0 / period:g} Hz to {args.output}",
                  file=sys.stderr)
        started = time.monotonic()
        samples = errors = consecutive = 0
        aborted = ""
        try:
            next_due = started
            while True:
                if count is not None and samples >= count:
                    break
                if duration is not None and time.monotonic() - started >= duration:
                    break
                stamp = time.time()
                values: list[float] = []
                link_error = ""
                unparsed = False
                for query in queries:
                    try:
                        response = inst.query(query)
                    except TransportError as exc:
                        link_error = str(exc)
                        break
                    if _looks_numeric(response):
                        try:
                            values.append(parse_value(response))
                            continue
                        except ValueError:
                            pass
                    values.append(math.nan)  # answered, but not with a number
                    unparsed = True
                if link_error:
                    errors += 1
                    consecutive += 1
                    if consecutive >= MAX_CONSECUTIVE_ERRORS:
                        aborted = link_error
                        break
                else:
                    consecutive = 0
                    errors += 1 if unparsed else 0
                    logger.write(stamp, values)
                    samples += 1
                next_due += period
                delay = next_due - time.monotonic()
                if delay > 0:
                    _sleep(delay)
        except KeyboardInterrupt:
            print("Interrupted.", file=sys.stderr)
            aborted = "interrupted"
        finally:
            logger.close()

        where = args.output or "stdout"
        summary = f"{samples} sample(s), {errors} error(s) -> {where}"
        if aborted and aborted != "interrupted":
            print(f"error: {aborted}", file=sys.stderr)
            print(f"stopped after {summary}", file=sys.stderr)
            return 1
        print(f"logged {summary}", file=sys.stderr)
        return 130 if aborted == "interrupted" else 0
    finally:
        inst.disconnect()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    cmd = args.command or "gui"

    try:
        if cmd == "read":
            return _cmd_read(args)
        if cmd == "log":
            return _cmd_log(args)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except TransportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if cmd == "gui":
        from benchy.gui.app import run_gui

        return run_gui(demo=args.demo, workspace=args.workspace)

    if cmd == "server":
        from benchy.remote.server import run_server

        workspace = None
        if args.workspace:
            with open(args.workspace, encoding="utf-8") as fh:
                workspace = json.load(fh)
        run_server(args.host, args.port, demo=args.demo, workspace=workspace,
                   token=args.token, exit_on_stdin_eof=args.exit_on_eof)
        return 0

    if cmd == "client":
        from benchy.gui.app import run_gui
        from benchy.remote.client import connect_remote

        if not args.target and not args.direct:
            print("Give an SSH target (user@host) or --direct HOST", file=sys.stderr)
            return 2
        where = args.target or f"{args.direct}:{args.port}"
        print(f"Connecting to {where} …", flush=True)
        try:
            backend = connect_remote(target=args.target, host=args.direct or "127.0.0.1", port=args.port,
                                     ssh_port=args.ssh_port, start_server=not args.no_start_server,
                                     remote_command=args.remote_command, server_args=args.server_args,
                                     token=args.token)
        except Exception as exc:  # noqa: BLE001
            print(f"Connection failed: {exc}", file=sys.stderr)
            return 1
        return run_gui(remote=backend)

    if cmd == "simserver":
        from benchy.simulator.server import make_server

        server = make_server(args.model, args.host, args.port, args.prompt)
        print(f"Simulated {args.model} on {args.host}:{args.port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    if cmd == "ports":
        from serial.tools import list_ports

        ports = sorted(list_ports.comports(), key=lambda p: p.device)
        for port in ports:
            print(f"{port.device:20s} {port.description}")
        if not ports:
            print("No serial ports found")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
