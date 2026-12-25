# Arsitektur

Dokumen ini menjelaskan desain lengkap. Yang sudah ada kodenya ditandai di bagian [Status kode](#status-kode).

## Komponen

```mermaid
flowchart LR
  subgraph PC["PC training (Windows, RTX A5000)"]
    UI["Frontend<br/>React di browser"]
    API["API<br/>FastAPI, 127.0.0.1:8000"]
    DB[("SQLite<br/>data + antrian job")]
    FS[("Disk<br/>video, frame, dataset, model")]
    W["Worker<br/>satu job sekaligus"]
    AL["Auto-label<br/>Grounding DINO"]
    TR["Training<br/>RF-DETR, YOLO, Faster R-CNN"]
    AD["Advisor<br/>saran object"]
  end
  CL["Claude API"]
  UI -->|HTTP + SSE| API
  API --> DB
  API --> FS
  W -->|ambil job, tulis event| DB
  W --> AL & TR & AD
  AL & TR --> FS
  AD -->|sekitar 20 frame + jawaban interview| CL
```

- **API** hanya melayani permintaan singkat. Pekerjaan berat selalu menjadi job.
- **Worker** adalah proses terpisah. Tiap job dijalankan di subprocess sendiri, sehingga VRAM pasti terlepas saat job
  selesai dan crash saat training tidak mematikan aplikasi.
- **Satu job sekaligus**, karena auto-label dan training berebut GPU yang sama.
- **SQLite sebagai antrian.** Untuk satu PC, Redis atau message broker hanya menambah hal yang harus dirawat.
- **Advisor** satu-satunya bagian yang mengirim data keluar. Tersedia model lokal sebagai pengganti.

## Alur job

1. API menulis baris `jobs` berstatus `queued` dan langsung membalas `202`.
2. Worker mengambil baris tertua dan menjalankan engine lewat interface di `backend/alt/engines.py`.
3. Engine melapor lewat `JobContext`; worker menambah baris `job_events`.
4. API meneruskan `job_events` ke browser lewat SSE. Browser yang terputus melanjutkan dari `Last-Event-ID`.
5. Pembatalan ditandai di `jobs.cancel_requested` dan diperiksa engine tiap batch.

## Status frame

```mermaid
stateDiagram-v2
  [*] --> unlabeled
  unlabeled --> labeled: disimpan user
  unlabeled --> auto: auto-label
  auto --> reviewed: accept atau disimpan user
  auto --> rejected: reject
  reviewed --> auto: reopen
  rejected --> auto: reopen
  rejected --> reviewed: accept atau disimpan user
```

- Frame `labeled` dan `reviewed` tidak pernah ditimpa mesin.
- Frame yang kotaknya pernah disimpan user juga tidak pernah ditimpa mesin, walaupun statusnya kembali `auto` karena
  reopen. Ini dicatat per frame, terpisah dari status, dan berlaku juga untuk frame yang sengaja disimpan kosong.
- Kalibrasi, class, dan ambang skor dalam satu permintaan harus milik project yang sama. Yang bukan ditolak.
- Yang masuk training: `labeled` dan `reviewed`. Frame `auto` hanya ikut bila `include_auto_above` diisi.
- Frame tanpa kotak yang disimpan user adalah contoh latar belakang, dan ikut training.
- `revision` naik tiap perubahan kotak. Penyimpanan dengan `revision` lama ditolak dengan `409`.

## Engine auto-label

| | Mekanisme | Pemakaian label user |
|---|---|---|
| A | Zero-shot dari teks (Grounding DINO) | Memilih prompt dan threshold terbaik per class |
| C | Active loop: latih cepat, prediksi, review, ulangi | Benar-benar dipelajari model |
| B | Contoh visual, setelah versi pertama | Kotak user menjadi contoh |

Kalibrasi (`backend/alt/calibration.py`) menjalankan A pada seed lalu menghitung precision, recall, dan F1 per class.
F1 minimal 0,7 dinilai `good`, minimal 0,4 `weak`, di bawahnya `poor`. Bila ada class `poor` atau tanpa contoh, sistem
menyarankan C. Batas ini tebakan awal dan perlu disesuaikan dengan data nyata.

Prompt dan threshold dipilih pada seed yang sama dengan yang dipakai menilai, jadi angkanya cenderung terlalu bagus.
UI harus menyebutnya sebagai perkiraan.

## Training

- Default RF-DETR ukuran Nano sampai Large, berlisensi Apache 2.0.
- YOLO dari Ultralytics berlisensi AGPL-3.0. Ultralytics menyatakan lisensi itu juga mencakup model hasil training dan
  kode aplikasinya, kecuali membeli lisensi Enterprise. Karena itu YOLO adalah pilihan, bukan default, dan UI
  menampilkan lisensinya.
- Split default `by_segment`: frame yang berdekatan dalam satu video masuk ke split yang sama. Split acak membuat skor
  CCTV terlihat jauh lebih bagus dari kenyataan.
- Tiap training memakai snapshot dataset yang tidak berubah: lihat [DATASET_FORMAT.md](DATASET_FORMAT.md).

## Keamanan

- Server hanya mendengarkan `127.0.0.1` dan menolak nama host lain. Tidak ada login karena hanya satu pengguna.
- `ALT_HOST` hanya menerima `127.0.0.1` atau `localhost`. Nilai lain membuat server menolak berjalan, karena membuka
  akses dari komputer lain butuh autentikasi lebih dulu.
- API key dibaca dari environment, tidak disimpan di database atau git.

## Status kode

| Bagian | Keadaan |
|---|---|
| `schemas.py`, `routes.py`, `service.py`, `engines.py`, `db.py` | Selesai |
| `interview.py`, `calibration.py` | Selesai |
| `mock_service.py`, `mock_engines.py` | Selesai, hanya untuk pengembangan |
| `frontend/` | Selesai, berjalan di atas server simulasi |
| Service sungguhan, worker, ekstraksi, advisor, export dataset | Fase 1 |
| `autolabel/`, `training/` | Fase 2, masih kosong |
