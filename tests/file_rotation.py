"""Synthetic rotation and display-coordinate mask acceptance."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

def run(*argv, error=None):
    result = subprocess.run([str(arg) for arg in argv], capture_output=True, timeout=30)
    if error is None:
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    else:
        assert result.returncode != 0 and error in " ".join(result.stderr.decode().split()), result.stderr
    return result.stdout


def decode(path):
    return run("ffmpeg", "-v", "error", "-noautorotate", "-i", path, "-pix_fmt", "bgr24", "-f", "rawvideo", "-")


with tempfile.TemporaryDirectory(prefix="blurcam-rotate-") as scratch:
    root = pathlib.Path(scratch)
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[name] = str(root / name)
    source = root / "source.mp4"
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x96:r=10:d=0.5",
        "-vf", "setsar=3/2", "-pix_fmt", "yuv444p", "-c:v", "libx264", "-qp", "0", "-threads", "1", source)

    def export(src, dest, *extra, error=None):
        return run(sys.argv[1], src, dest, *extra, error=error)

    def tagged(path, angle, *flags):
        run("ffmpeg", "-v", "error", "-display_rotation", str(angle), *flags, "-i", source,
            "-c", "copy", path)

    print("Testing both quarter-turn directions and an inverted frame", flush=True)
    for angle in (90, -90, 180):
        rotated = root / f"source-{angle}.mp4"
        upright = root / f"reference-{angle}.mkv"
        expected, actual = (root / f"{prefix}-{angle}.mkv" for prefix in ("expected", "actual"))
        tagged(rotated, angle)
        original = rotated.read_bytes()
        run("ffmpeg", "-v", "error", "-i", rotated, "-c:v", "ffv1", "-map_metadata", "-1", upright)
        export(upright, expected)
        export(rotated, actual, "--redact-region", "12,20,21,11", "--metadata", "copy")
        assert rotated.read_bytes() == original
        probe = json.loads(run("ffprobe", "-v", "error", "-select_streams", "v:0",
                               "-show_streams", "-of", "json", actual))["streams"][0]
        width, height = (160, 96) if angle == 180 else (96, 160)
        assert (probe["width"], probe["height"]) == (width, height)
        assert probe["sample_aspect_ratio"] == ("3:2" if angle == 180 else "2:3")
        assert not any(d["side_data_type"] == "Display Matrix" for d in probe.get("side_data_list", []))
        before, after = decode(expected), decode(actual)
        assert len(before) == len(after) == 5 * width * height * 3
        masked = 0
        for start in range(0, len(after), 3):
            i = start // 3 % (width * height)
            x, y = i % width, i // width
            if 12 <= x < 33 and 20 <= y < 31:
                assert after[start:start + 3] == b"\0\0\0", (angle, x, y)
                masked += before[start:start + 3] != after[start:start + 3]
            else:
                assert before[start:start + 3] == after[start:start + 3], (angle, x, y)
        assert masked > 500

    prior = actual.read_bytes()
    export(root / "source-90.mp4", actual, "--overwrite", "--redact-region", "100,0,1,1",
           error="outside decoded frame bounds")
    assert actual.read_bytes() == prior
    for bad, angle, opts in (("angle", 45, ()), ("mirror", 90, ("-display_hflip",))):
        rotated = root / f"{bad}.mp4"
        tagged(rotated, angle, *opts)
        untouched = root / "must-not-exist.mkv"
        export(rotated, untouched, error="unsupported display matrix")
        assert not untouched.exists()
    assert not list(root.glob(".blurcam-*"))
    print("Verified upright bounds, aspect ratios, black masks, outside pixels and atomic rejection.")
