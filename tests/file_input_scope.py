#!/usr/bin/env python3
"""No multi-file manifest expansion in the standalone media workflow."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

model = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not model:
    print("SKIP: local checksum-pinned fixture model not configured")
    raise SystemExit(77)

def run(*args, data=None):
    return subprocess.run(list(map(str, args)), input=data, capture_output=True, timeout=15)

def ffmpeg(*args):
    result = run("ffmpeg", "-nostdin", "-v", "error", *args)
    assert result.returncode == 0, result.stderr

def export(src, dest, *args, data=None):
    return run(sys.argv[1], "file", src, dest, "--model", model, "--backend", "cpu",
               "--codec", "ffv1", "--quiet", *args, data=data)

def streams(path):
    result = run("ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", path)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["streams"]

with tempfile.TemporaryDirectory(prefix="blurcam-input-scope-") as scratch:
    root = Path(scratch)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[key] = str(root / key)
    # Fixed generated frames and two artificial tones. Nothing real is mounted.
    source = root / "source.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=white:s=160x120:r=10:d=0.5",
           "-f", "lavfi", "-i", "sine=f=440:r=44100:d=0.5",
           "-f", "lavfi", "-i", "sine=f=800:r=48000:d=0.5",
           "-map", "0:v", "-map", "1:a", "-map", "2:a",
           "-c:v", "libx264", "-threads", "1", "-c:a", "aac", source)
    forbidden = root / "synthetic-neighbor.ts"
    ffmpeg("-i", source, "-map", "0:v", "-map", "0:a:1", "-c", "copy", "-f", "mpegts", forbidden)
    manifest = root / "input.m3u8"
    manifest.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
                        "#EXTINF:0.5,\nsynthetic-neighbor.ts\n#EXT-X-ENDLIST\n")
    before = {p: p.read_bytes() for p in (source, forbidden, manifest)}

    # Content probing, not just suffix: an HLS manifest disguised as an MP4
    # still must not be permitted to import the neighboring media track.
    disguised = root / "misleading.mp4"
    disguised.write_bytes(before[manifest])
    for untrusted in (manifest, disguised):
        output = root / "rejected.mkv"
        result = export(untrusted, output, "--privacy-audit")
        assert result.returncode != 0, (untrusted.name, result.stdout, result.stderr, output.exists())
        assert not result.stdout and not output.exists()
        assert b"Open standalone MP4-family, MKV or WebM input" in result.stderr
        output.write_bytes(b"keep previous export")
        result = export(untrusted, output, "--overwrite")
        assert result.returncode != 0 and output.read_bytes() == b"keep previous export"
        output.unlink()
    assert not list(root.glob(".blurcam-*"))
    assert all(path.read_bytes() == contents for path, contents in before.items())

    # Normal contained MP4, Matroska (path and stdin), and WebM still export.
    copied = root / "copied.mkv"
    result = export(source, copied)
    assert result.returncode == 0, result.stderr
    assert [s["codec_type"] for s in streams(copied)] == ["video", "audio", "audio"]
    for mode, original in (("path", copied), ("stdin", "-")):
        output = root / (mode + ".mkv")
        result = export(original, output, "--preset", "max-privacy",
                        data=copied.read_bytes() if mode == "stdin" else None)
        assert result.returncode == 0, result.stderr
        tracked = streams(output)
        assert len(tracked) == 1 and tracked[0]["nb_read_frames"] == "5"
    webm = root / "source.webm"
    ffmpeg("-i", source, "-map", "0:v", "-c:v", "libvpx-vp9", "-threads", "1", webm)
    output = root / "webm-out.mkv"
    result = export(webm, output)
    assert result.returncode == 0, result.stderr
    assert streams(output)[0]["nb_read_frames"] == "5"
print("Rejected original and disguised local playlists; no audit, new output, or overwrite. Standalone mixed-track MP4, Matroska path/stdin and WebM verified.")
