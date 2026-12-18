# ComplaintHub — Troubleshooting Guide

Symptoms, error codes, likely causes, and remedies when running the server, GUI client, or automated test suite.

| Symptom / Error Message | Likely Cause | What to Do |
| :--- | :--- | :--- |
| Server fails on start: `Address already in use` (`EADDRINUSE` / WinError `10048`) | Another process or an older server instance holds port `5060` | Stop the old process, or start on another port: `python -m server.server --port 5061` |
| Client shows `Terputus` / cannot reach server | Server is not running, host/port mismatch, or firewall blocks the port | Start the server in another terminal, check `--host` and `--port` (default `127.0.0.1:5060`), and verify firewall rules |
| `Terputus` badge appears a few seconds after `Ctrl + C` on the server | Auto-poll runs every `3 s` and `list` retries with backoff (`0.5s -> 1.0s -> 2.0s`); once offline, auto-poll cools down for `5.0 s` | Expected behavior; click **`Refresh`** or **`Ping`** to check connectivity immediately without waiting for the cooldown |
| Remote LAN client cannot connect | Server is bound to `127.0.0.1` (localhost only) or TCP `5060` is blocked | Run server with `--host 0.0.0.0 --port 5060`, allow inbound TCP `5060` in the firewall, and launch client with `python -m gui.app --host <SERVER_IP> --port 5060` |
| GUI CLI error: `--port must be between 1 and 65535` (or `--poll-interval must be >= 0`) | Passed `--port 0` (only allowed on server) or a negative `--poll-interval` | Pass a real target port `1`-`65535` and a non-negative millisecond interval (`0` disables auto-refresh) |
| `SERVER_BUSY`: *"Server is at maximum capacity"* | Active connections reached `--max-clients` (default `32`) | Close unused clients or restart the server with a higher `--max-clients` value |
| `LINE_TOO_LONG`: *"Message exceeds 4096 bytes limit"* | One JSON request line exceeds `4096` UTF-8 bytes | Shorten the title or description so the JSON line fits within 4096 bytes |
| `MALFORMED_JSON` | Invalid JSON syntax, invalid UTF-8 bytes, blank line, or non-object payload | Ensure the client sends one valid UTF-8 JSON object (`{...}`) terminated by `\n` |
| `UNKNOWN_CMD` | Missing, non-string, or unrecognized `cmd` field | Use a supported command: `ping`, `add`, `list`, `done`, `delete`, `search`, or `bye` |
| `INVALID_INPUT` | Blank/overlong `title` (`>120`) or `description` (`>1000`), or invalid `id` (non-int, `<=0`, or boolean) | Provide non-empty fields within length limits and integer IDs `>= 1` |
| `NOT_FOUND` | Complaint ID does not exist or was deleted by another client | Click **`Refresh`** to sync the latest list and IDs |
| `SERVER_ERROR`: *"Internal server error"* | Unexpected server/database exception (internal details are hidden from clients) | Check the full traceback in the server console and verify the `.db` file is writable and not corrupted |
| Server logs `Client idle timeout (120.0s)` | A passive TCP client stayed silent longer than `--idle-timeout` | Normal for inactive raw clients (or GUI launched with `--poll-interval 0`); raise `--idle-timeout` if needed |
| `ModuleNotFoundError: No module named 'tkinter'` | Tk bindings are missing in Linux or Homebrew macOS Python | Ubuntu/Debian: `sudo apt install python3-tk`. macOS: install `python-tk` or use the python.org installer |
| `PermissionError: [WinError 32]` deleting/moving a `.db` file on Windows | An open SQLite connection still holds the file | Stop the server first, or call `repo.close()` before cleaning up temporary directories in tests |
| GUI window freezes or turns unresponsive | Blocking socket I/O ran on the main UI thread | Keep network calls on worker threads (`_run_background`) and pass UI updates through `queue.SimpleQueue` drained every `50 ms` by `root.after(...)` on the main thread |