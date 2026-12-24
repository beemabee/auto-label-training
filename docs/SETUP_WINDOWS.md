# Menyiapkan PC training (Windows)

Langkah ini ditulis di mesin Linux tanpa GPU dan **belum diuji di Windows**. Catat bila ada yang berbeda.

## 1. Yang perlu terpasang

- Git
- Python 3.12 64-bit
- Node.js 22 LTS atau lebih baru
- Driver NVIDIA. Pastikan `nvidia-smi` menampilkan RTX A5000.

PC tergabung ke domain kantor, jadi instalasi mungkin butuh hak admin dari tim IT.

## 2. Ambil kode dan pasang

```powershell
git clone <alamat-repo> alt
cd alt
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Skrip membuat `.venv`, memasang backend, memasang dan mem-build frontend bila ada, lalu menjalankan tes.

## 3. Jalankan

```powershell
.venv\Scripts\python -m alt
```

Buka <http://127.0.0.1:8000>. API-nya bisa dicoba di <http://127.0.0.1:8000/api/docs>.

## 4. PyTorch dengan CUDA (baru dibutuhkan di fase 2)

```powershell
.venv\Scripts\pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Hasil yang benar: `True NVIDIA RTX A5000`. PyTorch membawa CUDA sendiri, jadi versi CUDA Toolkit yang sudah terpasang
tidak harus sama. Yang penting driver cukup baru.

## 5. Konfigurasi

| Variabel | Default | Arti |
|---|---|---|
| `ALT_MODE` | `mock` | `real` tersedia setelah fase 1 |
| `ALT_DATA_DIR` | `data\` di folder repo | Pindahkan ke disk yang lega. Video dan model cepat besar. |
| `ALT_PORT` | `8000` | |
| `ANTHROPIC_API_KEY` | kosong | Dipakai advisor mulai fase 1. Jangan ditulis di file dalam repo. |

Jaringan kantor harus mengizinkan HTTPS ke `api.anthropic.com`, dan ke `pypi.org`, `download.pytorch.org`,
`registry.npmjs.org`, serta `huggingface.co` saat instalasi.
