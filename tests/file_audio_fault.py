"""Real synthetic file CLI; inject the demuxer's explicit audio corrupt flag."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

model = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not model:
    raise SystemExit(77)

binary, interposer = sys.argv[1:]

def run(*args, env=None):
    return subprocess.run(list(map(str, args)), env=env, capture_output=True, timeout=15)

with tempfile.TemporaryDirectory(prefix="blurcam-audio-fault-") as scratch:
    root = Path(scratch)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[key] = str(root / key)
    source, output = root / "source.mkv", root / "result.mkv"
    clip = run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
               "color=white:s=160x120:r=10:d=1", "-f", "lavfi", "-i", "sine=f=440:d=1",
               "-f", "lavfi", "-i", "sine=f=800:d=1", "-map", "0:v", "-map", "1:a", "-map", "2:a",
               "-c:v", "ffv1", "-c:a", "pcm_s16le", source)
    assert clip.returncode == 0, clip.stderr
    before = source.read_bytes()

    def export(*args, inject=True):
        env = {**os.environ, "LD_PRELOAD": interposer} if inject else None
        return run(binary, "file", source, output, "--model", model, "--backend", "cpu",
                   "--codec", "ffv1", "--privacy-audit", "--quiet", *args, env=env)

    failed = export()
    assert failed.returncode != 0 and not failed.stdout and not output.exists(), (
        failed.returncode, failed.stdout, failed.stderr, output.exists())
    assert b"corrupt audio packet" in failed.stderr
    output.write_bytes(b"keep prior file")
    failed = export("--overwrite", "--preset", "max-privacy", "--audio", "copy")
    assert failed.returncode != 0 and not failed.stdout and output.read_bytes() == b"keep prior file"
    assert b"corrupt audio packet" in failed.stderr
    output.unlink()

    for options, inject, expected in (((), False, 2), (("--preset", "max-privacy"), True, 0)):
        done = export(*options, inject=inject)
        assert done.returncode == 0, done.stderr
        report = json.loads(done.stdout)
        assert report["frames_processed"] == 10 and report["output_audio_streams"] == expected
        result = run("ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", output)
        assert result.returncode == 0, result.stderr
        tracks = json.loads(result.stdout)["streams"]
        assert len(tracks) == 1 + expected and tracks[0]["nb_read_frames"] == "10"
        output.unlink()
    assert not list(root.glob(".blurcam-*")) and source.read_bytes() == before
print("Flagged late audio corruption: copy refused without audit/publication, prior file kept, both clean audio tracks and explicit drop verified")
