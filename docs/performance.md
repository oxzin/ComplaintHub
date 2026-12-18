# ComplaintHub — Performance Criteria & Benchmark Results

This document defines measurable performance targets for ComplaintHub and records the actual benchmark results obtained from the automated test suite.

## 1. Performance Criteria (Targets)
| Metric | Target | Enforcement / Mechanism |
| :--- | :--- | :--- |
| Concurrency | >= 20 simultaneous TCP clients, 0 lost updates / duplicate IDs | `ThreadPoolExecutor(max_workers=32)` + `threading.Lock` in SQLite repository |
| Request latency | p95 and max < `200 ms` on local loopback / fast LAN | Lightweight JSON Lines framing over persistent TCP connections |
| Write integrity | `0` errors, `0` lost updates | Serialized SQLite writes + no auto-retry on `add` after send |
| Resource limits | Reject client `max_clients + 1` with `SERVER_BUSY`; reject lines > `4096 B` with `LINE_TOO_LONG` | Active-socket cap & bounded `_SocketLineReader` |
| Clean shutdown | Idle worker threads exit on `_stop_event` poll cycle | `ACCEPT_TIMEOUT = 0.2 s`, `STOP_POLL_TIMEOUT = 0.2 s` (`WRITE_TIMEOUT = 5.0 s` if mid-write) |
| Server memory | < `256 MB` | *Not directly profiled yet* |

## 2. Measurement Method
- **Tested commit:** `f3bce77` (18 December 2026)
- **Environment:** Windows, Python 3.11, loopback `127.0.0.1`
- **Command:** `python -m unittest discover -s tests -v`
- **Concurrency scenarios (`tests/test_server_concurrency.py`):**
  1. `test_twenty_concurrent_clients_zero_lost_updates`: 20 `ComplaintClient` threads wait on `threading.Barrier(20)` so all 20 connections are accepted simultaneously before proceeding. Each client sends **7 requests** (`1 ping`, `3 add`, `1 done`, `1 search`, `1 list`) = **140 total requests** against `ComplaintServer` with a temporary `SqliteComplaintRepository`.
  2. `test_twenty_clients_mark_done_same_complaint`: 20 concurrent clients invoke `done` on the same complaint ID to verify idempotency and race-free locking.

## 3. Measured Results

### Full Automated Test Suite
- **Total tests:** **48 tests** (`test_client_stub`: 7, `test_failures`: 8, `test_protocol`: 9, `test_repository_contract`: 15, `test_server_concurrency`: 2, `test_viewmodel`: 7)
- **Total runtime:** **`2.743 s`**
- **Result:** **`OK`** (0 failures, 0 errors)

### 20-Client Concurrency Benchmark (`140` Requests)
| Metric | Measured Value | Target | Status |
| :--- | :--- | :--- | :--- |
| Concurrent clients | `20` | >= `20` | Pass |
| Total requests | `140` | — | Complete |
| Total elapsed time | `0.252 s` | — | — |
| Throughput | **`555.1 req/s`** | — | — |
| Min latency | `4.60 ms` | — | Pass |
| Avg latency | `33.80 ms` | < `200 ms` | Pass |
| p95 latency | **`55.35 ms`** | < `200 ms` | Pass |
| Max latency | **`55.75 ms`** | < `200 ms` | Pass |
| Final stored rows | `60` (`20` `Selesai`, `40` `Belum Selesai`) | `60` unique | Pass |
| Lost updates / duplicate IDs | **`0`** | `0` | Pass |

Raw benchmark output:
```text
[CONCURRENCY BENCHMARK] clients=20 requests=140 elapsed=0.252s throughput=555.1 req/s min=4.60ms avg=33.80ms p95=55.35ms max=55.75ms
```

The observed maximum latency (**`55.75 ms`**) is roughly **3.6x below** the `200 ms` budget on local loopback.

## 4. Limitations & Engineering Notes
1. **Loopback vs real network:** Measurements ran on `127.0.0.1` and do not include Wi-Fi/LAN round-trip time, interference, or packet loss.
2. **Polling vs push (GUI loop):** The GUI polls every `3000 ms` by default (`--poll-interval`, `0` disables) to eliminate frame interleaving and deadlock risks on a single TCP socket. When disconnected, `OFFLINE_POLL_COOLDOWN_S = 5.0 s` prevents repeated reconnect bursts. Updates from worker threads are enqueued on a `queue.SimpleQueue` and drained on the Tkinter main thread every `50 ms` (`UI_DRAIN_INTERVAL_MS`).
3. **SQLite lock serialization:** A single `threading.Lock` serializes database operations. This guarantees consistency for dozens of clients, though high-volume concurrent writes at larger scale would become a bottleneck.
4. **Memory profiling:** Server RAM usage has not yet been measured with a memory profiler.
5. **Windows interruptible shutdown:** `server/server.py` reads directly through `conn.recv(4096)` via `_SocketLineReader` with a `0.2 s` poll timeout instead of `makefile('rb')` + `shutdown(SHUT_RDWR)`, because on Windows `shutdown(SHUT_RDWR)` does not reliably wake threads blocked in `readline()`. `SO_REUSEADDR` is enabled on POSIX only to avoid port-hijacking semantics on Windows.