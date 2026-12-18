# ComplaintHub

**ComplaintHub** is a desktop client-server complaint management application built with Python TCP sockets (`JSON Lines`), SQLite, and Tkinter (MVVM architecture) — evolved from *ComplaintCLI* for the **EF234302 Object-Oriented Programming** final project at Institut Teknologi Sepuluh Nopember (ITS).

Users and operators can submit, search, filter, resolve, and delete complaints concurrently against a centralized TCP server designed to handle both server-down and client-down failures cleanly.

- **Repository:** [https://github.com/oxzin/ComplaintHub](https://github.com/oxzin/ComplaintHub)

## Team & Ownership
| Name | Student ID (NRP) | Role & Components | Contribution |
| :--- | :--- | :--- | :--- |
| Muhammad Kholid Zulfikar | 5025251166 | Server & Protocol, SQLite Repository, Client Proxy & Stub, GUI & ViewModel (MVVM), Testing & Documentation | 100% |

## Key Features
- **R1-R3, R5-R6:** Add complaints (default status `Belum Selesai`), list all complaints, mark complaints `Selesai` (idempotent), delete by ID (with confirmation dialog), and perform case-insensitive search combined with status filtering (`Semua`, `Belum Selesai`, `Selesai`).
- **R4 (Persistence):** Stored permanently in SQLite via `SqliteComplaintRepository`; data survives server restarts.
- **R7 (Concurrency & Resilience):** Handles concurrent TCP clients (`ThreadPoolExecutor` + `threading.Lock`), enforces timeouts and retry backoff (`0.5s -> 1.0s -> 2.0s`) on safe reads, avoids auto-retry on `add` to prevent duplicates, preserves unsent drafts on server failure, and cleanly releases sockets on abrupt client disconnects.
- **Privacy (Data Minimization):** Stores only `title`, `description`, `status`, and `created_at` (no names, phone numbers, or sensitive personal IDs).

## Requirements
- **Python 3.10+** (verified on **Python 3.11** on Windows)
- **No external dependencies** (`pip install` is not required) and no environment variables.
- Standard-library modules: `argparse`, `socket`, `threading`, `queue`, `json`, `sqlite3`, `tkinter`, `unittest`, `abc`, `dataclasses`, `datetime`.

## Quick Start

### 1. Start the Server
```bash
python -m server.server --host 127.0.0.1 --port 5060 --db complaints.db
```

### 2. Start the GUI Client (separate terminal)
```bash
python -m gui.app --host 127.0.0.1 --port 5060 --poll-interval 3000
```
*(All flags are optional and default to the values shown. Use `python3` on macOS/Linux. See `docs/installation.md` for OS-specific steps and LAN firewall notes.)*

### 3. Run Tests
```bash
python -m unittest discover -s tests -v
```

## Using It
See [`docs/user-guide.md`](docs/user-guide.md) for step-by-step usage instructions.

## Verified Test & Benchmark Summary
Run on commit `f3bce77` (Windows, Python 3.11, loopback `127.0.0.1`):
- **Full suite (`tests/`):** **48 tests in `2.743 s` — `OK`** (repository contract, protocol unit, client stub server, headless ViewModel, 20-client concurrency, and failure modes).
- **20-client concurrency benchmark (140 requests):** `elapsed=0.252 s`, **`throughput=555.1 req/s`**, `min=4.60 ms`, `avg=33.80 ms`, **`p95=55.35 ms`**, **`max=55.75 ms`**, `0` lost updates.

## Project Structure
```text
ComplaintHub/
├── common/      # models.py, json_lines.py
├── server/      # repository.py, protocol.py, server.py
├── client/      # errors.py, proxy.py, stub.py
├── gui/         # viewmodel.py, app.py
├── tests/       # 6 unittest suites (48 tests)
├── docs/        # design, protocol, user-guide, installation, performance, troubleshooting
├── .gitignore
└── README.md
```

## Documentation
- [`docs/design.md`](docs/design.md) — Pitch, 5-component architecture, 3 interface boundaries, and UML class diagram
- [`docs/protocol.md`](docs/protocol.md) — JSON Lines wire protocol, error codes, session state machine, and flowchart
- [`docs/user-guide.md`](docs/user-guide.md) — End-user guide
- [`docs/installation.md`](docs/installation.md) — Setup across Windows, macOS, Linux, and CLI options for server & GUI
- [`docs/performance.md`](docs/performance.md) — Performance targets, test method, and benchmark results
- [`docs/troubleshooting.md`](docs/troubleshooting.md) — Error codes, symptoms, causes, and remedies