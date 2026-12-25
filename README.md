# AL&T: Auto Label & Training

*A local web app that turns CCTV footage into an object detection model: you label 10 to 20 frames, the AI labels
the rest, you review, and one button trains the model. The interface is in English; these documents are in Indonesian.*

Dari rekaman CCTV ke model deteksi object. Anda melabel 10 sampai 20 gambar, sistem melabel sisanya, Anda memeriksa
hasilnya, lalu model dilatih dengan satu tombol. Semuanya berjalan di satu PC dengan GPU NVIDIA, tanpa login, dan
hanya bisa dibuka dari PC itu sendiri.

![Layar Label: kotak digambar di atas frame, daftar class dan kotak di sisi kanan](docs/images/label.png)

## Status

Ada dua mode:

- **Demo** (bawaan): antarmuka lengkap di atas server simulasi dengan data contoh. Data hilang saat server berhenti.
- **Real**: upload, ekstraksi video, label manual, review, dan export bekerja dengan data Anda dan tersimpan di disk.
  **Saran class, auto-label, dan training masih simulasi** di mode ini juga. Skor dan file modelnya bukan hasil dari
  data Anda, dan ditandai "simulated".

| Tahap | Status |
|---|---|
| Kontrak API, skema database, interface engine, server simulasi | Selesai |
| Antarmuka (bahasa Inggris, tujuh langkah dari Data sampai Results) | Selesai, diuji di Chrome dengan server simulasi. Dengan backend sungguhan: upload, ekstraksi, dan hapus file dicoba langsung; halaman langkah lain hanya dipastikan terbuka tanpa error |
| Backend sungguhan: upload, ekstraksi video, antrian job, export dataset | Selesai, diuji di Linux |
| Engine auto-label dan training, di PC ber-GPU | Belum |
| AI belajar dari koreksi, tes menyeluruh | Belum |

Belum diuji: Windows, GPU, dan rekaman CCTV asli. Video asli baru satu (1920x1080, 14 detik). Daftar frame sudah
diuji dengan 20.000 baris buatan, bukan 20.000 gambar.

## Mulai

**Windows:** ikuti [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md). Ringkasnya:

```powershell
git clone https://github.com/beemabee/auto-label-training.git
cd auto-label-training
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.venv\Scripts\python -m alt
```

**Linux atau macOS**, dengan Python 3.12+ dan Node.js 22.12+:

```bash
git clone https://github.com/beemabee/auto-label-training.git
cd auto-label-training
python3 -m venv .venv && .venv/bin/pip install -c backend/constraints.txt -e "./backend[dev]"
(cd frontend && npm ci && npm run build)
.venv/bin/python -m alt
```

Lalu buka <http://127.0.0.1:8000> dan pilih project "Warehouse demo".

**Mode real**, untuk memakai data sendiri:

```powershell
$env:ALT_MODE = "real"; .venv\Scripts\python -m alt    # Windows
```

```bash
ALT_MODE=real .venv/bin/python -m alt                  # Linux atau macOS
```

Datanya masuk ke folder `data/`, atau ke folder di `ALT_DATA_DIR`. Untuk kembali ke demo, hapus variabel `ALT_MODE`.

![Layar Results: skor, unduhan, dan grafik training](docs/images/results.png)

## Cara kerjanya

1. **Data:** tambahkan gambar atau video. Video dipotong menjadi frame. Membuang frame yang mirip adalah pilihan, dan
   bawaannya mati, karena pada kamera CCTV yang diam frame berisi orang bisa ikut terbuang.
2. **Classes:** jawab beberapa pertanyaan tentang kebutuhannya, lalu pilih object yang ingin dideteksi.
3. **Label:** gambar kotak pada 10 sampai 20 frame contoh (seed).
4. **Auto-label:** AI melabel frame sisanya. Pekerjaan manusia tidak pernah ditimpa mesin.
5. **Review:** terima, tolak, atau perbaiki hasil AI, mulai dari yang paling meragukan.
6. **Train:** latih model dengan pengaturan bawaan, atau ubah di "Advanced settings".
7. **Results:** skor, grafik, perbandingan per frame, dan unduhan model.

Model training bawaan adalah RF-DETR (Apache-2.0). YOLO tersedia sebagai pilihan, tetapi berlisensi AGPL-3.0, jadi
periksa lisensinya sebelum dipakai.

## Dokumen

- [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md): memasang di PC Windows baru, termasuk penanganan masalah
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): komponen, alur job, dan aturan status frame
- [docs/DATASET_FORMAT.md](docs/DATASET_FORMAT.md): bentuk dataset yang diterima engine training
- [contracts/openapi.json](contracts/openapi.json): kontrak API
- [docs/reviews/](docs/reviews/): dua review kode oleh agent kedua. Temuan antarmuka sudah diperbaiki. Hasil untuk
  20 temuan backend, beserta usulan perubahan kontrak yang menunggu keputusan, ada di
  [2026-12-25-backend-phase1-outcomes.md](docs/reviews/2026-12-25-backend-phase1-outcomes.md).
- [AGENTS.md](AGENTS.md): aturan untuk agent AI dan kontributor yang mengubah kode

## Mengembangkan

```bash
.venv/bin/pytest -q backend
.venv/bin/ruff check backend && .venv/bin/ruff format --check backend
cd frontend && npm run typecheck && npm run lint && npm test
```

Frame CCTV, dataset, bobot model, dan API key tidak boleh masuk git. Folder `data/` sudah diabaikan.

## Lisensi

[Apache-2.0](LICENSE). Font Epilogue (SIL Open Font License 1.1) ikut dibundel ke hasil build lewat paket
`@fontsource-variable/epilogue`. Video dibaca dengan `opencv-python-headless` (Apache-2.0), yang membawa FFmpeg berlisensi
LGPL-2.1. `frontend/src/tokens.css` dan `base.css` berasal dari kerangka tema
[Hallmark](https://github.com/nutlope/hallmark) (MIT).
