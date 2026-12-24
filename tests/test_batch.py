import os

import pytest
from PIL import Image, ImageDraw

from ascxconv.cli import main


def _make_sample(path, color, size=(40, 30)):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA", size, (10, 10, 10, 255))
    ImageDraw.Draw(im).rectangle((6, 6, size[0] - 6, size[1] - 6), fill=color)
    if path.suffix.lower() in (".jpg", ".jpeg"):
        im = im.convert("RGB")
    im.save(path)


def test_batch_matches_single_file_conversion_and_jobs_parity(tmp_path):
    src = tmp_path / "inputs"
    _make_sample(src / "alpha.png", (220, 40, 40, 255))
    _make_sample(src / "BETA.JPG", (40, 200, 80, 255))
    _make_sample(src / "فضا space.png", (50, 90, 230, 255))
    (src / "notes.txt").write_text("ignore me", encoding="utf-8")

    out_seq = tmp_path / "out_seq"
    out_par = tmp_path / "out_par"
    out_single = tmp_path / "out_single"
    out_single.mkdir()

    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out_seq),
                "--format",
                "svg",
                "--width",
                "30",
                "--quality",
                "balanced",
                "--jobs",
                "1",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out_par),
                "--format",
                "svg",
                "--width",
                "30",
                "--quality",
                "balanced",
                "--jobs",
                "2",
            ]
        )
        == 0
    )

    expected_names = {"alpha.svg", "BETA.svg", "فضا space.svg"}
    assert {p.name for p in out_seq.iterdir()} == expected_names
    assert {p.name for p in out_par.iterdir()} == expected_names

    for img_name, out_name in [
        ("alpha.png", "alpha.svg"),
        ("BETA.JPG", "BETA.svg"),
        ("فضا space.png", "فضا space.svg"),
    ]:
        single_path = out_single / out_name
        assert (
            main(
                [
                    "convert",
                    str(src / img_name),
                    "--width",
                    "30",
                    "--quality",
                    "balanced",
                    "-o",
                    str(single_path),
                ]
            )
            == 0
        )
        assert (out_seq / out_name).read_bytes() == single_path.read_bytes()
        assert (out_par / out_name).read_bytes() == single_path.read_bytes()


def test_batch_recursive_preserves_relative_structure_and_excludes_output_dir(
    tmp_path,
):
    src = tmp_path / "tree"
    _make_sample(src / "root.png", (200, 20, 20, 255))
    _make_sample(src / "sub" / "nested.png", (20, 200, 20, 255))
    out_inside = src / "exports"

    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out_inside),
                "--format",
                "png",
                "--width",
                "20",
            ]
        )
        == 0
    )
    assert (out_inside / "root.png").is_file()
    assert not (out_inside / "sub" / "nested.png").exists()

    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out_inside),
                "--format",
                "png",
                "--width",
                "20",
                "--recursive",
                "--force",
            ]
        )
        == 0
    )
    assert (out_inside / "root.png").is_file()
    assert (out_inside / "sub" / "nested.png").is_file()
    assert not (out_inside / "exports").exists()


def test_batch_dry_run_creates_nothing(tmp_path, capsys):
    src = tmp_path / "imgs"
    _make_sample(src / "one.png", (100, 150, 200, 255))
    out = tmp_path / "never_created"
    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out),
                "--format",
                "html",
                "--dry-run",
            ]
        )
        == 0
    )
    assert not out.exists()
    stdout = capsys.readouterr().out
    assert "one.html" in stdout


def test_batch_preflight_catches_collisions_and_source_overwrite(tmp_path):
    src = tmp_path / "collide"
    _make_sample(src / "photo.png", (255, 0, 0, 255))
    _make_sample(src / "photo.jpg", (0, 255, 0, 255))
    out = tmp_path / "out"
    assert main(["batch", str(src), "--output-dir", str(out), "--format", "svg"]) == 1
    assert not out.exists()

    src2 = tmp_path / "case"
    _make_sample(src2 / "Logo.png", (255, 0, 0, 255))
    _make_sample(src2 / "logo.webp", (0, 0, 255, 255))
    assert main(["batch", str(src2), "--output-dir", str(out), "--format", "txt"]) == 1
    assert not out.exists()

    single = tmp_path / "self_dir"
    _make_sample(single / "keep.png", (255, 128, 0, 255))
    orig_bytes = (single / "keep.png").read_bytes()
    assert (
        main(
            [
                "batch",
                str(single),
                "--output-dir",
                str(single),
                "--format",
                "png",
                "--force",
            ]
        )
        == 1
    )
    assert (single / "keep.png").read_bytes() == orig_bytes


def test_batch_partial_failure_no_overwrite_and_fail_fast(tmp_path, capsys):
    src = tmp_path / "mix"
    _make_sample(src / "a_good.png", (10, 200, 10, 255))
    (src / "b_corrupt.png").write_bytes(b"not-a-png")
    _make_sample(src / "c_good.png", (10, 10, 200, 255))
    out = tmp_path / "out"

    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--width",
                "20",
            ]
        )
        == 1
    )
    assert (out / "a_good.txt").is_file()
    assert (out / "c_good.txt").is_file()
    assert not (out / "b_corrupt.txt").exists()
    err = capsys.readouterr().err
    assert "b_corrupt.png" in err

    orig_a = (out / "a_good.txt").read_bytes()
    (out / "a_good.txt").write_bytes(b"SENTINEL")
    assert (
        main(
            [
                "batch",
                str(src / "a_good.png"),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--width",
                "20",
            ]
        )
        == 1
    )
    assert (out / "a_good.txt").read_bytes() == b"SENTINEL"

    assert (
        main(
            [
                "batch",
                str(src / "a_good.png"),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--width",
                "20",
                "--force",
            ]
        )
        == 0
    )
    assert (out / "a_good.txt").read_bytes() == orig_a

    out_ff = tmp_path / "out_ff"
    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out_ff),
                "--format",
                "txt",
                "--width",
                "20",
                "--fail-fast",
            ]
        )
        == 1
    )
    assert (out_ff / "a_good.txt").is_file()
    assert not (out_ff / "c_good.txt").exists()


def test_batch_empty_directory_and_invalid_jobs(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "out"
    assert main(["batch", str(empty), "--output-dir", str(out), "--format", "txt"]) == 1
    assert not out.exists()
    assert (
        main(
            [
                "batch",
                str(empty),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--jobs",
                "0",
            ]
        )
        == 1
    )


def test_batch_skips_directory_symlink_loops(tmp_path):
    src = tmp_path / "loop"
    _make_sample(src / "ok.png", (120, 40, 200, 255))
    sub = src / "sub"
    sub.mkdir()
    loop_link = sub / "back"
    try:
        os.symlink(src, loop_link, target_is_directory=True)
    except OSError:
        pytest.skip(
            "Symlink creation requires elevated privileges on this Windows host"
        )
    out = tmp_path / "out"
    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--recursive",
                "--width",
                "20",
            ]
        )
        == 0
    )
    assert (out / "ok.txt").is_file()


def test_batch_duplicate_inputs_and_multi_root_collision(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    _make_sample(a / "same.png", (255, 0, 0, 255))
    _make_sample(b / "same.png", (0, 255, 0, 255))
    out = tmp_path / "out"
    assert (
        main(
            [
                "batch",
                str(a / "same.png"),
                str(a / "same.png"),
                "--output-dir",
                str(out),
                "--format",
                "txt",
            ]
        )
        == 1
    )
    assert not out.exists()
    assert (
        main(["batch", str(a), str(b), "--output-dir", str(out), "--format", "txt"])
        == 1
    )
    assert not out.exists()


def test_batch_keyboard_interrupt_returns_130_and_cleans_temp_files(
    tmp_path, monkeypatch
):
    from ascxconv import batch

    src = tmp_path / "kb"
    _make_sample(src / "01.png", (255, 0, 0, 255))
    _make_sample(src / "02.png", (0, 255, 0, 255))
    out = tmp_path / "out"
    real_convert = batch._convert_item
    calls = 0

    def interrupt_second(args, plan, item):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return real_convert(args, plan, item)

    monkeypatch.setattr(batch, "_convert_item", interrupt_second)
    assert (
        main(
            [
                "batch",
                str(src),
                "--output-dir",
                str(out),
                "--format",
                "txt",
                "--width",
                "16",
            ]
        )
        == 130
    )
    assert (out / "01.txt").is_file()
    assert not (out / "02.txt").exists()
    assert not list(out.glob("*.tmp"))
