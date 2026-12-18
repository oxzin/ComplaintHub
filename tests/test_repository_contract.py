"""Contract tests run identically against InMemory and SQLite repositories."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from common.models import STATUS_DONE, STATUS_PENDING
from server.repository import (
    ComplaintRepository,
    InMemoryComplaintRepository,
    SqliteComplaintRepository,
)


class RepositoryContractMixin:
    """Shared contract assertions for any ComplaintRepository implementation."""

    repo: ComplaintRepository

    def test_add_sets_default_status_and_increasing_ids(self) -> None:
        first = self.repo.add("Lampu koridor mati", "Dekat tangga barat lantai 2.")
        second = self.repo.add("Keran bocor", "Toilet timur menetes terus.")

        self.assertEqual(first.id, 1)
        self.assertEqual(second.id, 2)
        self.assertEqual(first.status, STATUS_PENDING)
        self.assertEqual(second.status, STATUS_PENDING)
        self.assertTrue(first.created_at)

    def test_get_all_returns_ordered_by_id(self) -> None:
        self.repo.add("Pertama", "Deskripsi satu")
        self.repo.add("Kedua", "Deskripsi dua")
        self.repo.add("Ketiga", "Deskripsi tiga")

        items = self.repo.get_all()
        self.assertEqual([item.id for item in items], [1, 2, 3])

    def test_get_by_id_existing_and_missing(self) -> None:
        created = self.repo.add("AC panas", "Ruang 301 tidak dingin.")
        found = self.repo.get_by_id(created.id)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.title, "AC panas")
        self.assertIsNone(self.repo.get_by_id(999))

    def test_mark_done_is_idempotent_and_missing_returns_none(self) -> None:
        created = self.repo.add("Proyektor buram", "Kelas IF-104")

        updated = self.repo.mark_done(created.id)
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(updated.status, STATUS_DONE)

        updated_again = self.repo.mark_done(created.id)
        self.assertIsNotNone(updated_again)
        assert updated_again is not None
        self.assertEqual(updated_again.status, STATUS_DONE)

        self.assertIsNone(self.repo.mark_done(999))

    def test_delete_existing_and_missing(self) -> None:
        first = self.repo.add("Kursi patah", "Baris depan")
        second = self.repo.add("Papan kotor", "Tidak ada penghapus")

        self.assertTrue(self.repo.delete(first.id))
        self.assertFalse(self.repo.delete(first.id))
        self.assertFalse(self.repo.delete(999))
        self.assertIsNone(self.repo.get_by_id(first.id))
        self.assertEqual([item.id for item in self.repo.get_all()], [second.id])

    def test_search_case_insensitive_title_and_description(self) -> None:
        self.repo.add("Lampu koridor mati", "Lantai 2 dekat tangga.")
        self.repo.add("Pintu macet", "Ruang seminar utama berbunyi.")
        self.repo.add("AC bocor", "Air menetes dekat lampu meja.")

        by_title_or_desc = self.repo.search("LAMPU")
        self.assertEqual([item.id for item in by_title_or_desc], [1, 3])

        by_desc_only = self.repo.search("seminar")
        self.assertEqual([item.id for item in by_desc_only], [2])

        all_items = self.repo.search("   ")
        self.assertEqual(len(all_items), 3)

        self.assertEqual(self.repo.search("' OR '1'='1"), [])

    def test_validation_rejects_empty_overlong_and_wrong_types(self) -> None:
        with self.assertRaises(ValueError):
            self.repo.add("   ", "Deskripsi valid")
        with self.assertRaises(ValueError):
            self.repo.add("Judul valid", "   ")
        with self.assertRaises(ValueError):
            self.repo.add("A" * 121, "Deskripsi valid")
        with self.assertRaises(ValueError):
            self.repo.add("Judul valid", "B" * 1001)
        with self.assertRaises(ValueError):
            self.repo.search(123)  # type: ignore[arg-type]


class TestInMemoryRepositoryContract(RepositoryContractMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryComplaintRepository()


class TestSqliteRepositoryContract(RepositoryContractMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "complaints_test.db"
        self.repo = SqliteComplaintRepository(str(self._db_path))

    def tearDown(self) -> None:
        self.repo.close()
        self._tmpdir.cleanup()

    def test_persistence_across_reopen(self) -> None:
        first = self.repo.add("Kabel terkelupas", "Stop kontak ruang baca")
        second = self.repo.add("Atap bocor", "Lantai 3 sisi barat")
        self.repo.mark_done(first.id)
        self.repo.close()

        reopened = SqliteComplaintRepository(str(self._db_path))
        try:
            items = reopened.get_all()
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0].id, first.id)
            self.assertEqual(items[0].status, STATUS_DONE)
            self.assertEqual(items[1].id, second.id)
            self.assertEqual(items[1].status, STATUS_PENDING)

            third = reopened.add("WiFi lambat", "Area lobi")
            self.assertGreater(third.id, second.id)
        finally:
            reopened.close()


if __name__ == "__main__":
    unittest.main()