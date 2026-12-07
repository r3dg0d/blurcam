#!/usr/bin/env python3
"""File-only CPU regression with generated pixels, tones and tag sentinels."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import tomllib

MODEL = os.environ.get("BLURCAM_SYNTHETIC_FILE_MODEL") or os.environ.get("BLURCAM_TEST_MODEL")
if not MODEL:
    print("SKIP: local checksum-pinned fixture model not configured")
    raise SystemExit(0)


def run(*args, ok=True):
    result = subprocess.run([str(arg) for arg in args], capture_output=True, timeout=30)
    assert (result.returncode == 0) == ok, result.stderr.decode(errors="replace")
    return result


def probe(path):
    return json.loads(run(
        "ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", path,
    ).stdout)


def tags(obj):
    return {key.lower(): value for key, value in obj.get("tags", {}).items()}


def audio(streams):
    return [s for s in streams if s["codec_type"] == "audio"]


with tempfile.TemporaryDirectory(prefix="blurcam-file-tags-") as scratch:
    root = pathlib.Path(scratch)
    for variable, directory in (
        ("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
        ("XDG_RUNTIME_DIR", "runtime"), ("XDG_CACHE_HOME", "cache"),
    ):
        os.environ[variable] = str(root / directory)
    source = root / "synthetic.mkv"
    run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=0.5",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5",
        "-map", "0:v", "-map", "1:a", "-c:v", "ffv1", "-c:a", "pcm_s16le",
        "-metadata", "title=fixture-container-marker", "-metadata", "comment=fixture-comment-marker",
        "-metadata:s:a:0", "title=fixture-stream-marker", source,
    )
    binary = sys.argv[1]
    input_metadata = probe(source)
    original = source.read_bytes()
    assert tags(input_metadata["format"])["title"] == "fixture-container-marker"
    assert tags(audio(input_metadata["streams"])[0])["title"] == "fixture-stream-marker"

    def export(name, *extra):
        output = root / f"{name}.mkv"
        result = run(
            binary, "file", source, output, "--model", MODEL, "--backend", "cpu", "--codec", "ffv1",
            "--quiet", "--privacy-audit", *extra,
        )
        report = json.loads(result.stdout)
        assert report["schema_version"] == 3 and report["frames_processed"] == 5
        assert b"fixture-container-marker" not in result.stdout and str(source).encode() not in result.stdout
        headers = probe(output)
        assert headers["streams"][0]["nb_read_frames"] == "5"
        return output, report, headers

    def assert_tags(headers, *, contain, with_audio):
        global_tags = tags(headers["format"])
        assert (global_tags.get("title") == "fixture-container-marker") == contain
        assert (global_tags.get("comment") == "fixture-comment-marker") == contain
        copied = audio(headers["streams"])
        assert len(copied) == int(with_audio)
        if copied:
            assert (tags(copied[0]).get("title") == "fixture-stream-marker") == contain

    _, copy_report, copied = export("default")
    assert copy_report["metadata_policy"] == "copy"
    assert_tags(copied, contain=True, with_audio=True)
    private_output, private_report, cleared = export("private", "--preset", "max-privacy")
    assert private_report["metadata_policy"] == "drop" and private_report["audio_policy"] == "drop"
    assert private_report["full_frame_censor_frames"] == 5
    assert_tags(cleared, contain=False, with_audio=False)
    pixels = run("ffmpeg", "-v", "error", "-i", private_output, "-f", "rawvideo", "-pix_fmt", "bgr24", "-").stdout
    assert len(pixels) == 5 * 160 * 120 * 3 and not any(pixels)

    retained, retained_report, transparent = export("tags-only", "--metadata", "drop", "--audio", "copy")
    assert retained_report["metadata_policy"] == "drop" and retained_report["output_audio_streams"] == 1
    assert_tags(transparent, contain=False, with_audio=True)

    def audio_hash(path):
        return run("ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "hash", "-").stdout

    assert audio_hash(retained) == audio_hash(source)
    _, overridden_report, overridden = export("override", "--preset", "max-privacy", "--metadata", "copy")
    assert overridden_report["metadata_policy"] == "copy"
    assert_tags(overridden, contain=True, with_audio=False)

    config = root / "profile.toml"
    config.write_text('[output]\nmetadata="drop"\n[profiles.labelled.output]\nmetadata="copy"\n')
    saved = root / "effective.toml"
    _, configured_report, configured = export("config", "--config", config, "--save-config", saved)
    assert configured_report["metadata_policy"] == "drop"
    assert tomllib.loads(saved.read_text())["output"]["metadata"] == "drop"
    assert_tags(configured, contain=False, with_audio=True)
    _, profile_report, profiled = export("profile", "--config", config, "--profile", "labelled", "--preset", "max-privacy")
    assert profile_report["metadata_policy"] == "copy"
    assert_tags(profiled, contain=True, with_audio=False)

    impossible = root / "invalid.mkv"
    failed = run(binary, "file", source, impossible, "--metadata", "invalid", "--backend", "cpu", ok=False)
    assert b"metadata must be copy or drop" in failed.stderr and not impossible.exists()
    assert source.read_bytes() == original
    assert not list(root.glob(".blurcam-*"))
    print("Source tag copy/drop, max-privacy defaults, precedence, frame count, and audio payload verified")
