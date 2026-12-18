# ComplaintHub — User Guide

ComplaintHub is a desktop client-server complaint management application evolved from ComplaintCLI. Multiple users and operators can submit, monitor, search, resolve, and delete complaints concurrently against a centralized TCP server backed by SQLite.

## Privacy Note
Following data minimization principles (UU PDP No. 27/2022), ComplaintHub only stores:
- Complaint title
- Complaint description
- Status (`Belum Selesai` or `Selesai`)
- Creation timestamp (`created_at`)

No names, phone numbers, national IDs, or other sensitive personal identifiers are requested or logged.

## Prerequisites
Start the server before opening the GUI client. See `docs/installation.md` for full setup instructions across operating systems.

## Common Workflows

### 1. Start the Server and GUI Client
1. Open a first terminal and start the server:
   ```bash
   python -m server.server --host 127.0.0.1 --port 5060 --db complaints.db
   ```
2. Open a second terminal and launch the desktop client:
   ```bash
   python -m gui.app --host 127.0.0.1 --port 5060
   ```
   The window title displays `ComplaintHub — <host>:<port>`, and the connection badge in the top-right corner moves from **`Menghubungkan...`** to **`Terhubung`** once connected (or **`Terputus`** if the server is unreachable).
   > *(Screenshot placeholder: `docs/screenshots/01-main-window.png` — initial GUI window connected to the server)*

### 2. Submit a New Complaint (R1)
1. In the **`Tambah Aduan Baru`** section, fill in **`Judul (maks. 120):`** (required, non-empty after trimming, max 120 characters).
2. Fill in **`Deskripsi (maks. 1000):`** (required, non-empty after trimming, max 1000 characters).
3. Click **`Kirim Aduan`** (or click **`Bersihkan Form`** to clear the inputs manually). The button temporarily disables while the request is in flight to prevent accidental double submission.
4. The server assigns a unique increasing integer ID and sets the initial status to **`Belum Selesai`**.
5. On success, the form clears automatically (unless you already started typing a new draft while waiting). If submission fails because the server is unreachable, **your unsent title and description remain in the form**.

### 3. View, Inspect, and Refresh Complaints (R2)
- The table displays four columns: **`ID`**, **`Judul Aduan`**, **`Status`**, and **`Waktu Dibuat`**. Completed (`Selesai`) rows are highlighted in green.
- Click any row to display its full description in the **`Detail Aduan Terpilih`** panel below the table.
- By default, the GUI refreshes in the background every **3 seconds** (`--poll-interval 3000`; pass `0` to disable auto-refresh) while idle.
- Click **`Refresh`** at any time to sync immediately, or click **`Ping`** to verify server connectivity.

### 4. Search and Filter (R6)
- **Keyword search:** type into the **`Cari:`** field and press **Enter** or click **`Cari`**. Search is case-insensitive across both title and description. Click **`Reset`** to clear the search query and reload all complaints.
- **Status filter:** pick **`Semua`**, **`Belum Selesai`**, or **`Selesai`** from the **`Status:`** dropdown. Keyword search and status filter combine cleanly.
- If a newly added complaint does not match the active search or filter, it is still saved on the server and the status bar notifies you that it is hidden by the active filter.

### 5. Mark a Complaint as Done (R3)
- Select one row in the table and click **`Tandai Selesai`**. (If no row is selected, a **`Pilih Aduan`** dialog prompts you to pick one.)
- Status changes from `Belum Selesai` to **`Selesai`**.
- This operation is **idempotent**: marking an already `Selesai` complaint succeeds without error.
  > *(Screenshot placeholder: `docs/screenshots/02-add-and-done.png` — list showing both `Belum Selesai` and `Selesai` items)*

### 6. Delete a Complaint (R5)
- Select one row in the table and click **`Hapus Aduan`**.
- Confirm the **`Konfirmasi Hapus`** dialog to permanently delete the record from SQLite on the server. It disappears from other clients after their next refresh.

## Behavior When the Server Goes Down (R7)
- If the server stops or the network drops, the GUI **does not freeze** and **does not display raw stack traces**; the badge turns **`Terputus`** and errors appear in the footer prefixed with **`Error:`**.
- For safe read requests (`list`), the client retries with growing backoff delays (**0.5s -> 1.0s -> 2.0s**) before marking the connection disconnected. Once disconnected, automatic background polling waits **5.0 seconds** (`OFFLINE_POLL_COOLDOWN_S`) between reconnect attempts.
- For `add`, the client **does not automatically retry** after sending the request in order to prevent duplicate complaints; your draft stays intact in the form.
- Once the server restarts, click **`Refresh`** or **`Ping`** to reconnect immediately (or wait for the next background poll) and reload all persisted SQLite records.
  > *(Screenshot placeholder: `docs/screenshots/03-server-down.png` — disconnected badge with unsent draft preserved)*