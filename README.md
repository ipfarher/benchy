<p align="center"><img src="src/benchy/gui/resources/benchy.svg" width="120" alt="Benchy logo"></p>

# Benchy

Monitor and control lab instruments (power supplies, multimeters, signal generators, oscilloscopes, spectrum analyzers...) with SCPI commands, from a single desktop app.

![Benchy running the demo: a spectrum analyzer level as digital readout and trend with statistics, a power supply voltage, a scope peak-to-peak gauge, a mains frequency histogram and a current trend](docs/screenshot.png)

*The built-in demo (`benchy --demo`): five simulated instruments, eight live monitors.*

- **Any SCPI instrument.** Add it, give it a name, and choose how it connects: serial port, **VISA** (USB-TMC, LAN VXI-11/HiSLIP, GPIB), Telnet, TCP socket (LAN) or simulated.
- **Monitors.** Pick any SCPI query (common ones are offered as presets), a sample rate and a display: digital meter, analog gauge, trend chart, digital + trend, or histogram.
- **Sample rate limited by the link.** The rate is estimated from the connection settings, or measured with *Measure link*.
- **Live statistics.** Mean, min, max, peak-to-peak, standard deviation, RMS, median, drift per minute, achieved rate and errors.
- **Alarms** turn the reading red. **CSV export** for every monitor.
- **SCPI console** to send any command by hand.
- **Server/client mode.** Run the app on the lab PC and use it from your laptop over SSH.
- **Demo mode** with simulated instruments, so you can try everything without hardware.
- **Headless commands.** `benchy read` prints values and `benchy log` samples to CSV from a script, no display needed.
- Runs on Linux, Windows and macOS (Python 3.10+).

## Install

You need **Python 3.10 or newer**. Check with `python --version`. Get a newer one from [python.org](https://www.python.org/downloads/) if needed.

```bash
git clone https://github.com/ipfarher/benchy.git benchy && cd benchy
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e .
```

The `pip` upgrade matters: older pip versions fail with *"editable mode currently requires a setup.py based build"*.

On Linux, add yourself to the serial port group once (`sudo usermod -aG dialout $USER`), then log out and back in.

### USB-TMC / VISA

The **VISA** connection method lists the detected instruments. You can also type a resource string, e.g. `USB0::0x1AB1::0x04CE::DS1ZA123::INSTR`, `TCPIP0::192.168.1.50::INSTR` or `TCPIP0::192.168.1.50::hislip0::INSTR`. Set **VISA library** to:
- `@py`: the built-in pure Python VISA. Nothing else to install for LAN instruments.
- `system`: a VISA installed on the computer (NI-VISA, Keysight IO Libraries, R&S VISA). Use this for GPIB, and on Windows when you already have a vendor VISA.

USB-TMC with `@py` needs access to the USB device:
- **Linux:** allow your user to open the instrument. Find the vendor ID with `lsusb` (e.g. `1ab1` for Rigol), then:
  ```bash
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1ab1", MODE="0666"' | sudo tee /etc/udev/rules.d/99-scpi-usbtmc.rules
  sudo udevadm control --reload-rules   # then replug the instrument
  ```
- **macOS:** `brew install libusb`.
- **Windows:** install the instrument vendor's VISA and choose `system`. Simplest option.

## Run

```bash
benchy            # start the app
benchy --demo     # start with simulated instruments
```

1. **Add an instrument** (`Ctrl+I`). Enter a name and type, then choose a connection method and fill in its settings. Press **Test connection** to see the instrument's `*IDN?` answer.
2. **Add a monitor** (`Ctrl+M`). Choose the instrument, pick a **Preset** or type a SCPI query, and press **Test** to check the answer. Then set the sample rate (capped at what the link can do) and the display type.
3. The monitor starts right away. Use ▶ / ■ on each monitor, or **F5** / **F6** to start or stop all of them.

Other handy shortcuts:
- Change the display type from a monitor's header at any time.
- **Σ** shows or hides the statistics, **↺** resets them, **⇩** exports CSV.
- In the trend chart, uncheck **Auto** to set the vertical scale like on an oscilloscope: units per division (the arrows step 1-2-5, or type e.g. `20m`) and the **Offset**, the value at the centre of the screen. **Autoset** fits the visible data. The scale is saved with the monitor.
- `Ctrl+K` opens the SCPI console, `Ctrl+T` tiles the windows.
- *File → Save/Open workspace* saves your setup. The last setup is restored automatically at startup.

## Scripting and logging (no GUI)

Two commands work without a display, for scripts, cron jobs and CI:

```bash
# One reading per query, printed (the link settings go after -t / -p)
benchy read -t serial -p port=/dev/ttyUSB0 -p baudrate=115200 --unit V "MEAS:VOLT? CH1"
benchy read -t tcp -p host=192.168.1.50 --json "*IDN?" "MEAS:CURR?"

# Log V and I together at 5 Hz for a minute into a CSV file
benchy log -t tcp -p host=192.168.1.50 -q "MEAS:VOLT? CH1" -q "MEAS:CURR? CH1" \
  --rate 5 --duration 60 -o run.csv
```

- `-p KEY=VALUE` accepts every setting the chosen connection type offers (`benchy` shows them in the GUI's connection form). A wrong name is reported with the list of valid ones.
- `--count N`, `--duration S`, `--rate HZ` and `--interval S` shape the log; without an output file the CSV goes to stdout, so `benchy log … | …` works.
- The request rate is capped at what the link can carry (measured or estimated); a warning says so.
- Values are written with full precision, one flushed row per sample, so an interrupted run keeps everything logged so far.
- Leave out `-t` to try it against a simulated instrument: `benchy log -q "MEAS:VOLT? CH1" --count 5`.

## Remote use (server / client)

The instruments are connected to a lab PC, and you want to use the app from your own machine. Install Benchy on **both** computers as shown above.

### Share from the GUI

1. On the lab PC, open Benchy and choose **Remote → Share this computer…**:
   - **Through SSH only** (recommended): your machine connects over SSH, so the lab PC needs an SSH server.
   - **Local network**: no SSH needed. Clients connect straight to the lab PC with a token. The traffic is not encrypted, so use it only on a network you trust. The first time, the firewall may ask to allow Python.

   The status bar then shows *⇄ Shared…*. Choose the menu entry again to stop sharing.
2. On your machine, open Benchy and choose **Remote → Connect to server…**:
   - SSH: choose **Through SSH**, enter `user@lab-pc`, and connect. If Benchy is not on the lab PC's PATH, fill in **Remote command** too (see [Windows lab PC](#windows-lab-pc)).
   - Local network: choose **Direct TCP**, and enter the host, port and token shown in the lab PC's share dialog.

Both windows now show the same instruments and monitors, and changes made in either one appear in the other. The lab PC keeps measuring when you disconnect. Closing Benchy on the lab PC stops sharing.

### Start from the command line

On your machine:

```bash
benchy client user@lab-pc
```

This opens an SSH tunnel, starts `benchy server` on the lab PC, and opens the normal GUI. Everything you do runs on the lab PC. Closing the GUI stops that server. You can also connect from the GUI with **Remote → Connect to server…**.

- Use SSH keys (`ssh-copy-id user@lab-pc`) so you are not asked for a password.
- If `benchy` is not on the remote PATH (for example, it is installed in a venv), pass `--remote-command ~/benchy/.venv/bin/benchy`.
- To **keep measuring while you are disconnected**, share from the GUI on the lab PC (see above), or start the server there yourself (for example in `tmux`): `benchy server`. `benchy client` uses a Benchy that is already sharing instead of starting a new one.
- The server only listens on `127.0.0.1`, so it can only be reached through SSH. Add `--token SECRET` for extra protection.

### Windows lab PC

The lab PC needs the OpenSSH server running (*Settings → System → Optional features → OpenSSH Server*), and Benchy installed in a venv as shown above, for example in `C:\benchy`. Check it with `C:\benchy\.venv\Scripts\benchy.exe --version`.

The venv is not on the PATH over SSH, so the client fails with *"'benchy' is not recognized as an internal or external command"*. Pass the full path instead:

```bash
benchy client user@lab-pc --remote-command 'C:\benchy\.venv\Scripts\benchy.exe'
```

Keep the single quotes so your shell does not eat the backslashes. If the path has spaces, add double quotes inside: `'"C:\Program Files\benchy\.venv\Scripts\benchy.exe"'`. In the GUI, enter the path in the **Remote command** field. It is remembered.

## Testing without hardware

- `benchy --demo`, or **File → Load demo**: five simulated instruments with live monitors.
- Add an instrument with connection method **Simulated**, and choose the model: `PSU`, `DMM`, `SIGGEN`, `SCOPE` or `SA`.
- Test the real LAN/Telnet code with a simulated instrument on a TCP port:
  ```bash
  benchy simserver --model DMM --port 5025                    # use "TCP/IP socket", 127.0.0.1:5025
  benchy simserver --model PSU --port 5024 --prompt "SCPI> "  # use "Telnet" with prompt "SCPI> "
  ```
- `benchy ports` lists the serial ports.

## Build a standalone app

```bash
pip install -e ".[dev]"
pyinstaller --name benchy --windowed --collect-submodules benchy --collect-data benchy \
  --icon src/benchy/gui/resources/benchy.ico \
  --add-data LICENSE:. --add-data THIRD_PARTY_NOTICES.md:. --add-data licenses:licenses \
  src/benchy/__main__.py
```

The result is in `dist/benchy/`. Build on each OS you want to ship to. Keep the folder build (no `--onefile`): Qt is licensed under the LGPL, which lets users replace its libraries, and that needs them as separate files. The `--add-data` options include the license files the app must be shipped with.

## Run the tests

```bash
pip install -e ".[dev]"
pytest
```

## Architecture

The code is layered. Each layer only uses the one below it, and the GUI only talks to a `Backend`:

```
 gui/  (PySide6)        Main window, dialogs, monitor windows, views
        │  Backend API (plain JSON data)
        ├── LocalBackend ──────────────── same process
        └── RemoteBackend ── SSH ──► remote/server.py ──► LocalBackend on the lab PC
 core/backend.py        Facade: instruments, monitors, poll(), workspaces
 core/acquisition.py    One sampling thread per instrument, ring buffers, statistics
 core/instrument.py     Thread-safe connection to one instrument
 core/transports/       serial · visa · telnet · tcp · sim   (plugin registry)
 simulator/             SCPI parser + simulated instruments
```

| Folder | Contents |
|---|---|
| `src/benchy/core/` | Logic, without Qt (can run headless) |
| `src/benchy/core/transports/` | Connection methods |
| `src/benchy/gui/views/` | Display types |
| `src/benchy/remote/` | Server and client mode |
| `src/benchy/simulator/` | Demo instruments |
| `tests/` | pytest suite (GUI tests run headless) |

### Extending

- **New connection method** (e.g. a vendor-specific API): subclass `Transport` in `core/transports/`. Implement `_open_impl`, `_close_impl`, `_send` and `_recv`, declare the settings in `specific_parameters()`, and add `@register_transport`. The GUI form is generated automatically. External packages can also register through the `benchy.transports` entry point.
- **New display**: subclass `MonitorView` in `gui/views/`, implement `set_data()`, and add it to `VIEW_TYPES`.
- **New presets**: edit `core/presets.py`.
- **New simulated instrument**: subclass `SimInstrument` in `simulator/models.py`.

## License

MIT, see [LICENSE](LICENSE). The libraries Benchy uses, and their licenses, are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
