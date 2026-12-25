# Memasang AL&T di PC baru (Windows)

Panduan ini membawa PC Windows yang masih kosong sampai AL&T terbuka di browser. Waktunya sekitar 15 menit,
sebagian besar menunggu unduhan.

Yang berjalan setelah panduan ini adalah **mode demo**: seluruh antarmuka bisa dicoba, tetapi label, skor, dan file
model masih simulasi. GPU belum dipakai.

> Skrip pemasangan sudah dijalankan penuh di Linux dengan PowerShell 7, dan sintaksnya ditulis untuk
> Windows PowerShell 5.1. Setelah itu skrip diubah sedikit (versi paket dikunci, Python 32-bit ditolak) dan perubahan
> itu belum dijalankan. Skrip ini **belum pernah dijalankan di Windows**. Bila ada langkah yang gagal, lihat
> [Bila ada masalah](#bila-ada-masalah), dan salin pesan error-nya apa adanya saat melapor.

## Ringkasan

```powershell
git clone https://github.com/beemabee/auto-label-training.git
cd auto-label-training
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.venv\Scripts\python -m alt
```

Lalu buka <http://127.0.0.1:8000>.

## 1. Pasang tiga program

| Program | Versi | Perintah pemasangan |
|---|---|---|
| Git | terbaru | `winget install --id Git.Git -e` |
| Python | 3.12 atau lebih baru, 64-bit | `winget install --id Python.Python.3.12 -e` |
| Node.js | 22.12 atau lebih baru | `winget install --id OpenJS.NodeJS.LTS -e` |

Jalankan perintah itu di PowerShell. Bila `winget` tidak ada atau diblokir, unduh pemasangnya dari git-scm.com,
python.org, dan nodejs.org. Di pemasang Python, centang **Add python.exe to PATH**.

PC kantor yang dikelola tim IT mungkin meminta hak admin untuk memasang program.

**Tutup PowerShell lalu buka yang baru**, kemudian periksa:

```powershell
git --version      # git version 2.x
py -3.12 --version # Python 3.12.x  (bila py tidak dikenal, coba: python --version)
node --version     # v22.12.0 atau lebih tinggi
```

Ketiganya harus menampilkan nomor versi. Bila salah satu "is not recognized", program itu belum terpasang atau
terminalnya belum dibuka ulang.

## 2. Ambil kodenya

Pilih folder kerja, misalnya `C:\work`, lalu:

```powershell
cd C:\work
git clone https://github.com/beemabee/auto-label-training.git
cd auto-label-training
```

Hindari folder yang disinkronkan OneDrive: ribuan file kecil di `node_modules` membuatnya lambat.

## 3. Jalankan skrip pemasangan

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Skrip ini:

1. memeriksa versi Python dan Node.js,
2. membuat lingkungan Python di folder `.venv`,
3. memasang backend,
4. memasang dan mem-build frontend,
5. menjalankan tes frontend dan backend.

Tidak ada yang dipasang di luar folder repo. Skrip selesai dengan benar bila baris terakhirnya seperti ini:

```
160 passed, 1 warning in 41.66s

AL&T is ready. Start it with:
    .venv\Scripts\python.exe -m alt
```

Jumlah tes bisa bertambah di versi berikutnya. Yang penting tidak ada tulisan `failed`.

## 4. Jalankan AL&T

```powershell
.venv\Scripts\python -m alt
```

Biarkan jendela ini terbuka, lalu buka <http://127.0.0.1:8000> di browser **pada PC yang sama**. Hentikan server
dengan `Ctrl+C`.

Di bawah deretan langkah ada tulisan **Demo mode**. Itu tandanya datanya simulasi, dan semuanya kembali ke awal
setiap server dimulai ulang.

Yang bisa dicoba di project **Warehouse demo**:

1. **Label:** tekan `2` untuk memilih helmet, tarik kotak di gambar, simpan dengan `Ctrl+S`.
2. **Auto-label:** pilih "Learn from my labels", lalu tekan tombolnya. Frame yang Anda label sendiri tidak berubah.
3. **Review:** terima dengan `A`, tolak dengan `R`, atau perbaiki kotaknya lalu "Save and approve".
4. **Train**, lalu **Results:** jalankan training dan lihat skornya.

Project **Empty project** menunjukkan tampilan saat belum ada data.

### Memakai data sendiri (mode real)

```powershell
$env:ALT_MODE = "real"
$env:ALT_DATA_DIR = "D:\alt-data"   # opsional
.venv\Scripts\python -m alt
```

Upload, ekstraksi video, label, review, dan export bekerja sungguhan, dan datanya tetap ada setelah server dimulai
ulang. Saran class, auto-label, dan training **masih simulasi**: skor dan modelnya bukan hasil dari data Anda. Mode ini
**belum pernah dicoba di Windows**. Untuk kembali ke demo: `Remove-Item Env:ALT_MODE`.

## 5. Memperbarui ke versi terbaru

```powershell
cd C:\work\auto-label-training
git pull
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Skrip aman dijalankan berulang kali.

## Bila ada masalah

| Yang terlihat | Penyebab | Yang dilakukan |
|---|---|---|
| `running scripts is disabled on this system` | Kebijakan PowerShell | Pakai perintah persis seperti di langkah 3, dengan `-ExecutionPolicy Bypass`. |
| `Python 3.12 or newer was not found` | Python belum terpasang, atau terminal belum dibuka ulang | Pasang Python, buka PowerShell baru. Bila `python` membuka Microsoft Store, itu bukan Python sungguhan. |
| `The .venv folder uses Python ...` | `.venv` dibuat dengan Python lama | Hapus folder `.venv`, jalankan skrip lagi. |
| `Node.js ... is too old` | Node.js di bawah 22.12 | Pasang Node.js LTS terbaru. |
| `npm ci` atau `pip install` gagal dengan error jaringan atau sertifikat | Proxy atau firewall kantor | Minta tim IT membuka HTTPS ke `pypi.org`, `files.pythonhosted.org`, dan `registry.npmjs.org`. |
| `Filename too long` saat `git clone` | Batas panjang path Windows | `git config --global core.longpaths true`, lalu clone lagi di folder yang pendek seperti `C:\work`. |
| Server gagal mulai, port sudah dipakai | Ada program lain di port 8000 | `$env:ALT_PORT = "8010"`, jalankan lagi, buka `http://127.0.0.1:8010`. |
| `ALT_HOST=... would open AL&T to the network` | `ALT_HOST` diisi selain `127.0.0.1` | Hapus variabel itu: `Remove-Item Env:ALT_HOST`. AL&T tanpa login, jadi sengaja hanya bisa dibuka dari PC itu sendiri. |
| `AL&T is already running with the data folder ...` | Server lain memakai folder data yang sama | Tutup jendela server yang lama, atau pakai `ALT_DATA_DIR` lain. |
| Halaman kosong atau `Not Found` di alamat utama | Frontend belum di-build | Jalankan skrip langkah 3 lagi, lalu mulai ulang server. |
| Browser di PC lain tidak bisa membuka | Memang dibatasi | Buka dari PC tempat AL&T berjalan. |

Untuk error lain, salin seluruh teks dari baris `==` terakhir sampai akhir.

## Konfigurasi

Semuanya opsional dan diatur lewat variabel lingkungan sebelum server dijalankan.

| Variabel | Default | Arti |
|---|---|---|
| `ALT_PORT` | `8000` | Port server. |
| `ALT_HOST` | `127.0.0.1` | Hanya menerima `127.0.0.1` atau `localhost`. |
| `ALT_MODE` | `mock` | `mock` untuk demo, `real` untuk memakai data sendiri. |
| `ALT_DATA_DIR` | `data\` di folder repo | Tempat database, video, dan frame di mode `real`. Taruh di disk lokal yang lega, paling panjang 120 karakter. |
| `ANTHROPIC_API_KEY` | kosong | Untuk saran class lewat Claude nantinya. Jangan ditulis di file dalam repo. |

## Nanti, saat AI sungguhan dipasang: GPU dan PyTorch

Bagian ini **belum dibutuhkan** untuk mode demo. Simpan untuk tahap auto-label dan training sungguhan.

Periksa GPU:

```powershell
nvidia-smi
```

Nama GPU dan versi driver harus tampil. Lalu pasang PyTorch dengan CUDA ke dalam `.venv`:

```powershell
.venv\Scripts\pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Hasil yang benar diawali `True`, diikuti nama GPU. PyTorch membawa CUDA sendiri, jadi versi CUDA Toolkit yang
terpasang tidak harus sama. Yang penting driver NVIDIA cukup baru. Unduhan ini butuh akses ke
`download.pytorch.org`, dan model auto-label nantinya butuh `huggingface.co`.

### Daftar periksa sebelum engine GPU dipakai

Untuk developer yang pertama kali menjalankan mode real di Windows 11 x64. Pengawasan proses dan penghapusan file di
Windows baru diuji dengan simulasi di Linux. Latar belakangnya ada di
[hasil review backend](reviews/2026-12-25-backend-phase1-outcomes.md#celah-yang-diketahui).

1. **Job Object terpasang.**
   - [ ] Jalankan dari `.venv` di PowerShell, lalu di terminal IDE yang sudah memakai Job Object sendiri.
   - [ ] `AssignProcessToJobObject` dan resume berhasil untuk launcher `.venv`, Python, dan anak bertingkat.
   - [ ] Simulasikan kegagalan assignment, lalu pastikan tidak ada proses tersisa.
2. **Tidak ada proses yang tertinggal.**
   - [ ] Matikan worker pada tiga saat: sebelum assignment, setelah assignment sebelum resume, dan saat anak aktif. Tidak
     boleh ada proses tertangguh atau proses GPU yang tersisa. Saat pertama adalah celah yang sudah diketahui.
   - [ ] Uji induk yang langsung keluar, dan pembatalan paksa.
   - [ ] `ActiveProcesses` bernilai nol sebelum job berikutnya mulai.
3. **File di NTFS.** Tiap kali, periksa file di disk dan baris di tabel `trash`.
   - [ ] Hapus file yang sedang dibaca.
   - [ ] Tolak akses ke file untuk sementara, lalu pulihkan izinnya.
   - [ ] Penuhi disk, dan mulai ulang server di tengah pekerjaan.
