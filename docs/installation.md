# ComplaintHub — Installation & Setup Guide

ComplaintHub runs purely on the **Python Standard Library**. There are **no external packages (`pip install`)** and **no required environment variables**.

## System Requirements
- **Python 3.10 or later** (verified on **Python 3.11** on Windows)
- Standard-library modules used: `argparse`, `socket`, `threading`, `queue`, `json`, `sqlite3`, `tkinter`, `unittest`, `abc`, `dataclasses`, `datetime`
- Default TCP port: **`5060`** (configurable via `--port`)

## 1. Clone the Repository
```bash
git clone https://github.com/oxzin/ComplaintHub.git
cd ComplaintHub
```

## 2. Verify Your Environment

### Windows
```cmd
python --version
python -c "import tkinter, sqlite3; print('OK')"
```
Both `tkinter` and `sqlite3` are bundled with the standard Windows Python installer.

### macOS
```bash
python3 --version
python3 -c "import tkinter, sqlite3; print('OK')"
```
If Homebrew's `python3` lacks `tkinter`, install the matching `python-tk` formula or use the official python.org installer.

### Linux (Ubuntu / Debian)
```bash
python3 --version
python3 -c "import tkinter, sqlite3; print('OK')"
```
If `tkinter` is missing (`ModuleNotFoundError: No module named 'tkinter'`), install it:
```bash
sudo apt update && sudo apt install -y python3-tk
```

## 3. Run the Server
Use `python` on Windows (or `python3` on macOS/Linux):

```bash
python -m server.server --host 127.0.0.1 --port 5060 --db complaints.db
```

### Server CLI Options
| Flag | Default | Description |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | Bind IP/hostname (`0.0.0.0` to accept LAN connections) |
| `--port` | `5060` | TCP port to listen on (`0`-`65535`; `0` picks an ephemeral port) |
| `--db` | `complaints.db` | Path to the SQLite database file |
| `--max-clients` | `32` | Maximum concurrent active client sessions (`>= 1`) |
| `--idle-timeout` | `120.0` | Idle client timeout in seconds (`> 0`) |

> **Network security note:** Only bind to `0.0.0.0` on a trusted local network (LAN) during multi-device demos, and allow inbound TCP port `5060` in the host firewall. Protocol v1.0 does not include TLS encryption or user authentication.

Press **`Ctrl + C`** in the server terminal for a clean shutdown.

## 4. Run the GUI Client
In a separate terminal:
```bash
python -m gui.app
```
To connect to another machine on the LAN (or a non-default port):
```bash
python -m gui.app --host <SERVER_IP> --port 5060
```

### GUI Client CLI Options
| Flag | Default | Description |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | Target server IP or hostname |
| `--port` | `5060` | Target server TCP port (`1`-`65535`) |
| `--poll-interval` | `3000` | Auto-refresh interval in milliseconds (`>= 0`; `0` disables polling) |

To test multiple clients on one computer, launch `python -m gui.app` in multiple terminal windows.

## 5. Run the Automated Test Suite
```bash
python -m unittest discover -s tests -v
```
Tests run against temporary SQLite files (`tempfile`) and ephemeral ports (`port=0`), leaving `complaints.db` untouched.