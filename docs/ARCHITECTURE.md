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
5. Pembatalan ditandai di `jobs.cancel_requested` dan diperiksa engine tiap batch. Job yang tidak berhenti dalam
   10 detik dimatikan bersama semua proses yang ia mulai. Permintaan yang sama ditaruh sebentar sebagai file di `tmp/`,
   supaya worker tetap bisa mematikan job yang macet sambil memegang kunci tulis database.

### Proses

`python -m alt` (API) menjalankan `alt.worker`, dan worker menjalankan satu `alt.job_runner` per job. Yang diberikan
antar proses hanya id dan folder data, karena Windows memulai proses dari nol.

- **Satu job di seluruh sistem** dijaga oleh index unik di database, bukan hanya oleh kode worker.
- **Tanda hidup** memakai kunci file (`server.lock`, `worker.lock`, `job.lock`). Sistem operasi melepasnya saat proses
  mati, apa pun sebabnya. Heartbeat tidak dipakai, karena ikut berhenti saat PC tidur.
- **Setiap job punya nomor percobaan** (`jobs.attempt`). Tulisan dari percobaan lama ditolak.
- **Bila proses induk mati**, worker dan job berhenti sendiri dalam sekitar satu detik.
- **Job berikutnya menunggu proses yang diawasi berhenti**, termasuk proses anak yang ditinggal mati oleh induknya. Di
  Linux yang diawasi adalah process group milik job, ditambah turunan yang terlihat saat pemeriksaan tiap 0,5 detik. Di
  Windows (belum pernah dijalankan) semua proses di dalam Job Object, yang dipasang sebelum kode job berjalan
  (`windows_job.py`).
- **Batas pengawasan itu:** di Linux, proses anak yang membuat sesi sendiri (`start_new_session`) lalu ditinggal induknya
  sebelum pemeriksaan pertama masih bisa lolos. Engine tidak boleh melepas anaknya seperti itu. Di Windows ada celah
  singkat sebelum Job Object terpasang: lihat
  [celah yang diketahui](reviews/2026-12-25-backend-phase1-outcomes.md#celah-yang-diketahui).
- **Pembatalan diperiksa di baris job**, di dalam transaksi yang menerbitkan frame, kotak, atau hasil akhir.
- **Hasil, status akhir, dan satu event `end`** disimpan dalam satu transaksi.

Job yang tertinggal `running` diselesaikan saat worker mulai lagi: diulang dari awal, sampai tiga kali percobaan. Training
tidak diulang otomatis, karena bisa berjam-jam; statusnya menjadi `failed` dan user memulainya lagi.

## Ekstraksi

1. `POST /extract` memesan file yang belum diekstrak untuk satu job. Permintaan kedua tidak bisa memesan file yang sama.
2. Frame diambil menurut waktu di video, dan semuanya disimpan. Filter frame mirip (`dedupe`) adalah pilihan yang
   bawaannya mati. Bila dinyalakan, tiap frame dibandingkan dengan frame terakhir yang disimpan (perceptual hash 64-bit).
3. Frame satu file muncul sekaligus setelah file itu selesai. Bila dibatalkan atau terputus di tengah, tidak ada yang
   muncul dan file itu bisa diekstrak lagi.
4. File yang rusak tidak menghentikan file lain. Penyebabnya ada di pesan job.

Kenapa filter itu mati (keputusan owner, 25 Des 2026): hash merangkum seluruh gambar. Pada kamera yang diam, orang yang
kecil di gambar hampir tidak mengubahnya, jadi frame berisi orang terbuang sebagai duplikat. Menurunkan ambangnya tidak
cukup, karena hash dua frame bisa sama persis. Nyalakan hanya untuk rekaman dengan kamera bergerak atau adegan yang sering
berganti. Tanpa filter, jumlah frame diatur lewat `fps` dan `max_frames_per_asset`.

## Penyimpanan

```
data/
  alt.db
  projects/<project_id>/
    assets/  frames/  snapshots/  runs/  predictions/  exports/
```

- Path di database relatif terhadap folder data. Semua file satu project ada di satu folder.
- Yang akan dihapus dicatat di tabel `trash` dalam transaksi yang sama dengan penghapusan barisnya. File yang masih
  dibuka di Windows, atau yang sedang tidak bisa diakses, dicoba lagi tiap 30 detik. File setengah jadi juga tercatat di sana sampai selesai.
- File setengah jadi milik proses yang menulisnya (`trash.writer`), tanpa batas waktu. Pembersih baru boleh menghapusnya
  setelah penulisnya melepas, atau setelah proses itu terbukti mati karena kunci filenya bebas. Menerbitkan file gagal
  dengan pesan yang jelas bila catatannya sudah diserahkan ke pembersih.
- Tiap operasi hapus memberi tanda klaim sendiri (`trash.claim`) dan hanya menyelesaikan baris yang masih membawa tanda
  itu. Id di `trash` acak dan tidak pernah dipakai ulang.
- Menghapus file sumber tidak menghapus salinannya di snapshot training. Salinan itu hilang saat projectnya dihapus.
- Arsip export dibuat baru untuk tiap unduhan, dan dihapus satu jam setelah selesai dibuat.
- `PRAGMA user_version` menyimpan versi tabel, sekarang 2. Database versi 1 dinaikkan otomatis saat dibuka.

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
- `revision` naik tiap perubahan kotak dan tiap keputusan review. Penyimpanan dengan `revision` lama ditolak dengan `409`.
- Perpindahan status yang tidak ada di diagram ditolak dengan `409`. Server simulasi belum menerapkan aturan ini.
- Auto-label untuk sebagian class hanya mengganti kotak class itu. Kotak class lain di frame yang sama tetap ada.

## Engine auto-label

| | Mekanisme | Pemakaian label user |
|---|---|---|
| A | Zero-shot dari teks (Grounding DINO) | Memilih prompt dan threshold terbaik per class |
| C | Active loop: latih cepat, prediksi, review, ulangi | Benar-benar dipelajari model |
| B | Contoh visual, setelah versi pertama | Kotak user menjadi contoh |

Kalibrasi (`backend/alt/calibration.py`) menjalankan A pada seed lalu menghitung precision, recall, dan F1 per class.
F1 minimal 0,7 dinilai `good`, minimal 0,4 `weak`, di bawahnya `poor`. Bila ada class `poor` atau tanpa contoh, sistem
menyarankan C. Batas ini tebakan awal dan perlu disesuaikan dengan data nyata.

Prompt terbaik tiap class dinilai sekali lagi bersama-sama, seperti saat auto-label, karena detektor teks bisa memberi
skor berbeda bila promptnya digabung. Kalibrasi yang dibuat sebelum seed, prompt, atau ukuran object minimum berubah
ditolak, dan user diminta menjalankannya lagi. Dasar kalibrasi ikut disimpan di job, lalu diperiksa lagi sebelum engine
berjalan dan sebelum tiap frame ditulis. Bila berubah di tengah jalan, job berhenti dengan status `failed`; frame yang
sudah ditulis sebelum perubahan tetap ada. Job zero-shot dari database versi 1 tidak membawa dasar itu, jadi ditolak.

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
- Browser menyimpan gambar frame di cache sampai 24 jam (`Cache-Control: private, max-age=86400`), jadi salinannya bisa
  tertinggal di browser setelah project dihapus. Mengubahnya butuh perubahan kontrak.

## Status kode

| Bagian | Keadaan |
|---|---|
| `schemas.py`, `routes.py`, `service.py`, `engines.py`, `db.py` | Selesai |
| `interview.py`, `calibration.py` | Selesai |
| `mock_service.py`, `mock_engines.py` | Selesai, untuk mode demo dan pengembangan |
| `frontend/` | Selesai, berjalan di atas server simulasi dan service sungguhan |
| `real_service.py`, `storage.py`: project, file, frame, label, review | Selesai, diuji di Linux |
| `media.py`, `tasks.py`: ekstraksi video dan gambar | Selesai, diuji di Linux |
| `jobs.py`, `worker.py`, `job_runner.py`, `processes.py`: antrian dan worker | Selesai, diuji di Linux |
| `dataset.py`: snapshot training dan export COCO/YOLO | Selesai, diuji di Linux |
| `engine_registry.py`: pemilihan engine | Masih menunjuk ke engine simulasi untuk semua |
| Advisor (`advisor/`) | Belum, masih simulasi |
| `autolabel/`, `training/` | Fase 2, masih kosong |
