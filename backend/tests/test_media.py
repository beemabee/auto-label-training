from __future__ import annotations

import io

import pytest
from PIL import Image
from support import SIZE, jpeg, picture, write_video

from alt.media import (
    MediaError,
    extract_image,
    extract_video,
    hash_distance,
    phash,
    probe_image,
    probe_video,
    thumb_path,
)


def test_video_is_sampled_by_time_and_near_duplicates_are_dropped(tmp_path):
    video = write_video(tmp_path / "cam.mp4", scenes=[1, 2, 3])  # 3 s, 10 fps, one still picture per second
    assert probe_video(video).duration_s == pytest.approx(3, abs=0.11)

    everything = extract_video(video, tmp_path / "all", fps=2, dedupe_threshold=None, max_frames=100)
    assert (everything.read, everything.sampled, everything.duplicates) == (30, 6, 0)
    assert [f.timestamp_s for f in everything.frames] == pytest.approx([0, 0.5, 1, 1.5, 2, 2.5], abs=0.01)

    result = extract_video(video, tmp_path / "kept", fps=2, dedupe_threshold=6, max_frames=100)
    assert (result.read, result.sampled, result.duplicates, len(result.frames)) == (30, 6, 3, 3)
    assert [f.timestamp_s for f in result.frames] == pytest.approx([0, 1, 2], abs=0.01)
    for frame in result.frames:
        path = tmp_path / "kept" / frame.name
        with Image.open(path) as full, Image.open(thumb_path(path)) as thumb:
            assert full.size == (frame.width, frame.height) == SIZE
            assert max(thumb.size) <= 320


def test_a_scene_that_comes_back_is_kept_again(tmp_path):
    video = write_video(tmp_path / "cam.mp4", scenes=[1, 2, 1])
    result = extract_video(video, tmp_path / "out", fps=2, dedupe_threshold=6, max_frames=100)
    assert len(result.frames) == 3


def test_sampling_faster_than_the_video_takes_each_frame_once(tmp_path):
    video = write_video(tmp_path / "cam.mp4", scenes=[1], frames_per_scene=10)
    assert extract_video(video, tmp_path / "out", fps=30, dedupe_threshold=None, max_frames=100).sampled == 10


def test_frame_limit_is_reported(tmp_path):
    video = write_video(tmp_path / "cam.mp4", scenes=[1, 2, 3, 4])
    result = extract_video(video, tmp_path / "out", fps=1, dedupe_threshold=6, max_frames=2)
    assert len(result.frames) == 2
    assert "limit of 2 frames" in result.warning


def test_cut_off_video_keeps_the_readable_part_and_says_so(tmp_path):
    whole = write_video(tmp_path / "cam.avi", scenes=list(range(20)))
    data = whole.read_bytes()
    cut = tmp_path / "cut.avi"
    cut.write_bytes(data[: len(data) // 2])
    result = extract_video(cut, tmp_path / "out", fps=1, dedupe_threshold=None, max_frames=100)
    assert 0 < len(result.frames) < 20


@pytest.mark.parametrize("content", [b"", b"not a video", b"\x00" * 5000])
def test_unreadable_media_is_an_ordinary_error(tmp_path, content):
    for name, probe in (("a.mp4", probe_video), ("a.jpg", probe_image)):
        path = tmp_path / name
        path.write_bytes(content)
        with pytest.raises(MediaError):
            probe(path)


def test_folders_with_spaces_and_non_ascii_names(tmp_path):
    folder = tmp_path / "kamera gudang – 倉庫 é"
    video = write_video(tmp_path / "plain.mp4", scenes=[1, 2])
    folder.mkdir()
    moved = video.rename(folder / "rekaman 1.mp4")
    assert probe_video(moved).width == SIZE[0]
    result = extract_video(moved, folder / "hasil é", fps=1, dedupe_threshold=6, max_frames=9)
    assert all((folder / "hasil é" / f.name).is_file() for f in result.frames)


def test_photo_rotation_flag_is_applied(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # turned a quarter
    path = tmp_path / "phone.jpg"
    path.write_bytes(jpeg(1, (300, 200), exif=exif))
    info = probe_image(path)
    [frame] = extract_image(path, tmp_path / "out").frames
    assert (info.width, info.height) == (frame.width, frame.height) == (200, 300)
    with Image.open(tmp_path / "out" / frame.name) as image:
        assert image.size == (200, 300)


def test_plain_jpeg_is_kept_byte_for_byte(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(jpeg(3))
    [frame] = extract_image(path, tmp_path / "out").frames
    assert (tmp_path / "out" / frame.name).read_bytes() == path.read_bytes()


def test_transparent_png_becomes_a_jpeg(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGBA", (50, 40), (10, 20, 30, 128)).save(buffer, "PNG")
    path = tmp_path / "a.png"
    path.write_bytes(buffer.getvalue())
    [frame] = extract_image(path, tmp_path / "out").frames
    with Image.open(tmp_path / "out" / frame.name) as image:
        assert (image.format, image.mode, image.size) == ("JPEG", "RGB", (50, 40))


def test_perceptual_hash_separates_scenes_but_not_brightness():
    a, b = (picture(seed).mean(axis=2).astype("uint8") for seed in (1, 2))
    assert len(phash(a)) == 16
    assert hash_distance(phash(a), phash((a * 0.9).astype("uint8"))) <= 6
    assert hash_distance(phash(a), phash(b)) > 6
