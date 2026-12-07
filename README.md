# BlurCam

**Blur, pixelate, distort, and anonymize faces locally.**

A native C++20 Linux CLI with YuNet face detection, optical-flow tracking, local effects,
FFmpeg file processing, SDL previews, and v4l2loopback virtual output. No accounts,
cloud inference, camera uploads, telemetry, or Python runtime in the video pipeline.

**Version 0.2.0.** See [validation](docs/VALIDATION.md) for measured results
and hardware checks. Face detection is fallible. Blur and pixelation do not guarantee
anonymity. For sensitive use, prefer `--preset max-privacy`, review the entire output,
and use box masks. Never assume a missed face has been hidden.

![Two tracked public-domain sample faces with glitch effects](docs/demo.gif)

NASA public-domain sample; animated demo generated locally. No user footage.

## Install

Nix/NixOS (flake pins dependencies; does not modify your system):

```sh
nix run github:r3dg0d/blurcam -- --help
nix profile install github:r3dg0d/blurcam
blurcam models install
```

From a checkout:

```sh
nix build
./result/bin/blurcam models install
nix develop
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure
```

Generic Linux requires CMake ≥3.24, C++20, OpenCV ≥4.8 (DNN, video, objdetect,
imgcodecs), FFmpeg ≥6 development libraries, CLI11 ≥2.4, toml++ ≥3.3,
SDL2, libcurl and OpenSSL. Python ≥3.11 and FFmpeg executables are needed only for tests.
Once those development packages are installed:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build -j
cmake --install build --prefix "$HOME/.local"
blurcam models install
```

See [NixOS configuration](docs/NIXOS.md) for loopback, NVIDIA and Home Manager.

### Quickshell desktop UI

Install Quickshell 0.3.2 and put `blurcam` on your `PATH`. From a checkout, run:

```sh
qs -p ui/shell.qml
```

Set `BLURCAM_BIN` to an absolute executable path to use a local build, for example
`BLURCAM_BIN="$PWD/build/blurcam" qs -p ui/shell.qml`. The installed UI lives at
`share/blurcam/quickshell/shell.qml` under the installation prefix. For a Nix build,
use `BLURCAM_BIN="$PWD/result/bin/blurcam" qs -p result/share/blurcam/quickshell/shell.qml`.

Use **Install face model** on first launch. **Camera preview** opens a separate SDL
window, **Virtual camera** publishes to an existing v4l2loopback device, and
**Video file** exports to MP4, MKV or WebM. The UI starts with full-frame fail-safe
enabled. **Stop** requests a graceful shutdown and cancels an in-progress export.

Assign filters to slots **1–9** using the dropdown beside each number. Use the
numbered button or key to select a filter before starting a job. In the SDL
preview, press **1–9** to switch filters while it runs. Slots 6–9 start unassigned,
and assignments are saved across launches.

## Use

```sh
blurcam file video.mp4 -o private.mp4 --effect blur
blurcam file video.mp4 private.mkv --effect pixelate --pixel-size 24
blurcam file video.mp4 cyber.mp4 --effect glitch --preset chaos --seed 42
blurcam file video.mp4 safe.mp4 --preset max-privacy
blurcam preview --preset privacy
blurcam webcam --device /dev/video0 --effect blur
blurcam virtualcam --device /dev/video0 --output /dev/video10 --preset max-privacy
blurcam devices
blurcam effects glitch
blurcam info
```

These are supported command forms. File, preview replay, live raw output and real loopback
were exercised with public sample/synthetic footage; see validation for hardware checks.
Normal commands never download anything. Install the 232,589-byte MIT YuNet model explicitly
once; SHA-256 is checked both on installation and on every detector startup.
Nix builds fetch the same checksum-pinned model as a test-only input; it is not bundled
with the installed package. Models live under `$XDG_DATA_HOME/blurcam/models` (default `~/.local/share/blurcam/models`).
`--model PATH` accepts the same pinned model, not arbitrary ONNX graphs.

### File output, audio and pipes

MP4, MKV and WebM use native FFmpeg decoding, encoding and muxing. File mode and
paced file replay accept standalone MP4-family or Matroska/WebM containers.
They refuse playlists and manifests (even with a video extension) and do not
follow external MP4-family track references. Original video frame
PTS/durations are retained, including variable-rate input. Ordinary exports
default to `--audio copy`: audio packets are copied unchanged, so
voices and other identifying sounds are not anonymized. With `--audio drop` the output
contains no audio streams. This also allows export when the source audio codec is
incompatible with the selected container. Copy mode fails rather than silently discarding incompatible audio or forwarding
an audio packet the demuxer marked corrupt. File destinations are not published
on such a failure; bytes already written to stdout cannot be withdrawn. Use `[output] audio = "drop"` in TOML to opt out by default.

`--metadata drop` prevents copying source container tags and copied audio-stream tags.
Ordinary exports still default to `--metadata copy`; set `[output] metadata = "drop"` in
TOML to opt out. `--preset max-privacy` defaults to dropping audio and source tags.
Both policies can be overridden independently by command-line options or a
higher-precedence profile. Muxer-generated technical tags can remain, and dropping tags
does not scrub identifying content in pixels or retained audio. Neither policy affects
live raw-video output. Subtitles, chapters and attachments are not retained.
Colors are converted to 8-bit BGR/YUV. HDR, high-bit-depth and color metadata
preservation are unavailable. Standard display matrices for 90°, 180° and
270° are baked into the pixels before detection and masking. Quarter-turns
swap the decoded dimensions and invert a known sample aspect ratio. Manual
masks are measured in upright pixels from the upper left, before player
scaling. Normalize other transforms to pixels before importing. Mirrored,
scaled, translated or changing display matrices cause the export to stop.

`--codec auto` uses software H.264, or VP9 for WebM. Other choices: `h265`, `av1`, `ffv1`
(lossless YUV444 MKV), `h264_nvenc`, `hevc_nvenc`, `av1_nvenc`. 4:2:0 encoding requires
even dimensions; FFV1 permits odd dimensions. Outputs are created privately in the same
folder and committed atomically only after successful finalization. Existing paths are
not overwritten unless `--overwrite` is explicit. Input and output must differ.

```sh
cat input.mkv | blurcam file - -o private.mkv --preset max-privacy
blurcam file input.mp4 -o - --preset max-privacy > private.mkv
```

Stdout file output is streaming MKV. Stdin accepts these same containers when
they can be demuxed without seeking (for example MKV or suitable MP4); some
MP4 files need seeking. Live `--output -` is **raw
BGR24**, with no header/audio, using the actual input dimensions; stderr carries logs.

```sh
blurcam webcam --no-preview --output - --width 1280 --height 720 --preset privacy |
  ffmpeg -f rawvideo -pixel_format bgr24 -video_size 1280x720 -framerate 30 -i - out.mkv
```

### Effects

`blur`, `pixelate`, `glitch` / `rgb-glitch`, `rgbshift`, `scanlines`, `vhs`, `censor`,
`invert`, `thermal`, `posterize`, `neon`, `grayscale`, `sepia`, `duotone`,
`threshold`, `emboss`, `mirror`, and RGBA `overlay`. Run `blurcam effects` for
descriptions or `blurcam effects --names` for a plain list.

```sh
blurcam preview --effect pixelate,rgbshift,scanlines --pixel-size 24
blurcam preview --effect pixelate --effect rgbshift --effect scanlines
blurcam preview --effect overlay --image mask.png
blurcam preview --effect blur --blur-radius 61 --blur-type gaussian
```

Stacks run in order. Blur radius is kernel width in pixels, rounded to odd; box blur
is also available. Pixel size is a block width in pixels. Glitch combines pixelation,
channel offsets, horizontal slices, corruption blocks and scanlines, with a deterministic
seed. Decorative effects and transparent overlays can retain recognizable features. `privacy` selects coarse pixelation
plus fail-safe; `max-privacy` selects opaque face censoring plus fail-safe. Other presets:
`anonymous`, `cyberpunk`, `glitch`, `VHS`, `subtle`, `medium`, `chaos`.

### Tracking and fail-safe

All faces are processed by default. `--faces largest` or a numeric stable tracking ID
selects a subset; those options intentionally leave other people visible. IDs are session
local and can change after occlusion. With fail-safe enabled, a numeric target
without usable coverage blacks out the entire frame, even when another face is
tracked or a regional fail-safe is configured. Recovery requires two successful
detection confirmations of the requested ID. `--max-faces 32` caps detections; overflow triggers
fail-safe when enabled. Five YuNet landmarks are available internally but are not a face
segmentation mask. `--mask box` is the conservative default; ellipses leave box corners
visible. `face` and `head` masks are deliberately rejected.

```sh
blurcam file input.mp4 private.mp4 --privacy-failsafe --padding 0.4 \
  --detection-interval 3 --confidence 0.8 --tracking-smoothing 0.45
```

Forward/backward Lucas–Kanade flow tracks texture between detections, with IoU association
and exponential box smoothing. Coverage includes raw detections and prior/predicted boxes,
so smoothing cannot move coverage away from a fresh detection. Detection refreshes
periodically and immediately on flow loss. Translation is tracked; scale/rotation updates
come from detection. Multiple overlapping faces can exchange IDs.

Fail-safe uses **opaque black**, independently of the selected effect/mask. Startup,
no detections, low-confidence tracks, detector exceptions, tracking loss, overflow and
resolution changes trigger protection. Two successful detection confirmations are required
for recovery. Stderr announces state changes and the preview title always shows uncertainty.
Normal file pixels are not annotated unless `--debug` is explicit.

`--failsafe-mode full-frame` is the default. `upper-body` censors the top 75% of the
frame and the padded known face region. `last-known-region` retains the padded
union of known face areas through recovery. `expanded-face` expands that region.
When there is no known box, every mode falls back to the whole frame. **These regional
modes are weaker and can expose faces elsewhere.** Even full-frame mode cannot protect
a face the detector never notices while another face remains confidently tracked. New
faces can enter between detection refreshes; use interval 1 for the most conservative
screening. No detector can establish that a frame contains no missed faces.

Ctrl+C discards incomplete file outputs. Live shutdown sends a final black frame before
closing loopback output, when writable. Abrupt power loss/process kill is outside this
cleanup guarantee; configure loopback timeout for sensitive use.

### Optional file export privacy summary

```sh
blurcam file input.mkv filtered.mkv --preset max-privacy --privacy-audit > audit.json
```

After the video is successfully finalized, `--privacy-audit` emits one JSON
record on stdout. It contains aggregate processed, uncertain and fail-safe
frame counts, including full-frame versus regional censoring, and flags for
whether the fail-safe and debug overlay were enabled. Version 3 includes the
audio and source-tag policies and the number of audio streams in the export. It includes no input
or output paths, frames, detections, timestamps, coordinates or track IDs.
Counters describe the action taken before any optional debug annotation.
If fail-safe is disabled, uncertain frames can still be counted but no
fail-safe action is recorded.

This report is not a privacy certification. Missed faces are not counted as
misses, and copied audio is not anonymized. Review the rendered video before
sharing it. The flag is incompatible with `-o -` because both would use stdout.
Failed exports do not emit a successful audit record.

### Preview, latency and OBS

Preview uses SDL2 with Wayland/X11 support. `--input sample.mp4` replays a file at its
nominal rate without touching a physical camera. Keys:

| Key | Action |
| --- | --- |
| q / Escape | Quit |
| 1–9 | Select a filter slot |
| [ / ] | Decrease / increase blur and pixel strength |
| f | Toggle measured FPS in window title |
| d / t | Toggle debug boxes/IDs (also affects simultaneous outputs) |

Slots 1–5 default to blur, pixelate, glitch, censor, and VHS. Assign a slot for
the session with `blurcam preview --filter-slot 9=duotone`. Repeat
`--filter-slot` to set multiple slots, or use `--filter-slot 1=` to clear one.

Capture runs in a separate thread with a single replaceable latest-frame slot. It drops
stale frames instead of growing a queue. Tracking/inference/effects run synchronously in
the processing thread. File processing retains every decoded frame. Camera disconnects
stop with an error and a black final frame; automatic reconnect is not implemented.

OBS: start `blurcam virtualcam --preset max-privacy`, then add **Video Capture Device
(V4L2)** for the loopback device, select the actual resolution and disable buffering
where supported. Start BlurCam before selecting the camera in a browser/Discord because
exclusive-capability loopbacks become capture devices only while a producer is connected.
No OBS plugin is required. PipeWire-native virtual sources and portal screen capture are
future work; v4l2loopback does not require X11 screen capture on Wayland.

### GPU

OpenCV DNN selects CUDA when the library exposes a CUDA target; explicit `--backend cuda`
errors if unavailable. `auto` uses CPU otherwise and retries on CPU if CUDA inference
fails. The default Nix package is CPU inference. Native **NVENC encoding was tested** on
an RTX 4090. Inference CUDA requires a CUDA/cuDNN-enabled OpenCV build and is not validated
in the default package. Tracking, effects and decoding are CPU. This is not a zero-copy
NVDEC→CUDA→NVENC pipeline.

```sh
blurcam file input.mp4 gpu.mp4 --codec h264_nvenc --verbose
```

On NixOS the driver libraries may need:
`LD_LIBRARY_PATH=/run/opengl-driver/lib blurcam file ... --codec h264_nvenc`.
`--backend` selects inference; `--device` selects the camera and avoids an ambiguous flag.
NVENC is explicit so `auto` does not unexpectedly select an unavailable/proprietary encoder.

### Configuration

Precedence: defaults → global TOML → built-in `--preset` → user `--profile` → CLI.
Global config: `$XDG_CONFIG_HOME/blurcam/config.toml` (default `~/.config/blurcam/config.toml`).
`--config PATH` selects another file. `--save-config PATH` writes effective settings using
exclusive creation. A saved TOML file can be reused as a preset via `--config PATH`.
`--no-privacy-failsafe` explicitly disables a config/preset flag.

```toml
[camera]
width = 1280
height = 720
fps = 30
[detection]
confidence = 0.8
interval = 3
size = 640
max_faces = 32
[tracking]
padding = 0.4
smoothing = 0.45
privacy_failsafe = true
failsafe_mode = "full-frame"
[effects]
stack = ["pixelate"]
pixel_size = 28
mask = "box"
[compute]
backend = "auto"
threads = 2
[output]
codec = "auto"
[profiles.censor.effects]
stack = ["censor"]
```

### Benchmarks and tests

```sh
blurcam benchmark --resolution 1920x1080 --fps 60 --frames 120 --effect pixelate
BLURCAM_TEST_MODEL="$HOME/.local/share/blurcam/models/yunet-2023mar.onnx" \
  ctest --test-dir build --output-on-failure
python3 scripts/benchmark.py --binary build/blurcam --output benchmarks
```

Benchmark JSON separates detector per-call and amortized timing, tracker, ROI-mask geometry,
effects, total mean/p95 and throughput. It uses synthetic texture and one ground-truth
tracker/effect region. It is a processing microbenchmark, not real camera latency or
real-world detection accuracy. Capture/drop/encoder/latency fields are null when unmeasured.
Live mode logs actual capture count, queue drops and final capture-to-output time.
Results and reproduction details: [performance](docs/VALIDATION.md).

Tests cover deterministic effects, unchanged pixels outside the ROI, masks, padding,
tracking translation/IDs, detector loss/errors, occlusion, low confidence, overflow,
resolution changes, config precedence, argument errors, atomic output, audio packet
identity, frame count, constant/variable timestamps, stdin/stdout, SDL dummy preview,
and raw live fail-safe. Optional model tests use a documented public-domain NASA fixture.
See [architecture](docs/ARCHITECTURE.md), [contributing](CONTRIBUTING.md), and
[security](SECURITY.md). `blurcam completions bash|zsh|fish` emits basic completions;
packages install these and `man blurcam`.

## Troubleshooting

* Model missing: run `blurcam models install`; verify TLS/network access only for this step.
* No camera: run `blurcam devices`; check device permissions, video group, and other producers.
* No virtual camera: configure v4l2loopback as documented; BlurCam never loads kernel modules.
* Backend CUDA unavailable: your OpenCV has no usable CUDA DNN target; use CPU or rebuild it.
* NVENC failure: check `nvidia-smi`, FFmpeg encoder availability and driver library paths.
* Preview cannot open: check the Wayland/X11 session and SDL video backend; headless file
  processing needs no display.
* Audio incompatible: choose MKV, transcode first, or explicitly use `--audio drop`.
* Face missed: review output, increase detector size/padding, lower confidence if appropriate,
  detect more often, and use opaque censoring/full-frame fail-safe. Accuracy depends on
  face scale, pose, motion, lighting and occlusion; there is no privacy guarantee.

## License

BlurCam source: MIT. YuNet model: MIT, separately installed; upstream notice in
[docs/YUNET-LICENSE](docs/YUNET-LICENSE). Dependency licenses and GPL-enabled FFmpeg
binary distribution considerations are recorded in [dependencies](docs/DEPENDENCIES.md).
