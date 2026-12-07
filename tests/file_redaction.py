#!/usr/bin/env python3
"""CPU-only fixed-region acceptance; no camera or human fixture."""
import os
import pathlib
import subprocess
import sys
import tempfile

model = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not model:
    print("SKIP: local checksum-pinned fixture model not configured")
    raise SystemExit(77)

def run(*argv, error=None):
    result = subprocess.run([str(arg) for arg in argv], capture_output=True, timeout=30)
    if error is None:
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    else:
        assert result.returncode != 0 and error.encode() in result.stderr, result.stderr
    return result.stdout

with tempfile.TemporaryDirectory(prefix="blurcam-redact-") as scratch:
    root = pathlib.Path(scratch)
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[name] = str(root / name)
    source = root / "source.mkv"
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=160x120:r=10:d=0.5",
        "-c:v", "ffv1", source)
    original = source.read_bytes()

    def export(output, *extra, error=None):
        return run(sys.argv[1], "file", source, "-o", output, "--model", model, "--backend", "cpu",
                   "--codec", "ffv1", "--quiet", *extra, error=error)

    def decode(path):
        return run("ffmpeg", "-v", "error", "-i", path, "-pix_fmt", "bgr24", "-f", "rawvideo", "-")

    baseline, output = root / "baseline.mkv", root / "masked.mkv"
    export(baseline, "--debug")
    export(output, "--debug", "--redact-region", "0,0,82,24", "--redact-region=143,90,17,30")
    before, after = decode(baseline), decode(output)
    assert len(before) == len(after) == 5 * 160 * 120 * 3
    changed = 0
    for i in range(0, len(after), 3):
        x, y = i // 3 % 160, i // 3 // 160 % 120
        if (x < 82 and y < 24) or (x >= 143 and y >= 90):
            assert after[i:i+3] == b"\0\0\0", (x, y, after[i:i+3])
            changed += before[i:i+3] != after[i:i+3]
        else:
            assert before[i:i+3] == after[i:i+3], (x, y)
    assert changed > 10_000
    private = root / "private.mkv"
    export(private, "--preset", "max-privacy", "--redact-region", "1,1,3,3")
    assert not any(decode(private))

    missing = root / "missing.mkv"
    for bad in ("-1,0,1,1", "0,0,0,2", "0,0,1", "0,0,1,2,3", "0,0,1,2x", "0,0,2147483648,2"):
        export(missing, "--redact-region=" + bad, error="expects X,Y,WIDTH,HEIGHT")
        assert not missing.exists()
    export(missing, *("--redact-region=0,0,1,1",) * 33, error="at most 32")
    assert not missing.exists()
    export("-", "--redact-region=0,0,1,1", error="requires a file output")
    for bad in ("159,0,2,1", "0,0,1,2147483647", "0,120,1,1", "2147483647,0,1,1"):
        export(missing, "--redact-region", bad, error="outside decoded frame bounds")
        assert not missing.exists()
    prior = output.read_bytes()
    export(output, "--overwrite", "--redact-region", "0,119,2,2", error="outside decoded frame bounds")
    assert output.read_bytes() == prior and source.read_bytes() == original
    assert {p.name for p in root.glob("*.mkv*")} == {"source.mkv", "baseline.mkv", "masked.mkv", "private.mkv"}
    print("Five frames: two rectangles black incl. debug overlap, exact outside equality, fail-safe additive; malformed, overflow, stdout and atomic overwrite refusals verified")
