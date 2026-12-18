# ComplaintHub Wire Protocol (v1.0)

## 1. Transport & Framing
- **Transport:** TCP socket (`AF_INET`, `SOCK_STREAM`).
- **Default Endpoint:** `127.0.0.1:5060` (host and port configurable via CLI flags for LAN/distributed testing).
- **Encoding & Framing:** **JSON Lines** — one UTF-8 JSON object per line, terminated by `\n`, flushed immediately after each write.
- **Line Limit:** Maximum `4096` bytes (UTF-8) per request line. Oversized lines are rejected with `LINE_TOO_LONG` without allocating unbounded memory.
- **Session Model:** Persistent request–response session. One TCP connection remains open for multiple sequential commands until `bye`, EOF, or timeout.
- **Timeouts:**
  - Client connect timeout: `3.0 s`
  - Client read timeout: `5.0 s`
  - Server idle client timeout: `120.0 s`
  - Server `accept()` loop timeout: `0.2 s` (enables clean shutdown)

> **Design Decision (Request–Response vs Push Subscribe):**  
> Unlike a multiplexed push channel on a single socket, ComplaintHub keeps one clean request–response cycle per command and uses a serialized client lock plus optional GUI background polling every `3 s` for live multi-client updates. This eliminates frame interleaving and deadlock risks while keeping every screen up to date within a few seconds.

## 2. Commands & Responses

Every request is a JSON object containing `"cmd"`. Every response is a JSON object containing boolean `"ok"`.

| Command | Requirement | Request JSON | Success Response JSON | Possible Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `ping` | Health check (R7) | `{"cmd":"ping"}` | `{"ok":true,"reply":"pong","server":"ComplaintHub/1.0"}` | `MALFORMED_JSON`, `LINE_TOO_LONG` |
| `add` | R1 | `{"cmd":"add","title":"...","description":"..."}` | `{"ok":true,"complaint":{...}}` | `INVALID_INPUT` |
| `list` | R2 | `{"cmd":"list"}` | `{"ok":true,"complaints":[...]}` | `SERVER_ERROR` |
| `done` | R3 | `{"cmd":"done","id":1}` | `{"ok":true,"complaint":{...}}` | `INVALID_INPUT`, `NOT_FOUND` |
| `delete` | R5 | `{"cmd":"delete","id":1}` | `{"ok":true,"deleted_id":1}` | `INVALID_INPUT`, `NOT_FOUND` |
| `search` | R6 | `{"cmd":"search","keyword":"..."}` | `{"ok":true,"complaints":[...]}` | `INVALID_INPUT` |
| `bye` | Clean close | `{"cmd":"bye"}` | `{"ok":true,"reply":"goodbye"}` | — |

### Complaint Object Schema
```json
{
  "id": 1,
  "title": "Lampu koridor lantai 2 mati",
  "description": "Sudah mati sejak kemarin sore dekat tangga barat.",
  "status": "Belum Selesai",
  "created_at": "2026-12-18 19:45:00"
}
```

### Validation Rules
- `title`: required string, trimmed non-empty, max `120` characters.
- `description`: required string, trimmed non-empty, max `1000` characters.
- `id`: required positive integer (`>= 1`). Booleans (`true`/`false`) are explicitly rejected.
- `status`: always initialized by server to `"Belum Selesai"`. Transition via `done` sets status to `"Selesai"` (idempotent if already `"Selesai"`).
- `keyword`: required string. Trimmed empty string returns all complaints; non-empty performs case-insensitive substring match against `title` or `description` using parameterized SQL (`LOWER(...) LIKE ?`).

## 3. Error Responses

Format:
```json
{"ok": false, "code": "ERROR_CODE", "error": "Human-readable message"}
```

| Error Code | Meaning | Connection After Error |
| :--- | :--- | :--- |
| `MALFORMED_JSON` | Invalid UTF-8/JSON syntax or non-object payload | Kept open |
| `LINE_TOO_LONG` | Request line exceeds `4096` bytes | Kept open after draining line (or closed if truncated without newline) |
| `UNKNOWN_CMD` | Missing or unrecognized `"cmd"` value | Kept open |
| `INVALID_INPUT` | Missing, empty, wrong-type, or over-limit field | Kept open |
| `NOT_FOUND` | No complaint exists with the requested `id` | Kept open |
| `SERVER_ERROR` | Internal server/database error (no stack trace leaked) | Kept open |
| `SERVER_BUSY` | Server reached maximum concurrent client limit | Closed immediately |

## 4. Session State Machine

```mermaid
stateDiagram-v2
    [*] --> Disconnected
    Disconnected --> Connected : TCP connect succeeds
    Disconnected --> Disconnected : Timeout / Refused (retry with backoff)
    Connected --> Processing : Client sends JSON line
    Processing --> Connected : Server returns ok=true or ok=false
    Connected --> Closing : Client sends cmd="bye"
    Closing --> Closed : Server sends "goodbye"
    Connected --> Closed : EOF / Reset / Idle timeout (120s)
    Closed --> [*]
```

## 5. Message Flowchart (Typical Lifecycle)

```mermaid
flowchart TD
    A["Client connects to Server (TCP :5060)"] --> B{"Connection OK?"}
    B -- "No (Server Down)" --> C["Show friendly error & keep user draft"]
    C --> D["Retry with backoff (0.5s, 1.0s, 2.0s)"]
    D --> B
    B -- "Yes" --> E["Server assigns worker thread"]
    E --> F["Read 1 line (max 4096 B, timeout 120s)"]
    F --> G{"EOF / Timeout / Socket Error?"}
    G -- "Yes (Client Down)" --> H["finally: close socket & release thread"]
    G -- "No" --> I["Parse JSON & validate command"]
    I --> J{"cmd == 'bye'?"}
    J -- "Yes" --> K["Send goodbye JSON line"]
    K --> H
    J -- "No" --> L["Execute via ComplaintProtocol & Repository"]
    L --> M["Send JSON line response + flush()"]
    M --> F
```

## 6. Failure Handling Contract
- **Server down / restarted:** Client catches `ConnectionRefusedError`, `TimeoutError`, `BrokenPipeError`, and unexpected EOF; retries with growing wait (`0.5s → 1.0s → 2.0s`); preserves unsent form text; reports clear status message without freezing the GUI or printing a stack trace.
- **Client killed mid-session:** Server catches EOF (`""`), `ConnectionResetError`, `BrokenPipeError`, `TimeoutError`, and `OSError`; closes only that client's socket in `finally`; other connected clients continue unaffected.