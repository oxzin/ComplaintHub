# ComplaintHub — Architecture & Design

## 1. Project Pitch & Topic Validation
**Pitch:** ComplaintHub is a desktop client–server complaint management application evolved from `ComplaintCLI`. Residents/users submit and search complaints from desktop GUI clients, while officers/operators monitor the shared queue, mark items as resolved (`Selesai`), and remove obsolete entries in real time against a centralized SQLite-backed TCP server.

Three project-brief checks:
- **Network:** Multiple users/officers view and mutate the same complaint board concurrently across separate client windows or machines; a local JSON file would cause lost updates and stale views.
- **Size:** Core workflow fits cleanly within six requirements (R1–R6) plus network resilience (R7), with no external libraries required.
- **Failure:** Stopping the server mid-submission and killing a client mid-session are concrete, demonstrable network failures handled explicitly.

**Privacy Note (Data Minimization):** In line with UU PDP No. 27/2022 principles, R1–R6 collect only complaint title, description, status, and timestamp—no phone numbers, IDs, or personal names are required or logged.

## 2. Requirements Traceability

| ID | Requirement | Primary Component(s) |
| :--- | :--- | :--- |
| R1 | Add complaint (`title`, `description`), default status `Belum Selesai` | `gui/app.py`, `client/proxy.py`, `server/protocol.py`, `server/repository.py` |
| R2 | List all complaints (`id`, `title`, `status`) | Same as above |
| R3 | Mark complaint as `Selesai` by ID | Same as above |
| R4 | Persist data permanently across restarts | `SqliteComplaintRepository` (`server/repository.py`) |
| R5 | Delete complaint by ID | `gui/app.py`, `client/proxy.py`, `server/protocol.py`, `server/repository.py` |
| R6 | Case-insensitive search in `title` or `description` | `server/protocol.py`, `server/repository.py`, `gui/viewmodel.py` |
| R7 | Concurrent TCP clients, server-down & client-down resilience | `server/server.py`, `client/proxy.py`, `gui/app.py` |

## 3. Five Components & Ownership

| Component | Module Path | Responsibility & Deliverable | Owner |
| :--- | :--- | :--- | :--- |
| **Server** | `server/server.py`, `server/protocol.py` | Accept TCP connections (`ThreadPoolExecutor`), enforce framing/limits, run stateless `ComplaintProtocol`, handle client disconnects cleanly | Muhammad Kholid Zulfikar (100%) |
| **DB & Connectivity** | `server/repository.py` | `ComplaintRepository` ABC + thread-safe `SqliteComplaintRepository` (R4) + `InMemoryComplaintRepository` (tests) | Muhammad Kholid Zulfikar (100%) |
| **Client (Proxy)** | `client/proxy.py`, `client/errors.py`, `client/stub.py` | Hide TCP socket details, enforce connect/read timeouts, retry with backoff, expose `ClientBackend` ABC + `StubComplaintClient` | Muhammad Kholid Zulfikar (100%) |
| **GUI & ViewModel** | `gui/viewmodel.py`, `gui/app.py` | Headless MVVM `ComplaintViewModel` (state, filter, observer, draft preservation) + non-freezing Tkinter UI using worker threads & `root.after` | Muhammad Kholid Zulfikar (100%) |
| **Testing & Docs** | `tests/`, `docs/`, `README.md` | Contract, unit, stub, 20-client concurrency, failure, and ViewModel tests + user/install/performance/troubleshooting docs | Muhammad Kholid Zulfikar (100%) |

## 4. Component Architecture & Three Interface Boundaries

```mermaid
flowchart LR
    GUI["Tkinter GUI\n(gui/app.py)"] <-->|"Interface 3:\nViewModel & Observer"| VM["ComplaintViewModel\n(gui/viewmodel.py)"]
    VM <-->|"ClientBackend ABC\n(real or stub)"| CL["Client Proxy\n(client/proxy.py)"]
    CL <-->|"Interface 1:\nJSON Lines over TCP\n(docs/protocol.md)"| SV["TCP Server\n(server/server.py +\nserver/protocol.py)"]
    SV <-->|"Interface 2:\nComplaintRepository ABC"| DB["SQLite Repository\n(server/repository.py)"]
    TD["Testing & Documentation\n(tests/ + docs/)"] -.-> GUI
    TD -.-> CL
    TD -.-> SV
    TD -.-> DB
```

### Interface 1: Protocol Document (`docs/protocol.md`)
Defines JSON Lines framing, commands (`ping`, `add`, `list`, `done`, `delete`, `search`, `bye`), error codes, state transitions, and failure contracts.

### Interface 2: `ComplaintRepository` (Abstract Base Class)
```python
class ComplaintRepository(ABC):
    def add(self, title: str, description: str) -> Complaint: ...
    def get_all(self) -> list[Complaint]: ...
    def get_by_id(self, complaint_id: int) -> Complaint | None: ...
    def mark_done(self, complaint_id: int) -> Complaint | None: ...
    def delete(self, complaint_id: int) -> bool: ...
    def search(self, keyword: str) -> list[Complaint]: ...
```
- **Contract Guarantee:** `add()` initializes status to `"Belum Selesai"` and assigns a unique increasing integer `id`. `mark_done()` and `delete()` return `None`/`False` if the ID does not exist. `search()` is case-insensitive on `title` and `description`. Both `InMemoryComplaintRepository` and `SqliteComplaintRepository` must pass the exact same contract test suite.

### Interface 3: `ComplaintViewModel` (MVVM Boundary)
- **Observable State:** `complaints`, `search_query`, `status_filter` (`"Semua"`, `"Belum Selesai"`, `"Selesai"`), `connected`, `status_message`, `error_message`, `draft_title`, `draft_description`.
- **Actions called by GUI:** `refresh()`, `submit(title, description)`, `mark_done(complaint_id)`, `delete(complaint_id)`, `search(keyword)`, `set_status_filter(status_filter)`, `visible_complaints()`, `ping()`.
- **Notification:** `add_listener(callback)` invoked whenever state changes. Because the ViewModel depends only on `ClientBackend` (no `tkinter` imports), it is fully unit-testable headlessly.

## 5. UML Class Diagram

```mermaid
classDiagram
    class Complaint {
        +int id
        +str title
        +str description
        +str status
        +str created_at
        +to_dict() dict
        +from_dict(data) Complaint
    }

    class ComplaintRepository {
        <<abstract>>
        +add(title, description) Complaint
        +get_all() list~Complaint~
        +get_by_id(id) Complaint
        +mark_done(id) Complaint
        +delete(id) bool
        +search(keyword) list~Complaint~
    }

    class SqliteComplaintRepository {
        -str _db_path
        -Connection _conn
        -Lock _lock
        +close() void
    }

    class InMemoryComplaintRepository {
        -dict _items
        -int _next_id
        -Lock _lock
    }

    class ComplaintProtocol {
        -ComplaintRepository _repo
        +handle(request) tuple~dict, bool~
    }

    class ComplaintServer {
        -str host
        -int port
        -ComplaintProtocol _protocol
        -ThreadPoolExecutor _pool
        +start() void
        +stop() void
    }

    class ClientBackend {
        <<abstract>>
        +connect() void
        +close() void
        +ping() dict
        +list_complaints() list~Complaint~
        +add_complaint(title, description) Complaint
        +mark_done(id) Complaint
        +delete_complaint(id) int
        +search_complaints(keyword) list~Complaint~
    }

    class ComplaintClient {
        -str host
        -int port
        -float connect_timeout
        -float read_timeout
        -int max_retries
        -Lock _io_lock
    }

    class StubComplaintClient {
        -list _items
        +bool fail_next
    }

    class ComplaintViewModel {
        -ClientBackend _backend
        -list _listeners
        +visible_complaints() list~Complaint~
        +submit(title, description) bool
        +mark_done(id) bool
        +delete(id) bool
        +search(keyword) bool
        +refresh() bool
    }

    class ComplaintApp {
        -Tk _root
        -ComplaintViewModel _vm
        +run() void
    }

    ComplaintRepository <|-- SqliteComplaintRepository
    ComplaintRepository <|-- InMemoryComplaintRepository
    ComplaintProtocol --> ComplaintRepository : uses
    ComplaintServer *-- ComplaintProtocol : owns
    ComplaintRepository ..> Complaint : manages
    ClientBackend <|-- ComplaintClient
    ClientBackend <|-- StubComplaintClient
    ComplaintViewModel --> ClientBackend : uses
    ComplaintApp --> ComplaintViewModel : observes
```

## 6. Cross-Testing & Test Plan Across Boundaries

Even as a solo submission, test cases are written from the **consumer's perspective** across each boundary (Component A tests Component B's contract):

| Test File | Boundary Tested | Test Type |
| :--- | :--- | :--- |
| `tests/test_repository_contract.py` | Server → Repository | Contract test run identically against `InMemoryComplaintRepository` and `SqliteComplaintRepository` (including persistence after reopen) |
| `tests/test_protocol.py` | Client → Protocol | Unit test of `ComplaintProtocol` without network I/O (validation, malformed JSON, bool ID trap, case-insensitive search, unknown cmd) |
| `tests/test_client_stub.py` | Server ↔ Client | Stub-based test: `ComplaintClient` tested against a tiny fake TCP server for valid responses, errors, timeouts, and retries |
| `tests/test_viewmodel.py` | GUI → ViewModel | Headless MVVM test using `StubComplaintClient` (filter, search, observer notifications, draft preservation when server fails) |
| `tests/test_server_concurrency.py` | Multi-client → Server | Multithreaded test: 20 simultaneous clients reading/adding/updating with zero lost updates + latency measurement |
| `tests/test_failures.py` | Failure boundaries | Server stopped mid-session (client detects & keeps draft), client abruptly closed mid-request (server survives & cleans socket), oversized line rejected |

## 7. Directory Layout

```text
ComplaintHub/
├── common/      # models.py, json_lines.py
├── server/      # repository.py, protocol.py, server.py
├── client/      # errors.py, proxy.py, stub.py
├── gui/         # viewmodel.py, app.py
├── tests/       # unittest suites across every boundary
├── docs/        # protocol, design, user guide, install, performance, troubleshooting
├── .gitignore
└── README.md
```