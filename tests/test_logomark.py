"""tools/logomark.py: turning an image into a channel logomark."""
import importlib.util
import json
import subprocess
import sys

import pytest

from conftest import ROOT

TOOL = ROOT / "tools" / "logomark.py"


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("logomark", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_image(ffmpeg, path, size, fill, box):
    """A solid image with a colored box in the middle."""
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=%s" % (fill, size),
                    "-frames:v", "1", "-vf", "drawbox=x=iw/4:y=ih/4:w=iw/2:h=ih/2:color=%s:t=fill" % box,
                    str(path)], check=True)


def test_square_image_becomes_32x32_grid(tool, ffmpeg_bin, tmp_path):
    img = tmp_path / "logo.png"
    make_image(ffmpeg_bin, img, "64x64", "0x0b0f26", "0xc0392b")
    lm = tool.convert(tool.load(str(img), "contain", "neighbor", ffmpeg_bin, None), 4, "#c0392b", 60, 128)
    assert lm["type"] == "pixel"
    assert len(lm["rows"]) == 32 and all(len(r) == 32 for r in lm["rows"])
    # navy reuses the built-in "k", the channel color reuses "c": no palette needed
    assert "palette" not in lm
    assert lm["rows"][0] == "k" * 32
    assert lm["rows"][16] == "k" * 8 + "c" * 16 + "k" * 8


def test_wide_image_is_padded_with_transparent_rows(tool, ffmpeg_bin, tmp_path):
    img = tmp_path / "wide.png"
    make_image(ffmpeg_bin, img, "64x32", "0x0b0f26", "0x0b0f26")
    lm = tool.convert(tool.load(str(img), "contain", "neighbor", ffmpeg_bin, None), 4, "#666666", 60, 128)
    assert lm["rows"][0] == "." * 32 and lm["rows"][-1] == "." * 32
    assert lm["rows"][16] == "k" * 32


def test_transparent_background_and_own_colors(tool, ffmpeg_bin, tmp_path):
    img = tmp_path / "white.png"
    make_image(ffmpeg_bin, img, "64x64", "white", "0x00a000")
    lm = tool.convert(tool.load(str(img), "contain", "neighbor", ffmpeg_bin, "#ffffff"), 4, "#666666", 0, 128)
    assert lm["rows"][0] == "." * 32
    (letter,) = {ch for r in lm["rows"] for ch in r} - {"."}
    assert list(lm["palette"]) == [letter]
    # ffmpeg builds round colors a little differently on the way through YUV
    assert tool.dist(tool.rgb(lm["palette"][letter]), tool.rgb("#00a000")) < 10


def test_cli_prints_json_and_writes_preview(ffmpeg_bin, tmp_path):
    img = tmp_path / "logo.png"
    make_image(ffmpeg_bin, img, "64x64", "0x0b0f26", "0xc0392b")
    preview = tmp_path / "preview.png"
    out = subprocess.run([sys.executable, str(TOOL), str(img), "--color", "#c0392b", "--compact",
                          "--preview", str(preview), "--ffmpeg", ffmpeg_bin],
                         check=True, capture_output=True, text=True).stdout
    lm = json.loads(out)["logomark"]
    assert len(lm["rows"]) == 32
    assert preview.read_bytes().startswith(b"\x89PNG")
