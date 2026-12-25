# AL&T: aturan untuk agent

AL&T (Auto Label & Training): aplikasi web lokal untuk membuat model deteksi object dari gambar atau video.
Alur: upload → ekstrak frame → interview + saran object → user melabel 10–20 seed → auto-label → review → train.

Baca dulu: `docs/ARCHITECTURE.md`, lalu `contracts/openapi.json` atau `backend/alt/schemas.py`.

## Pembagian folder

Kerjakan hanya folder jalur Anda.

| Jalur | Folder | Fase |
|---|---|---|
| Kontrak | `backend/alt/schemas.py`, `routes.py`, `service.py`, `engines.py`, `contracts/` | 0, selesai |
| Backend | `backend/` selain kontrak, `autolabel/`, dan `training/` | 1 |
| Frontend | `frontend/` | 1 |
| Engine auto-label | `backend/alt/autolabel/` | 2, di PC GPU |
| Engine training | `backend/alt/training/` | 2, di PC GPU |

**Kontrak tidak diubah sepihak.** Bila butuh perubahan, tulis usulannya di laporan Anda: apa, kenapa, dan akibatnya
bila tidak diubah. Setelah kontrak berubah, jalankan `python -m alt.export_openapi` dalam commit yang sama.

## Menjalankan

```bash
python3 -m venv .venv && .venv/bin/pip install -e "./backend[dev]"
(cd frontend && npm ci && npm run build)   # tanpa ini server hanya melayani API
.venv/bin/python -m alt            # server mock di http://127.0.0.1:8000, dokumentasi di /api/docs
.venv/bin/pytest -q backend
.venv/bin/ruff check backend && .venv/bin/ruff format --check backend
```

Di Windows jalankan `scripts\setup.ps1` (lihat `docs/SETUP_WINDOWS.md`) dan ganti `.venv/bin/` dengan
`.venv\Scripts\`. Data server mock hilang setiap restart.

## Aturan produk

- Target utama adalah Windows 11. Pakai `pathlib`, jangan bergantung pada `fork` atau perintah shell Unix.
- Satu pengguna, tanpa login, hanya di localhost. Jangan menambah autentikasi atau membuka CORS.
- Teks antarmuka dan pesan API berbahasa Inggris baku (keputusan user, 24 Des 2026). Dokumen untuk manusia tetap berbahasa Indonesia.
- Kode, nama variabel, dan komentar berbahasa Inggris.
- Bbox selalu `[x, y, w, h]` dalam piksel gambar asli, titik nol di kiri atas.
- Pekerjaan manusia tidak pernah ditimpa mesin.
- Frame CCTV, dataset, bobot model, dan API key tidak pernah masuk git.
