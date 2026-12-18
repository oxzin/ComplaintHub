"""Headless MVVM unit tests for ComplaintViewModel using StubComplaintClient."""

from __future__ import annotations

import unittest

from client.stub import StubComplaintClient
from common.models import STATUS_DONE, STATUS_PENDING
from gui.viewmodel import ComplaintViewModel, STATUS_FILTER_ALL


class TestComplaintViewModel(unittest.TestCase):
    def setUp(self) -> None:
        self.stub = StubComplaintClient()
        self.vm = ComplaintViewModel(self.stub)
        self.notifications = 0

        def on_change() -> None:
            self.notifications += 1

        self._listener = on_change
        self.vm.add_listener(self._listener)

    def test_initial_state(self) -> None:
        self.assertFalse(self.vm.connected)
        self.assertEqual(self.vm.complaints, [])
        self.assertEqual(self.vm.status_filter, STATUS_FILTER_ALL)
        self.assertEqual(self.vm.search_query, "")

    def test_ping_updates_connection_and_notifies(self) -> None:
        self.assertTrue(self.vm.ping())
        self.assertTrue(self.vm.connected)
        self.assertEqual(self.vm.error_message, "")
        self.assertGreaterEqual(self.notifications, 1)

        self.stub.fail_next = True
        self.assertFalse(self.vm.ping())
        self.assertFalse(self.vm.connected)
        self.assertTrue(self.vm.error_message)

    def test_submit_clears_draft_on_success_and_preserves_on_failures(self) -> None:
        # Validation failure keeps draft without hitting backend
        self.assertFalse(self.vm.submit("   ", "Deskripsi valid"))
        self.assertEqual(self.vm.draft_title, "   ")
        self.assertEqual(self.vm.draft_description, "Deskripsi valid")
        self.assertTrue(self.vm.error_message)

        # Network failure keeps both draft fields intact
        self.stub.fail_next = True
        self.assertFalse(self.vm.submit("Draf penting", "Jangan sampai hilang"))
        self.assertFalse(self.vm.connected)
        self.assertEqual(self.vm.draft_title, "Draf penting")
        self.assertEqual(self.vm.draft_description, "Jangan sampai hilang")

        # Recovery + valid submit clears draft
        self.assertTrue(self.vm.submit("AC rusak", "Ruang 301 panas"))
        self.assertTrue(self.vm.connected)
        self.assertEqual(self.vm.draft_title, "")
        self.assertEqual(self.vm.draft_description, "")
        self.assertEqual(len(self.vm.complaints), 1)

    def test_search_and_status_filter_combine_cleanly(self) -> None:
        self.vm.submit("Lampu lorong mati", "Lantai 2")
        self.vm.submit("Lampu meja rusak", "Ruang baca")
        self.vm.submit("Keran bocor", "Toilet barat")

        first_id = self.vm.complaints[0].id
        self.assertTrue(self.vm.mark_done(first_id))

        self.assertTrue(self.vm.search("LAMPU"))
        self.assertEqual(len(self.vm.visible_complaints()), 2)

        self.vm.set_status_filter(STATUS_DONE)
        self.assertEqual([item.id for item in self.vm.visible_complaints()], [first_id])

        self.vm.set_status_filter(STATUS_PENDING)
        self.assertEqual(len(self.vm.visible_complaints()), 1)

        # Adding an item that doesn't match active search still succeeds
        self.assertTrue(self.vm.submit("Pintu berbunyi", "Aula"))
        self.assertIn("tersembunyi", self.vm.status_message.lower())

        # Refresh preserves active search query
        self.assertTrue(self.vm.refresh())
        self.assertEqual(len(self.vm.complaints), 2)

        # Clearing search shows all 4 items
        self.assertTrue(self.vm.search(""))
        self.vm.set_status_filter(STATUS_FILTER_ALL)
        self.assertEqual(len(self.vm.visible_complaints()), 4)

    def test_invalid_status_filter_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            self.vm.set_status_filter("Arsip")

    def test_mark_done_and_delete_errors_and_defensive_copies(self) -> None:
        self.assertFalse(self.vm.mark_done(True))
        self.assertFalse(self.vm.mark_done(999))
        self.assertIn("NOT_FOUND", self.vm.error_message)

        self.assertFalse(self.vm.delete(0))
        self.assertFalse(self.vm.delete(999))
        self.assertIn("NOT_FOUND", self.vm.error_message)

        self.vm.submit("Meja goyang", "Lab 2")
        copy_list = self.vm.complaints
        cid = copy_list[0].id
        copy_list.clear()
        self.assertEqual(len(self.vm.complaints), 1)

        self.assertTrue(self.vm.delete(cid))
        self.assertEqual(self.vm.complaints, [])

    def test_remove_listener_stops_notifications(self) -> None:
        self.vm.remove_listener(self._listener)
        before = self.notifications
        self.vm.ping()
        self.assertEqual(self.notifications, before)


if __name__ == "__main__":
    unittest.main()