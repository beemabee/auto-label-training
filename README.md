# AL&T: Auto Label & Training

Dari rekaman CCTV ke model deteksi object: user melabel 10–20 gambar, sistem melabel sisanya, lalu melatih model
dengan satu tombol. Berjalan di satu PC Windows dengan GPU NVIDIA.

## Status

| Tahap | Status |
|---|---|
| Fase 0: kontrak API, skema database, interface engine, server mock | Selesai |
| Fase 1a: frontend | Selesai. Berbahasa Inggris, didesain ulang dengan Hallmark, diuji di Chrome dengan server mock |
| Saling review antar agent | Dua laporan Codex ada di `docs/reviews/`. Temuan UI sudah diperbaiki; temuan backend baru sebagian, lihat di bawah |
| Fase 1b: backend sungguhan | Belum |
| Fase 2: engine auto-label dan training, di PC GPU | Belum |
| Fase 3: active loop dan tes end-to-end | Belum |

Saat ini yang bisa dijalankan adalah antarmuka lengkap di atas **server mock** dengan data contoh. Belum ada
ekstraksi video, AI, atau training sungguhan.

Dari 20 temuan di `docs/reviews/2026-12-24-backend-review-by-codex.md`, tiga sudah diperbaiki di server mock: koreksi
manusia yang tertimpa setelah reopen (1), kalibrasi lintas project (2), dan server yang bisa dibuka ke jaringan (13).
Sisanya menyangkut backend sungguhan dan menjadi daftar kerja fase 1b.

## Mulai

- Di PC training (Windows): [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md)
- Di Linux atau macOS: lihat "Menjalankan" di [AGENTS.md](AGENTS.md)

## Dokumen

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): komponen, alur job, dan aturan status
- [docs/DATASET_FORMAT.md](docs/DATASET_FORMAT.md): bentuk dataset yang diterima engine training
- [contracts/openapi.json](contracts/openapi.json): kontrak API
