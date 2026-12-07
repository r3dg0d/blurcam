"""Publication must use the staged inode and the original output directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

model = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not model:
    raise SystemExit(77)

binary, pause_sync = sys.argv[1:]
with tempfile.TemporaryDirectory(prefix="blurcam-publish-identity-") as scratch:
    root = Path(scratch)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
        os.environ[key] = str(root / key)
    source = root / "source.mkv"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "color=white:s=160x120:r=10:d=0.5", "-c:v", "ffv1", str(source)],
                   check=True, timeout=10)
    original = source.read_bytes()

    for change in ("stage", "parent"):
        outdir = root / (change + "-out")
        other = root / (change + "-alternate")
        outdir.mkdir()
        other.mkdir()
        through = root / (change + "-link")
        through.symlink_to(outdir, target_is_directory=True)
        ready, resume = root / (change + "-ready"), root / (change + "-resume")
        dest = through / "output.mkv"
        if change == "parent":
            dest.write_bytes(b"keep existing destination")
        env = {**os.environ, "LD_PRELOAD": pause_sync,
               "BLURCAM_TEST_SYNC_READY": str(ready), "BLURCAM_TEST_SYNC_RESUME": str(resume)}
        cmd = [binary, "file", source, dest, "--model", model, "--backend", "cpu",
               "--codec", "ffv1", "--preset", "max-privacy", "--privacy-audit", "--quiet"]
        if change == "parent":
            cmd.append("--overwrite")
        with subprocess.Popen(list(map(str, cmd)), env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 8
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(.01)
                assert ready.exists(), "writer did not reach the real fsync barrier"
                stage, = outdir.glob(".blurcam-*")
                if change == "stage":
                    stage.rename(root / "detached-stage")
                    unexpected = stage
                else:
                    through.unlink()
                    through.symlink_to(other, target_is_directory=True)
                    unexpected = other / stage.name
                unsafe_bytes = b"not the writer's verified private output"
                unexpected.write_bytes(unsafe_bytes)
                resume.touch()
                stdout, stderr = proc.communicate(timeout=8)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=4)
        assert proc.returncode != 0 and not stdout, (change, proc.returncode, stdout, stderr)
        assert b"output staging file changed" in stderr or b"output directory changed" in stderr
        assert not (other / "output.mkv").exists()
        if change == "parent":
            assert (outdir / "output.mkv").read_bytes() == b"keep existing destination"
        else:
            assert not (outdir / "output.mkv").exists()
        assert unexpected.read_bytes() == unsafe_bytes
        unexpected.unlink()
        assert not list(outdir.glob(".blurcam-*"))
        assert not list(other.glob(".blurcam-*"))
    assert source.read_bytes() == original

print("Swapped stage or re-pointed destination folder: no audit, no publication, unrelated bytes retained")
