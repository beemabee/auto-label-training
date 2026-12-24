# AL&T: Auto Label & Training

Dari rekaman CCTV ke model deteksi object: user melabel 10–20 gambar, sistem melabel sisanya, lalu melatih model
dengan satu tombol. Berjalan di satu PC Windows dengan GPU NVIDIA.

## Status

| Tahap | Status |
|---|---|
| Fase 0: kontrak API, skema database, interface engine, server mock | Selesai |
| Fase 1a: frontend | Selesai, diuji di Chrome dengan server mock |
| Fase 1b: backend sungguhan | Belum |
| Fase 2: engine auto-label dan training, di PC GPU | Belum |
| Fase 3: active loop dan tes end-to-end | Belum |

Saat ini yang bisa dijalankan adalah antarmuka lengkap di atas **server mock** dengan data contoh. Belum ada
ekstraksi video, AI, atau training sungguhan.

## Mulai

- Di PC training (Windows): [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md)
- Di Linux atau macOS: lihat "Menjalankan" di [AGENTS.md](AGENTS.md)

## Dokumen

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): komponen, alur job, dan aturan status
- [docs/DATASET_FORMAT.md](docs/DATASET_FORMAT.md): bentuk dataset yang diterima engine training
- [contracts/openapi.json](contracts/openapi.json): kontrak API
