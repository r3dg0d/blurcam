#!/usr/bin/env python3
"""Deterministically cancel an actual synthetic file export during final sync."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

model = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not model:
    print("SKIP: local checksum-pinned fixture model not configured")
    raise SystemExit(77)

binary, interposer = sys.argv[1:]
with tempfile.TemporaryDirectory(prefix="blurcam-cancel-") as scratch:
    root = Path(scratch)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[key] = str(root / key)
    source = root / "source.mkv"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
         "color=white:s=160x120:r=10:d=0.5", "-c:v", "ffv1", str(source)],
        check=True, timeout=10,
    )
    original = source.read_bytes()

    for name, incoming_signal, replace in (
        ("new", signal.SIGTERM, False), ("existing", signal.SIGINT, True),
    ):
        output = root / (name + ".mkv")
        previous = b"preserve existing destination"
        if replace:
            output.write_bytes(previous)
        ready, resume = root / (name + "-ready"), root / (name + "-resume")
        env = {
            **os.environ, "LD_PRELOAD": interposer,
            "BLURCAM_TEST_SYNC_READY": str(ready), "BLURCAM_TEST_SYNC_RESUME": str(resume),
        }
        cli = [
            binary, "file", str(source), str(output), "--model", model, "--backend", "cpu",
            "--codec", "ffv1", "--preset", "max-privacy", "--privacy-audit", "--quiet",
        ]
        if replace:
            cli.append("--overwrite")
        with subprocess.Popen(cli, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 8
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert ready.exists(), "actual writer did not reach the sync barrier"
                assert len(list(root.glob(".blurcam-*"))) == 1
                assert output.exists() == replace
                proc.send_signal(incoming_signal)
                resume.touch()
                out, err = proc.communicate(timeout=8)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=3)
        assert proc.returncode == 130, (name, proc.returncode, out, err)
        assert not out and b"Interrupted" in err, (out, err)
        assert not list(root.glob(".blurcam-*")), "staged output was not cleaned"
        if replace:
            assert output.read_bytes() == previous
        else:
            assert not output.exists()
        assert source.read_bytes() == original

print("SIGTERM and SIGINT during final sync: exit 130, no audit success, no new output, no overwrite, no staged file; input untouched")
