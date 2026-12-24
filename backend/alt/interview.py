"""The interview form. The UI renders whatever is listed here, in this order."""

from __future__ import annotations

from .schemas import InterviewQuestion as Q
from .schemas import QuestionOption as O


def _options(**pairs: str) -> list[O]:
    return [O(value=value, label=label) for value, label in pairs.items()]


QUESTIONS: list[Q] = [
    Q(
        id="goal",
        title="Apa yang ingin Anda buat?",
        type="single",
        required=True,
        options=_options(
            detection="Deteksi object",
            counting="Menghitung object",
            ppe="Kepatuhan APD (helm, rompi, dan lain-lain)",
            intrusion="Area terlarang / intrusi",
            other="Lainnya",
        ),
    ),
    Q(
        id="goal_note",
        title="Ceritakan singkat kebutuhannya",
        type="text",
        help="Contoh: hitung orang tanpa helm di area forklift.",
    ),
    Q(
        id="objects",
        title="Object apa saja yang ingin dideteksi?",
        type="objects",
        help="Boleh dikosongkan. Sistem akan mengusulkan dari frame Anda.",
    ),
    Q(id="label_occluded", title="Object yang tertutup sebagian ikut dilabel?", type="bool"),
    Q(id="label_truncated", title="Object yang terpotong tepi gambar ikut dilabel?", type="bool"),
    Q(
        id="min_object_px",
        title="Ukuran object terkecil (piksel)",
        type="number",
        help="Object yang lebih kecil diabaikan.",
    ),
    Q(
        id="lighting",
        title="Kondisi pencahayaan",
        type="multi",
        options=_options(day="Siang", night="Malam", ir="Inframerah (IR)", indoor="Dalam ruangan"),
    ),
    Q(
        id="camera_angle",
        title="Sudut kamera",
        type="single",
        options=_options(
            mixed="Campuran", overhead="Tegak lurus dari atas", high_angle="Miring dari atas", eye_level="Sejajar mata"
        ),
    ),
    Q(
        id="deploy_target",
        title="Model akan dijalankan di mana?",
        type="single",
        options=_options(undecided="Belum tahu", edge="Perangkat edge", server_gpu="Server dengan GPU", cpu="CPU saja"),
    ),
    Q(id="target_fps", title="Target FPS", type="number", help="Kosongkan bila tidak ada target."),
    Q(
        id="priority",
        title="Mana yang lebih penting?",
        type="single",
        options=_options(speed="Kecepatan", balanced="Seimbang", accuracy="Akurasi"),
    ),
]
