# Format snapshot dataset

Snapshot adalah satu-satunya masukan `Trainer.train`. Backend membuatnya saat run dibuat, dan isinya tidak berubah
setelah itu. Tiap engine mengubahnya sendiri ke format yang ia butuhkan.

```
data/projects/<project_id>/snapshots/<run_id>/
  manifest.json
  images/<frame_id>.jpg
  train.json
  val.json
  test.json        # tidak ada bila split test = 0
```

## manifest.json

```json
{
  "format": 1,
  "run_id": "…",
  "created_at": "2026-12-24T10:00:00+00:00",
  "classes": [
    { "index": 0, "id": "<class_id>", "name": "person" },
    { "index": 1, "id": "<class_id>", "name": "helmet" }
  ],
  "splits": { "train": 140, "val": 40, "test": 20 },
  "split": { "strategy": "by_segment", "segment_seconds": 30, "seed": 42 }
}
```

`index` selalu berurutan dari 0. Hasil prediksi dikembalikan sebagai `class_id`, bukan `index`.

## train.json, val.json, test.json

Format deteksi COCO dengan `images`, `annotations`, dan `categories`:

- `categories[].id` sama dengan `index` di manifest, jadi mulai dari **0**. Engine yang mengharapkan 1 harus menggesernya.
- `images[].file_name` relatif terhadap `images/`. `images[].frame_id` berisi id frame AL&T.
- `bbox` adalah `[x, y, w, h]` dalam piksel, sudah dipotong ke batas gambar.
- `iscrowd` selalu 0, dan `area` = w × h.
- Gambar tanpa anotasi tetap tercantum. Itu contoh latar belakang.

## Pembagian split

1. Kelompokkan frame: `(asset_id, floor(timestamp_s / segment_seconds))`. Gambar lepas menjadi kelompok sendiri.
2. Acak urutan kelompok dengan `seed`, lalu isi test, val, dan train sampai mendekati rasionya.
3. Satu kelompok tidak pernah terbagi ke dua split.
4. Bila ada split yang wajib tetapi kosong, tolak run dengan pesan yang jelas. Jangan diam-diam memakai split acak.
5. Split yang tidak punya satu kotak pun juga ditolak, karena skornya tidak akan berarti.

Gambar di `images/` bisa berupa hard link ke frame aslinya, jadi engine hanya boleh membacanya.
