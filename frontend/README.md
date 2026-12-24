# AL&T · frontend

Gunakan Node.js 22.12+ dan npm 10+. Jalankan server mock dari folder backend di terminal terpisah menggunakan virtual environment repo.

```powershell
cd backend
..\.venv\Scripts\python.exe -m alt
```

Di terminal kedua, mulai dari root repo.

```powershell
cd frontend
npm ci
npm run dev
```

Buka alamat localhost yang dicetak Vite. Permintaan /api diteruskan ke 127.0.0.1 port 8000. Untuk port lain, atur ALT_PORT di kedua terminal sebelum menjalankan server. Data mock direset saat server dimulai ulang.

## Pemeriksaan dan build

Jalankan dari frontend.

```powershell
npm run typecheck
npm run lint
npm test
npm run build
```

Build menghasilkan dist. Mulai ulang FastAPI sesudah build pertama agar dist dipasang di http://127.0.0.1:8000/. Navigasi memakai HashRouter sehingga tautan tahap bisa dimuat ulang tanpa fallback SPA.

## Kontrak

Sesudah contracts/openapi.json diperbarui, jalankan `npm run gen:api` dari frontend, periksa tipe dan commit src/api.d.ts bersama perubahan kontrak. Jangan sunting tipe hasil generator. Permintaan JSON memakai openapi-fetch. Upload multipart memakai XMLHttpRequest untuk progres tiap file. EventSource mengikuti job sampai event end.

## Editor

Pilih class dengan angka 1–9. Tekan N untuk membuat kotak di tengah, E untuk memilih kotak berikutnya, lalu Tab ke input koordinat. Nilai X, Y, lebar dan tinggi memakai piksel gambar asli. Esc melepas pilihan. Panah kiri dan kanan menyimpan perubahan sebelum pindah frame. Ctrl+S menyimpan tanpa pindah. Review memakai A untuk menerima, R untuk menolak dan O untuk membuka lagi dari antrean yang telah dinilai.

Draf anotasi yang belum tersimpan hanya ada di memori tab. Simpan sebelum memuat ulang. Saat revisi bentrok, bandingkan kotak server dengan draf lalu pilih versi yang akan dipakai.
