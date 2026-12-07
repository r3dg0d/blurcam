#!/usr/bin/env python3
"""Real CLI/decoder/encoder with a test-only scripted geometric detector."""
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

binary, interposer = sys.argv[1:]
def run(*argv, env=None):
    done = subprocess.run(list(map(str, argv)), env=env, capture_output=True, timeout=15)
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    return done.stdout

with tempfile.TemporaryDirectory(prefix="blurcam-detector-fault-") as scratch:
    root = Path(scratch)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[key] = str(root / key)
    source = root / "test-pattern.mkv"
    run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10",
        "-vf", "loop=loop=5:size=1:start=0", "-frames:v", "6", "-c:v", "ffv1", source)
    original = source.read_bytes()
    env = {**os.environ, "LD_PRELOAD": interposer}
    for mode in ("last-known-region", "expanded-face", "upper-body", "full-frame"):
        output = root / (mode + ".mkv")
        report = json.loads(run(
            binary, "file", source, output, "--model", model, "--backend", "cpu", "--codec", "ffv1",
            "--effect", "censor", "--detection-interval", "1", "--privacy-failsafe", "--failsafe-mode", mode,
            "--privacy-audit", "--debug", "--quiet", env=env,
        ))
        pixels = run("ffmpeg", "-nostdin", "-v", "error", "-i", output, "-pix_fmt", "bgr24", "-f", "rawvideo", "-")
        size = 160 * 120 * 3
        assert len(pixels) == 6 * size and report["frames_processed"] == 6
        black = [not any(pixels[n * size : (n + 1) * size]) for n in range(6)]
        assert black[1:5] == [False, True, True, False], (mode, black, report)
        expected_full = 3 if mode == "full-frame" else 2
        assert report["full_frame_censor_frames"] == expected_full
        assert report["regional_censor_frames"] == 3 - expected_full
    assert source.read_bytes() == original

print("All four modes: recovered output visible, injected detector fault and first confirmation fully black even with debug, then output reopens; audit matches")
