# Hasil untuk 20 temuan review backend

Lanjutan dari [2026-12-24-backend-review-by-codex.md](2026-12-24-backend-review-by-codex.md). Ditulis 25 Des 2026, setelah
backend fase 1 selesai. "Tes" adalah nama fungsi di `backend/tests/`. Kode usulan (K1 sampai K10) dijelaskan di bawah tabel.

Nomor 1, 2, dan 13 sudah selesai sebelumnya di server simulasi. Service sungguhan menerapkan aturan yang sama, dengan tes
`test_1_*`, `test_2_*`, dan `test_server_refuses_to_listen_beyond_this_computer`.

| No | Temuan | Hasil | Yang dikerjakan, dan yang tersisa |
|---|---|---|---|
| 3 | Persetujuan sebelum data dikirim ke cloud | **Butuh perubahan kontrak (K1)** | Sekarang tidak ada kode yang mengirim data keluar. Engine saran dicatat saat user meminta, dan engine lain ditolak saat job berjalan. Tes: `test_3_another_advisor_than_the_user_saw_is_refused`. Persetujuan eksplisit butuh K1, sebelum advisor Claude dibuat. |
| 4 | Keputusan review pada revisi yang belum dilihat | **Butuh perubahan kontrak (K2)** | Sudah: `revision` naik di tiap keputusan termasuk bulk, dan hanya perpindahan status di diagram yang diterima. Tes: `test_4_*`. Tersisa: accept dari layar lama masih diterima, karena permintaannya tidak membawa `revision`. |
| 5 | Media masih bisa diambil setelah project dihapus | **Diperbaiki** | Job dihentikan dulu, semua baris hilang dalam satu transaksi, lalu file. File yang masih dibuka dicoba lagi. Tes: `test_5_*`, `test_crashed_job_process_is_reported_and_running_job_can_be_canceled`, dan untuk server simulasi `test_deleting_a_project_also_removes_its_predictions`. Cache browser 24 jam didokumentasikan; mengubahnya butuh K10. |
| 6 | Satu pemilik GPU dan job yang ditinggalkan | **Diperbaiki** | Index unik untuk job `running`, nomor percobaan, kunci file sebagai tanda hidup, dan pemulihan saat worker mulai. Kunci file dipakai sebagai ganti heartbeat. Tes: semua isi `test_worker.py`, dan `test_a_stale_attempt_cannot_write`. |
| 7 | Ekstraksi ganda dan penghapusan saat job berjalan | **Diperbaiki** | File dipesan per job, dan frame satu file terbit sekaligus. Tes: `test_7_*`. Penyebab gagal per file ada di pesan job; menampilkannya per baris file butuh K3. |
| 8 | Hapus class tidak memperbarui revisi dan skor | **Diperbaiki** | Diperbarui dalam transaksi yang sama. Tes: `test_8_deleting_a_class_updates_revision_and_score`. Frame yang jadi kosong tetap berstatus sama dan dihitung sebagai latar belakang; ini perlu keputusan owner. |
| 9 | Laporan lama berubah mengikuti project | **Butuh perubahan kontrak (K4)** | Sudah: class, split, kotak, gambar, laporan, dan preview dibekukan saat run dibuat. Tes: `test_9_*`. Tersisa: antarmuka mengambil gambar preview dari frame yang masih hidup, jadi gambarnya hilang bila file sumber dihapus. |
| 10 | Split mustahil dan pilihan class diabaikan | **Diperbaiki** | Ditolak sebelum masuk antrian, dengan saran yang jelas. Tes: `test_10_*`. Pratinjau pembagian sebelum training butuh K5. Server simulasi belum menerapkan aturan ini. |
| 11 | Checkpoint untuk active loop dan lanjut training | **Fase 2** | Butuh trainer sungguhan untuk menentukan isi checkpoint, dan mengubah `engines.py` (K6). Sekarang training yang terputus menjadi `failed` dan dimulai lagi oleh user. Yang tersisa: mode latih cepat, paket model berisi urutan class, dan lanjut dari checkpoint. |
| 12 | Export berjalan di dalam request dan berbagi file | **Butuh perubahan kontrak (K7)** | Sudah: export sungguhan COCO dan YOLO, isi dibekukan, satu arsip per unduhan, disk penuh ditangani. Tes: `test_12_*`. Tersisa: export tetap berjalan di dalam request, jadi dataset besar membuat browser menunggu. |
| 14 | Kalibrasi lama terpakai diam-diam | **Butuh perubahan kontrak (K8)** | Sudah: kalibrasi yang tidak cocok lagi ditolak, dan auto-label sebagian class tidak menghapus class lain. Tes: `test_14_*`. Tersisa: antarmuka baru tahu saat tombol ditekan, dan saran class yang lama tidak ditandai. |
| 15 | Skor berubah bila prompt digabung | **Diperbaiki** | Prompt pemenang dinilai ulang bersama. Batas ukuran object minimum berlaku di kalibrasi dan auto-label. Tes: `test_calibrated_thresholds_hold_when_all_prompts_run_together`, `test_calibration_ignores_objects_below_the_size_from_the_interview`. Perlu dicek lagi dengan Grounding DINO di fase 2. |
| 16 | Id dan ukuran kotak tidak divalidasi | **Diperbaiki** | Id ganda, id milik frame lain, NaN, dan kotak di luar gambar ditolak. Kotak engine dipotong ke batas gambar. Tes: `test_16_*`. Id yang sudah tidak ada disimpan sebagai kotak baru, karena tombol "Keep my draft" mengandalkannya. |
| 17 | SSE berputar tanpa akhir | **Diperbaiki** | Stream yang sudah habis mengirim `end` sekali lagi lalu tertutup. Kursor negatif ditolak di JSON. Job yang dihapus menutup stream dengan rapi. Berlaku juga di server simulasi. Tes: `test_17_*`. Balasan `204` seperti saran review butuh K9. |
| 18 | Query jumlah frame pada data besar | **Butuh perubahan kontrak (K3)** | Sudah: jumlah query tetap sama untuk 1 maupun 20.000 frame, dengan index yang sesuai. Tes: `test_18_number_of_queries_does_not_grow_with_the_frames`. Tersisa: konfirmasi hapus file di antarmuka masih membaca semua halaman frame. |
| 19 | Proses dan penyimpanan di Windows | **Diperbaiki, belum dijalankan di Windows** | Proses anak hanya menerima id dan path absolut. Diuji di Linux: nama folder non-ASCII dan berspasi, batas panjang path, media rusak, dan penulis bersamaan. Tes: `test_worker.py`, `test_media.py`. Paket versi Windows tersedia untuk semua dependensi, tetapi belum pernah dijalankan. |
| 20 | Prasyarat pemasangan | **Diperbaiki, belum dijalankan di Windows** | Cadangan launcher, cek versi `.venv`, Node 22.12+, dan tes frontend sudah ada di `setup.ps1`. Ditambah: versi paket dikunci di `backend/constraints.txt` dan Python 32-bit ditolak. Tes: `test_setup_installs_the_tested_versions`. |

## Perbaikan setelah review kedua

Codex memeriksa commit b717a32 pada 25 Des 2026 dan menemukan dua masalah P1 dan empat P2. Hasil untuk nomor 5, 6, 7, 12, 14,
dan 19 di tabel atas berlaku setelah perbaikan ini.

| Review kedua | Masalah | Hasil | Yang dikerjakan |
|---|---|---|---|
| P1 nomor 1 | Pembersih bisa menghapus unggahan yang sudah sah | **Diperbaiki** | File yang sedang ditulis dimiliki penulisnya tanpa batas waktu. Menerbitkan dan menghapus saling mengunci di satu transaksi. Umur ZIP dihitung sejak selesai. Tes: `test_a_slow_writer_keeps_its_file`, `test_a_cleaner_that_is_already_busy_leaves_a_finished_upload_alone`, `test_a_file_given_to_the_cleaner_is_never_published`, `test_files_of_a_server_that_died_are_cleaned_up_at_the_next_start`, `test_an_export_is_kept_for_an_hour_after_it_was_finished`. |
| P1 nomor 2 | Dua pembersih bisa menghilangkan perintah hapus | **Diperbaiki** | Id acak dan klaim per operasi. Versi database naik ke 2, dengan migrasi. Tes: `test_a_late_cleaner_does_not_touch_a_newer_order`, `test_a_postponed_delete_belongs_to_whoever_claimed_it_last`, `test_a_cleaner_that_dies_leaves_its_work_to_the_next`, `test_a_database_of_the_previous_version_is_upgraded`. |
| P2 nomor 3 | Proses anak hidup lebih lama dari job | **Diperbaiki sebagian, belum dijalankan di Windows** | Anak biasa dihentikan, dan antrian menunggu sampai kosong. Dua batas tersisa ada di [celah yang diketahui](#celah-yang-diketahui). Tes: `test_children_of_a_job_that_exits_at_once_do_not_outlive_it`, `test_the_next_job_waits_for_a_process_that_does_not_stop`. Untuk Job Object di Windows hanya ukuran strukturnya yang diuji. |
| P2 nomor 4 | Pembatalan tetap menerbitkan frame | **Diperbaiki** | Diperiksa di baris job dalam transaksi penerbitan. Tes: `test_7_a_cancel_just_before_publishing_publishes_nothing`, `test_7_a_cancel_just_before_boxes_are_written_writes_none`. |
| P2 nomor 5 | Kalibrasi usang lolos di antrian | **Diperbaiki** | Dasar kalibrasi disimpan di job dan diperiksa lagi. Tes: `test_14_a_change_while_the_job_waits_stops_it_before_the_engine`, `test_14_a_change_while_the_engine_runs_stops_the_writing`. |
| P2 nomor 6 | Filter duplikat membuang frame berisi orang | **Diputuskan owner: bawaannya mati** | Perubahan kontrak yang disetujui owner pada 25 Des 2026: `ExtractRequest.dedupe` sekarang `false`. Filternya tetap tersedia sebagai pilihan, dengan ambang dan cara kerja yang sama. Alasannya: pada kamera yang diam, orang setinggi 80 px terbuang di 171 dari 180 posisi, dan 320 px di 80 dari 180 (pengukuran reviewer dengan gambar buatan). Tes: `test_default_settings_keep_small_moving_objects_of_a_fixed_camera`, `test_the_mock_keeps_all_frames_by_default_too`. Antarmuka sudah mengikuti (commit e392f14 dan 5ca6115): formulirnya mengirim `dedupe: false`, kecuali user mencentang "Drop near-duplicate frames". |
| Tes tambahan | ZIP yang masih dibaca, dan commit gagal karena disk penuh | **Ditambahkan** | Tes: `test_an_export_that_is_still_being_read_stays_readable`, `test_a_failed_commit_on_a_full_disk_leaves_no_file_and_no_row`, `test_sqlite_out_of_space_is_a_clear_message`. Yang kedua menemukan bahwa commit gagal meninggalkan file sampai satu jam dan membalas galat umum; sekarang file langsung dihapus dan pesannya jelas. |

## Perbaikan setelah review ketiga

Codex memeriksa ulang commit a5c54f1. Nomor 1, 2, dan 4 dari review kedua dinyatakan tertutup.

| Tingkat | Masalah | Hasil | Yang dikerjakan |
|---|---|---|---|
| P1 | Perintah hapus hilang bila pemeriksaan file gagal | **Diperbaiki** | Hanya "file tidak ditemukan" yang dianggap sudah terhapus. Bila akses ditolak atau disk bermasalah, catatannya tetap ada dan dicoba lagi. Tes: `test_a_file_that_cannot_be_checked_is_tried_again`. |
| P2 | Job zero-shot dari versi lama melewati pemeriksaan kalibrasi | **Diperbaiki** | Job zero-shot tanpa dasar kalibrasi ditolak dengan pesan untuk kalibrasi ulang. Active loop tetap berjalan. Tes: `test_14_a_job_from_before_the_upgrade_needs_a_new_calibration`. |
| P2 | Di Linux, anak yang membuat sesi sendiri bisa lolos | **Batas yang dicatat** | Janji di `ARCHITECTURE.md` dipersempit. Kode tidak diubah. |
| P2 | Di Windows, ada celah sebelum proses masuk Job Object | **Celah yang dicatat** | Hasil baca kode, belum direproduksi. Kode tidak diubah, karena tidak bisa dijalankan di sini. |
| Tambahan | Job yang macet sambil memegang kunci tulis SQLite tidak bisa dibatalkan | **Diperbaiki** | Ditemukan saat sebuah tes macet, lalu direproduksi: pembatalan gagal setelah 30 detik dan worker tidak pernah tahu. Sekarang permintaan batal juga ditulis sebagai file, dan worker mematikan job tanpa perlu menulis ke database. Tes: `test_a_job_that_hangs_with_the_write_lock_can_be_canceled`. |

### Celah yang diketahui

- **Linux:** proses anak yang membuat sesi sendiri lalu ditinggal induknya sebelum pemeriksaan pertama (0,5 detik) tidak
  ditemukan, jadi bisa tetap hidup saat job berikutnya mulai. Reviewer berhasil mereproduksinya. Sebelum engine dipasang,
  pastikan engine itu tidak melepas anaknya ke sesi lain.
- **Windows:** proses job dibuat dalam keadaan tertangguh, lalu dimasukkan ke Job Object. Bila worker dimatikan paksa tepat
  di antara dua langkah itu, proses tertangguh bisa tertinggal. Ia belum menjalankan kode apa pun dan belum memegang
  `job.lock`. Saran reviewer: pasang Job Object saat proses dibuat, dengan
  [`PROC_THREAD_ATTRIBUTE_JOB_LIST`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute).
  Kerjakan di PC Windows, supaya bisa langsung diuji.
- **Job macet sambil memegang kunci tulis:** sampai user menekan Cancel, data masih bisa dibaca, tetapi setiap
  penyimpanan gagal setelah menunggu 30 detik dengan galat umum. Menghapus project juga gagal. Worker tidak mematikan job
  itu sendiri, karena ia tidak tahu proses mana yang memegang kunci. Setelah Cancel, job dimatikan dalam sekitar 10 detik.

Daftar periksa untuk PC Windows ada di
[SETUP_WINDOWS.md](../SETUP_WINDOWS.md#daftar-periksa-sebelum-engine-gpu-dipakai).

## Usulan perubahan kontrak

Belum ada yang diterapkan. Semuanya mengubah `schemas.py` atau `routes.py` (K6: `engines.py`), dan sebagian besar juga
butuh perubahan kecil di frontend.

| Kode | Apa | Kenapa | Bila tidak diubah |
|---|---|---|---|
| K1 | `POST /suggestions` menerima `advisor` dan `allow_cloud`. Beda dengan yang aktif dibalas `409`. | Persetujuan harus melekat pada permintaan, bukan pada layar yang mungkin sudah lama. | Jangan aktifkan advisor Claude: gambar CCTV bisa terkirim tanpa peringatan yang benar. |
| K2 | `ReviewRequest.revision` wajib. `BulkAcceptRequest` membawa jumlah atau penanda daftar yang dilihat user. | Mencegah accept untuk hasil yang belum dilihat. | Dua tab, atau auto-label ulang saat review, bisa menyetujui kotak yang tidak pernah dilihat. |
| K3 | `Asset` ditambah `extract_status`, `extract_error`, `box_count`, `human_frame_count`. `GET /frames` ditambah filter `asset_id`. `ProjectCounts` ditambah `seeds_done`. | Status per file, dan konfirmasi hapus dengan satu permintaan. | File gagal terlihat sama dengan file baru. Menghapus file pada 50.000 frame butuh 100 permintaan. |
| K4 | `GET /runs/{id}/images/{frame_id}`, serta ukuran gambar dan nama class di `FramePrediction`. | Gambar preview diambil dari snapshot run. | Preview laporan lama kehilangan gambar bila file sumber dihapus. |
| K5 | `POST /training/preview` membalas jumlah frame per split untuk sebuah `TrainConfig`. | User tahu hasil pembagian sebelum menekan Train. | User baru tahu dari pesan penolakan. |
| K6 | Di `engines.py`: mode latih cepat, paket model (keluarga, konfigurasi, urutan class, bobot), dan data checkpoint untuk melanjutkan. | Active loop dan lanjut training membutuhkannya. | Fase 2 tidak bisa membuat active loop yang benar-benar belajar. Sebaiknya diputuskan di awal fase 2. |
| K7 | Export menjadi job: `POST /exports`, lalu unduh dari `GET /exports/{id}`. | Dataset besar tidak menahan request. | Browser menunggu tanpa progres selama arsip dibuat. |
| K8 | `Calibration.stale`, `GET /calibrations/{id}`, dan penanda yang sama untuk saran class. | Antarmuka bisa memberi tahu sebelum tombol ditekan. | Tetap aman, tetapi user baru tahu dari pesan `409`. |
| K9 | Stream membalas `204` bila sudah habis, dan `after_seq` minimal 0 tertulis di kontrak. | `204` menghentikan `EventSource` secara resmi. | Tidak ada yang rusak: stream tetap berhenti lewat `end` yang diulang. |
| K10 | Gambar frame dan media prediksi memakai `Cache-Control: no-store`. | Tidak ada salinan yang tertinggal di browser setelah dihapus. | Salinan bisa tertinggal sampai 24 jam di browser PC itu sendiri. |
