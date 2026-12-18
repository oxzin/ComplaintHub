# ComplaintHub

A GUI- and TCP socket-based client–server complaint management application built with Python 3.10+ standard library only (zero external dependencies). Evolved from `ComplaintCLI`, ComplaintHub centralizes complaints in a thread-safe SQLite database so multiple desktop clients can submit, search, resolve, and delete complaints concurrently while handling server/client failures gracefully.

## Author
- **Muhammad Kholid Zulfikar** (NRP `5025251166`) — 100% (Server, Database Repository, Client Proxy, Tkinter GUI/ViewModel, Testing & Documentation)

## Requirements
- Python 3.10 or later (with `sqlite3` and `tkinter` included; on Linux install `python3-tk` if missing)
- No `pip install` packages required

## Quick Start (Run Locally)

1. Start the server (Terminal 1):
   ```bash
   python -m server.server --host 127.0.0.1 --port 5060 --db complaints.db
   ```
2. Start one or more GUI clients (Terminal 2, Terminal 3, ...):
   ```bash
   python -m gui.app --host 127.0.0.1 --port 5060
   ```

## Running Tests
```bash
python -m unittest discover -s tests -v
```

## Documentation
- [Protocol Specification](docs/protocol.md)
- [Architecture & Design](docs/design.md)
- [User Guide](docs/user-guide.md) *(added in Phase 4)*
- [Installation Guide](docs/installation.md) *(added in Phase 4)*
- [Performance Criteria](docs/performance.md) *(added in Phase 4)*
- [Troubleshooting Guide](docs/troubleshooting.md) *(added in Phase 4)*