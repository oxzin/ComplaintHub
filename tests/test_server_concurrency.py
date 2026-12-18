"""Multithreaded concurrency test: 20 simultaneous clients with latency stats."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import statistics
import tempfile
import threading
import time
import unittest

from client.proxy import ComplaintClient
from common.models import STATUS_DONE, STATUS_PENDING
from server.repository import SqliteComplaintRepository
from server.server import ComplaintServer


class TestServerConcurrency(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "concurrency.db"
        self.repo = SqliteComplaintRepository(str(self._db_path))
        self.server = ComplaintServer(
            repository=self.repo,
            host="127.0.0.1",
            port=0,
            max_clients=32,
            idle_timeout=30.0,
        )
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self.repo.close()
        self._tmpdir.cleanup()

    def test_twenty_concurrent_clients_zero_lost_updates(self) -> None:
        num_clients = 20
        adds_per_client = 3
        barrier = threading.Barrier(num_clients, timeout=10.0)
        latencies_ms: list[float] = []
        lat_lock = threading.Lock()
        errors: list[Exception] = []
        err_lock = threading.Lock()

        def timed(fn, *args):
            start = time.perf_counter()
            result = fn(*args)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            with lat_lock:
                latencies_ms.append(elapsed_ms)
            return result

        def worker(worker_id: int) -> None:
            tag = f"CLIENT-{worker_id:02d}"
            client = ComplaintClient(
                "127.0.0.1",
                self.server.port,
                connect_timeout=5.0,
                read_timeout=5.0,
                max_retries=0,
                backoff_delays=(0.05,),
            )
            try:
                timed(client.ping)
                # All 20 clients must be accepted simultaneously before proceeding
                barrier.wait()

                created_ids: list[int] = []
                for idx in range(adds_per_client):
                    item = timed(
                        client.add_complaint,
                        f"[{tag}] Aduan {idx}",
                        f"Deskripsi pengujian serentak oleh {tag}.",
                    )
                    created_ids.append(item.id)

                updated = timed(client.mark_done, created_ids[0])
                self.assertEqual(updated.status, STATUS_DONE)

                matches = timed(client.search_complaints, tag)
                self.assertEqual(len(matches), adds_per_client)

                all_items = timed(client.list_complaints)
                self.assertGreaterEqual(len(all_items), adds_per_client)
            except Exception as exc:
                with err_lock:
                    errors.append(exc)
            finally:
                client.close()

        suite_start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=num_clients) as pool:
            futures = [pool.submit(worker, idx) for idx in range(num_clients)]
            for future in futures:
                future.result()
        total_elapsed_s = time.perf_counter() - suite_start

        self.assertEqual(errors, [], f"Concurrent client errors: {errors}")

        final_items = self.repo.get_all()
        expected_total = num_clients * adds_per_client
        self.assertEqual(len(final_items), expected_total)
        self.assertEqual(len({item.id for item in final_items}), expected_total)
        self.assertEqual(
            sum(1 for item in final_items if item.status == STATUS_DONE), num_clients
        )
        self.assertEqual(
            sum(1 for item in final_items if item.status == STATUS_PENDING),
            expected_total - num_clients,
        )

        ordered = sorted(latencies_ms)
        p95_idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
        throughput = len(ordered) / total_elapsed_s
        print(
            f"\n[CONCURRENCY BENCHMARK] clients={num_clients} "
            f"requests={len(ordered)} elapsed={total_elapsed_s:.3f}s "
            f"throughput={throughput:.1f} req/s "
            f"min={ordered[0]:.2f}ms avg={statistics.mean(ordered):.2f}ms "
            f"p95={ordered[p95_idx]:.2f}ms max={ordered[-1]:.2f}ms"
        )

    def test_twenty_clients_mark_done_same_complaint(self) -> None:
        seed = self.repo.add("Aduan bersama", "Diselesaikan serentak")
        num_clients = 20
        barrier = threading.Barrier(num_clients, timeout=10.0)
        errors: list[Exception] = []
        err_lock = threading.Lock()

        def worker() -> None:
            client = ComplaintClient(
                "127.0.0.1",
                self.server.port,
                connect_timeout=5.0,
                read_timeout=5.0,
                max_retries=0,
                backoff_delays=(0.05,),
            )
            try:
                client.ping()
                barrier.wait()
                updated = client.mark_done(seed.id)
                self.assertEqual(updated.status, STATUS_DONE)
                items = client.list_complaints()
                self.assertEqual(len(items), 1)
            except Exception as exc:
                with err_lock:
                    errors.append(exc)
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=num_clients) as pool:
            futures = [pool.submit(worker) for _ in range(num_clients)]
            for future in futures:
                future.result()

        self.assertEqual(errors, [])
        stored = self.repo.get_by_id(seed.id)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.status, STATUS_DONE)


if __name__ == "__main__":
    unittest.main()