#!/usr/bin/env python3
"""Offline, synthetic integration tests. No camera, model download or network access."""
import json, os, pathlib, select, subprocess, sys, tempfile, tomllib
BIN = str(pathlib.Path(sys.argv[1]).resolve())
checks = 0
def run(args, ok=True, **kw):
    global checks
    p = subprocess.run([str(x) for x in args], capture_output=True, timeout=60, **kw)
    checks += 1
    assert (p.returncode == 0) == ok, (args, p.returncode, p.stderr.decode(errors="replace"))
    return p
def probe(p):
    return json.loads(run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", p]).stdout)
def call(*args, **kw): return run([BIN, *args], **kw)
with tempfile.TemporaryDirectory(prefix="blurcam-integration-") as d:
    d = pathlib.Path(d)
    os.environ["XDG_CONFIG_HOME"] = str(d / "config")
    os.environ["XDG_DATA_HOME"] = str(d / "data")
    call("--help")
    call("--version")
    for command in ["file", "preview", "webcam", "virtualcam", "effects", "models", "benchmark", "info", "devices", "completions"]:
        call(command, "--help")
    call("effects")
    call("effects", "glitch")
    names = set(call("effects", "--names").stdout.decode().splitlines())
    assert len(names - {"rgb-glitch", "overlay"}) >= 15
    assert {"grayscale", "sepia", "duotone", "threshold", "emboss", "mirror"} <= names
    for slot in ["0=blur", "10=blur", "9=invalid", "9=overlay"]:
        rejected = call("preview", "--filter-slot", slot, ok=False)
        assert b"filter slot" in rejected.stderr or b"--filter-slot" in rejected.stderr
    call("effects", "no-such-effect", ok=False)
    call("info")
    call("devices")
    call("models", "list")
    for shell in ["bash", "zsh", "fish"]:
        completion = call("completions", shell).stdout
        assert b"--privacy-audit" in completion and b"--audio" in completion
    call("file", "missing.mp4", "out.mp4", ok=False)
    no_mux = call("file", "missing.mp4", "-", "--privacy-audit", ok=False)
    assert not no_mux.stdout and b"requires file output" in no_mux.stderr
    call("info", "--confidence", "nan", ok=False)
    call("info", "--padding", "-1", ok=False)
    call("info", "--effect", "nonexistent", ok=False)
    call("info", "--mask", "face", ok=False)
    cfg = d / "saved.toml"
    call("info", "--preset", "privacy", "--pixel-size", "42", "--save-config", cfg)
    text = cfg.read_text()
    assert "42" in text and "privacy_failsafe = true" in text
    call("info", "--save-config", cfg, ok=False)
    cfg.write_text('[effects]\nstack=["censor"]\n[profiles.custom.effects]\nstack=["invert"]\n')
    saved = d / "profile.toml"
    call("info", "--config", cfg, "--profile", "custom", "--effect", "pixelate,rgbshift", "--save-config", saved)
    assert tomllib.loads(saved.read_text())["effects"]["stack"] == ["pixelate", "rgbshift"]
    # Optional model-dependent tests are enabled explicitly by the developer/CI.
    model = os.environ.get("BLURCAM_TEST_MODEL")
    if model:
        model = str(pathlib.Path(model).resolve())
        source = d / "input.mkv"
        run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=1",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
             "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "ffv1", "-c:a", "pcm_s16le",
             "-metadata:s:a:0", "title=Fixture440", "-metadata:s:a:1", "title=Fixture880", source])
        target = d / "private.mkv"
        unaudited = call("file", source, target, "--model", model, "--privacy-failsafe",
                         "--codec", "ffv1", "--quiet")
        assert not unaudited.stdout, "Audit output was not opt-in"
        def audit(*args):
            return json.loads(call("file", *args, "--model", model, "--codec", "ffv1",
                                   "--privacy-audit", "--quiet").stdout)
        opaque = audit(source, d / "audited.mkv", "--privacy-failsafe")
        assert opaque == {
            "schema_version": 3,
            "frames_processed": 10,
            "tracking_uncertain_frames": 10,
            "failsafe_enabled": True,
            "failsafe_frames": 10,
            "full_frame_censor_frames": 10,
            "regional_censor_frames": 0,
            "debug_overlay_enabled": False,
            "audio_policy": "copy",
            "metadata_policy": "copy",
            "output_audio_streams": 2,
            "disclaimer": "Counts describe pipeline decisions, not verified anonymity. "
                          "Faces can be missed; copied audio is not anonymized.",
        }
        disabled = audit(source, d / "disabled.mkv", "--privacy-failsafe=false")
        assert disabled == dict(opaque, failsafe_enabled=False, failsafe_frames=0,
                                full_frame_censor_frames=0)
        audited_raw = run(["ffmpeg", "-v", "error", "-i", d / "audited.mkv",
                           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]).stdout
        assert len(audited_raw) == 10 * 160 * 120 * 3 and not any(audited_raw)

        s = probe(target)["streams"]
        v = next(x for x in s if x["codec_type"] == "video")
        assert (v["width"], v["height"], v["nb_read_frames"], v["avg_frame_rate"]) == (160, 120, "10", "10/1")
        def audio_streams(path):
            return [s for s in probe(path)["streams"] if s["codec_type"] == "audio"]
        def audio_hash(path, index):
            return run(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:a:{index}",
                        "-c", "copy", "-f", "hash", "-"]).stdout
        tracks = audio_streams(target)
        assert len(tracks) == 2 and all(t["codec_name"] == "pcm_s16le" for t in tracks)
        for i in range(2):
            assert audio_hash(source, i) == audio_hash(target, i), f"Audio track {i} changed"
        silent = d / "silent.mkv"
        silent_report = audit(source, silent, "--preset", "max-privacy")
        assert silent_report == dict(opaque, audio_policy="drop", metadata_policy="drop", output_audio_streams=0)
        assert not audio_streams(silent)
        override = d / "override.mkv"
        override_report = audit(source, override, "--preset", "max-privacy", "--audio", "copy")
        assert override_report == dict(opaque, metadata_policy="drop")
        assert len(audio_streams(override)) == 2
        assert all(audio_hash(source, i) == audio_hash(override, i) for i in range(2))
        cfg_audio = d / "drop.toml"
        cfg_audio.write_text('[output]\naudio="drop"\n')
        configured = d / "configured-audio.mkv"
        assert audit(source, configured, "--config", cfg_audio)["audio_policy"] == "drop"
        assert not audio_streams(configured)
        bad_container = d / "unsupported.webm"
        incompatible = call("file", source, bad_container, "--model", model,
                            "--codec", "vp9", "--quiet", ok=False)
        assert b"--audio drop" in incompatible.stderr and not bad_container.exists()
        call("file", source, bad_container, "--model", model, "--codec", "vp9",
             "--audio", "drop", "--quiet")
        assert not audio_streams(bad_container)
        before_silent = silent.read_bytes()
        call("file", source, silent, "--model", model, "--codec", "ffv1", "--audio", "drop",
             "--quiet", ok=False)
        assert silent.read_bytes() == before_silent
        invalid_audio = call("file", source, d / "invalid-mode.mkv", "--model", model,
                             "--audio", "mute", ok=False)
        assert b"audio must be copy or drop" in invalid_audio.stderr
        assert not (d / "invalid-mode.mkv").exists()
        raw = run(["ffmpeg", "-v", "error", "-i", target, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]).stdout
        assert len(raw) == 10 * 160 * 120 * 3 and not any(raw), "Failsafe leaked source pixels"
        # A real, unrelated detector hit must not release an absent explicit ID.
        # Use the static public-domain NASA fixture, not a local camera.
        portrait = pathlib.Path(__file__).resolve().parent / "fixtures" / "astronaut.png"
        portrait_clip = d / "portrait.mkv"
        run(["ffmpeg", "-v", "error", "-loop", "1", "-i", portrait, "-t", "1",
             "-r", "10", "-c:v", "ffv1", portrait_clip])
        def portrait_output(faces):
            path = d / f"portrait-{faces}.mkv"
            report = audit(portrait_clip, path, "--privacy-failsafe",
                           "--failsafe-mode", "last-known-region",
                           "--effect", "censor", "--faces", faces, "--detection-interval", "1")
            pixels = run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo",
                          "-pix_fmt", "bgr24", "-"]).stdout
            return pixels, report
        confirmed, regional = portrait_output("all")
        unavailable, missing = portrait_output("99")
        assert 0 < regional["regional_censor_frames"] < 10
        assert regional["full_frame_censor_frames"] == 0
        assert regional["failsafe_frames"] == regional["regional_censor_frames"]
        assert missing == dict(opaque, output_audio_streams=0), (
            "Missing selected ID did not disclose full-frame fail-safe"
        )
        assert any(confirmed), "Portrait fixture did not recover after face detection"
        assert len(unavailable) == len(confirmed) and not any(unavailable), (
            "Unrelated detections released raw pixels with an absent selected ID"
        )
        before = target.read_bytes()
        call("file", source, target, "--model", model, ok=False)
        assert before == target.read_bytes()
        call("file", source, source, "--overwrite", "--model", model, ok=False)
        call("file", source, "-o", d/"pipe.mkv", "--model", model, "--codec", "ffv1", "--privacy-failsafe", "--quiet")
        # Seekless stdin with a streaming-safe MKV source.
        call("file", "-", "-o", d/"stdin.mkv", "--model", model, "--codec", "ffv1", "--quiet", input=source.read_bytes())
        stream = call("file", source, "-o", "-", "--model", model, "--codec", "ffv1", "--privacy-failsafe", "--quiet").stdout
        (d/"stdout.mkv").write_bytes(stream)
        assert len(probe(d/"stdout.mkv")["streams"]) == 3
        # Variable timestamps are compared in seconds after container time-base rescaling.
        vfr = d/"vfr.mkv"
        run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=1", "-vf", "setpts='if(lt(N,5),N,5+(N-5)*2)/(10*TB)'", "-fps_mode", "vfr", "-c:v", "ffv1", vfr])
        call("file", vfr, d/"vfr-out.mkv", "--model", model, "--codec", "ffv1", "--quiet")
        def timestamps(path):
            r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames", "-show_entries", "frame=pts_time", "-of", "json", path])
            return [float(f["pts_time"]) for f in json.loads(r.stdout)["frames"]]
        assert timestamps(vfr) == timestamps(d/"vfr-out.mkv"), "VFR timestamps changed"
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        call("preview", "--input", source, "--model", model, "--limit-frames", "3", "--privacy-failsafe", "--filter-slot", "1=", "--filter-slot", "9=duotone", env=env)
        live = call("virtualcam", "--input", source, "--output", "-", "--model", model, "--limit-frames", "3", "--privacy-failsafe", "--quiet").stdout
        assert len(live) == 4 * 160 * 120 * 3 and not any(live), "Raw live failsafe or final black frame failed"
        # Stop a paced file replay while its capture thread waits for the next
        # frame. The tiny synthetic frames fit atomically in the pipe.
        slow = d / "slow.mkv"
        run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
             "color=c=red:s=32x32:r=1/6", "-frames:v", "3", "-c:v", "ffv1", slow])
        frame_bytes = 32 * 32 * 3
        with subprocess.Popen(
            [BIN, "virtualcam", "--input", str(slow), "--output", "-", "--model", model,
             "--privacy-failsafe=false", "--quiet"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as replay:
            try:
                assert select.select([replay.stdout], [], [], 9)[0], "Slow replay never emitted a frame"
                first = replay.stdout.read(frame_bytes)
                assert len(first) == frame_bytes and any(first), "Expected synthetic nonblack output"
                replay.terminate()
                try:
                    tail, err = replay.communicate(timeout=2)
                except subprocess.TimeoutExpired as e:
                    raise AssertionError("SIGTERM was delayed by the file replay frame interval") from e
                assert replay.returncode == 0, err.decode(errors="replace")
                assert len(tail) == frame_bytes and not any(tail), "No terminal black frame on SIGTERM"
            finally:
                if replay.poll() is None:
                    replay.kill()
                    replay.communicate()
        call("virtualcam", "--input", source, "--output", "/dev/does-not-exist", "--model", model, ok=False)
        call("benchmark", "--model", model, "--resolution", "160x120", "--frames", "5")
        # FFV1 v3 has slice CRCs. Corrupt a later video packet without touching
        # the container or any previous packet, so earlier valid frames exist.
        checksummed = d / "checksummed.mkv"
        run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=1",
             "-c:v", "ffv1", "-level", "3", "-slicecrc", "1", checksummed])
        packets = json.loads(run(["ffprobe", "-v", "error", "-show_packets",
                                  "-select_streams", "v:0", "-of", "json", checksummed]).stdout)["packets"]
        packet = packets[6]
        start = int(packet["pos"]) + int(packet["size"]) // 2
        data = bytearray(checksummed.read_bytes())
        for offset in range(start, start + 8):
            data[offset] ^= 0xFF
        corrupt = d / "corrupt.mkv"
        corrupt.write_bytes(data)
        corrupt_output = d / "corrupt-output.mkv"
        opts = ["--model", model, "--codec", "ffv1", "--privacy-failsafe", "--quiet"]
        failed_audit = call("file", corrupt, corrupt_output, "--privacy-audit", *opts, ok=False)
        assert not failed_audit.stdout, "Failed export produced a success audit"
        assert not corrupt_output.exists(), "Damaged input published a partial file"
        corrupt_output.write_bytes(b"previous file")
        call("file", corrupt, corrupt_output, "--overwrite", *opts, ok=False)
        assert corrupt_output.read_bytes() == b"previous file", "Failed export replaced prior data"
        live_error = call("virtualcam", "--input", corrupt, "--output", "-", "--model", model,
                          "--privacy-failsafe=false", "--quiet", ok=False)
        frame_bytes = 160 * 120 * 3
        assert len(live_error.stdout) % frame_bytes == 0 and frame_bytes < len(live_error.stdout) <= 7 * frame_bytes
        assert any(live_error.stdout[:-frame_bytes]) and not any(live_error.stdout[-frame_bytes:]), (
            "Decoder failure did not end raw live output with a black frame"
        )
        bad = d/"bad.onnx"; bad.write_bytes(b"invalid")
        call("file", source, d/"bad.mkv", "--model", bad, ok=False)
        assert not (d/"bad.mkv").exists()
    else:
        print("Model-dependent integration skipped (set BLURCAM_TEST_MODEL); no network required.")
print(f"{checks} integration commands passed")
