#!/usr/bin/env python3
"""Time packaged 720p CPU file export and verify fully black synthetic output."""

import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

MATRIX = ("blur", "pixelate", "glitch")


def invoke(*args, timeout=60):
    result = subprocess.run(list(map(str, args)), capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace"))
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="blurcam")
    parser.add_argument("--baseline", help="Optional previous binary, interleaved per effect/trial")
    parser.add_argument("--model", required=True, help="Local checksum-pinned YuNet")
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--roi-microbench", action="store_true", help="Also time active effects on the synthetic tracker ROI")
    args = parser.parse_args()
    if not 6 <= args.frames <= 120 or not 1 <= args.trials <= 5:
        parser.error("use 6..120 frames and 1..5 trials")
    variants = {"candidate": args.binary}
    if args.baseline:
        variants["baseline"] = args.baseline
    with tempfile.TemporaryDirectory(prefix="blurcam-720p-") as temp:
        root = Path(temp)
        source = root / "synthetic.mkv"
        invoke("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
               "color=c=white:size=1280x720:r=30", "-frames:v", args.frames, "-c:v", "ffv1", source)
        report = {
            "resolution": "1280x720", "input_fps": 30, "frames": args.frames, "trials": args.trials,
            "cpu_threads": 2, "encoder": "ffv1",
            "scope": "wall time includes decode, real CPU detection, fail-closed output, and FFV1 encode; effects bypassed",
            "verified": "all measured outputs independently decoded to black frames; matching privacy audits",
            "modes": {},
        }
        for mode_index, mode in enumerate(MATRIX):
            times = {variant: [] for variant in variants}
            for trial in range(args.trials):
                order = list(variants)
                if (mode_index + trial) % 2:
                    order.reverse()
                for variant in order:
                    output = root / "result.mkv"
                    start = time.perf_counter()
                    audit = json.loads(invoke(
                        variants[variant], "file", source, output, "--preset", "max-privacy", "--effect", mode,
                        "--backend", "cpu", "--threads", "2", "--codec", "ffv1", "--model", args.model,
                        "--privacy-audit", "--quiet",
                    ))
                    times[variant].append(time.perf_counter() - start)
                    if not (
                        audit.get("frames_processed") == args.frames
                        and audit.get("full_frame_censor_frames") == args.frames
                        and audit.get("output_audio_streams") == 0
                    ):
                        raise RuntimeError("synthetic file did not report full-frame privacy protection")
                    # Read decoded bytes by bounded chunks, not a full raw video in memory.
                    with subprocess.Popen(
                        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(output), "-pix_fmt",
                         "bgr24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE,
                    ) as decoder:
                        size = 0
                        while block := decoder.stdout.read(1024 * 1024):
                            size += len(block)
                            if block != bytes(len(block)) or size > args.frames * 1280 * 720 * 3:
                                decoder.kill()
                                raise RuntimeError("nonblack or excess output decoded")
                        if decoder.wait(timeout=10) or size != args.frames * 1280 * 720 * 3:
                            raise RuntimeError("failed to decode the expected black frames")
                    output.unlink()
            report["modes"][mode] = {
                key: {"seconds": [round(value, 4) for value in values],
                      "median_seconds": round(statistics.median(values), 4),
                      "median_fps": round(args.frames / statistics.median(values), 2)}
                for key, values in times.items()
            }
        if args.roi_microbench:
            report["synthetic_roi_microbench"] = {}
            for mode in MATRIX:
                result = json.loads(invoke(
                    args.binary, "benchmark", "--resolution", "1280x720", "--fps", "30",
                    "--frames", args.frames, "--backend", "cpu", "--threads", "2",
                    "--model", args.model, "--effect", mode,
                ))
                if result.get("frames") != args.frames or result.get("backend") != "CPU":
                    raise RuntimeError("unexpected ROI benchmark settings")
                report["synthetic_roi_microbench"][mode] = result
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
