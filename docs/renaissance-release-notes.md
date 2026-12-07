# BlurCam Renaissance release notes

**Unreleased.** These changes have been verified locally but are not a published
version.

## Audio: check which behavior you want

Ordinary file exports still copy compatible audio tracks unchanged. **The
`max-privacy` preset now drops all audio tracks** in file exports. To retain
audio intentionally with that preset, pass `--audio copy`. The explicit
`--audio drop` option also works without the preset, including when the source
audio cannot be copied into the selected output container. Copy mode still
fails rather than silently discarding incompatible audio.

```sh
blurcam file input.mkv private.mkv --preset max-privacy
blurcam file input.mkv with-audio.mkv --preset max-privacy --audio copy
blurcam file input.mkv video-only.mkv --audio drop
```

Copying audio preserves potentially identifying voices and sounds.

## Source container and audio tags

Ordinary exports default to `--metadata copy`. The `max-privacy` preset
now defaults to `--metadata drop`, which omits source container and copied
audio-stream tag dictionaries. Change the policy independently of audio
with `--metadata copy|drop` or `[output] metadata` in TOML. Container or
encoder-generated technical tags can remain; dropping source tags does not
scrub identifying information in the video or retained audio.

## Export audit: schema version 3

```sh
blurcam file input.mkv filtered.mkv --preset max-privacy --privacy-audit > audit.json
```

This opt-in report is printed to stdout only after a successful file export.
Schema version 3 includes `metadata_policy`, `audio_policy` and
`output_audio_streams` alongside aggregate counts of processed frames, uncertain tracking and full-frame or regional
fail-safe actions. It also reports whether the fail-safe and debug overlay
were enabled. It does not contain media, paths, timestamps, coordinates or
track IDs. The flag cannot be combined with video output to stdout (`-o -`).
Report consumers that enforce an exact schema should update for version 3.

## File privacy and replay reliability

- If a numeric face target is missing with the fail-safe enabled, BlurCam
  censors the whole frame. Detections of unrelated faces no longer lift that
  fallback.
- Detected decode corruption aborts export. A failed export does not replace
  an existing destination. In tested raw replay, decoder failure ended with
  a black frame.
- Stopping slow paced file replay no longer waits out the next frame interval.
  In the tested SIGTERM case, it exited within two seconds after a terminal
  black frame.

## Verification and limits

The offline Nix build passed both test suites. The isolated CLI suite passed
88 checks, including two synthetic audio tracks: drop mode produced no audio,
and copy mode preserved each track's packet hash. File replay, corruption,
atomic output and audit checks used synthetic inputs or an existing public
fixture. No physical camera, live loopback device or GPU was tested in these
checks.

A later synthetic-only file test independently probed source tags, audio,
and frames. It verified ordinary tag retention, the `max-privacy` defaults,
and an audio-copy/tag-drop export whose audio packet hash matched the input.
That check opened no camera, playback device or live desktop session.

Audit counts describe pipeline decisions, not proof of anonymity. A face the
detector misses can remain visible, and some damaged files look like clean EOF.
Review both video and retained audio before sharing sensitive media.

For fixed areas in offline files, repeat `--redact-region X,Y,WIDTH,HEIGHT`
(up to 32 rectangles). Coordinates are zero-based decoded pixels starting
from the upright top left after supported rotation and before player scaling. Rectangles are
painted opaque black on every frame, after face effects and debug overlays.
They add to rather than replace face tracking and its fail-safe. A rectangle
outside a decoded frame cancels the whole export without replacing a prior
output, even with `--overwrite`. Streaming output is refused with this option.

```sh
blurcam file input.mkv output.mkv --codec ffv1 --audio drop --metadata drop \
  --redact-region 40,24,200,72 --redact-region 610,12,100,40
```

Use FFV1 in MKV when you want to avoid lossy coding near the black edges.
Fixed rectangles don't follow movement, cannot catch content outside their
bounds, and don't remove audio or metadata unless you choose those policies.
Review the result before sharing.

File decoding now handles standard fixed quarter-turn display matrices
before detection, tracking and fixed masks. The OpenCV transform matched
FFmpeg autorotation on generated pixels in both directions and at 180°.
The exact full package and media-path tests require the locked FFmpeg
and SDL development closure.

In the widget's **Video file** tab, enter fixed rectangles separated by
semicolons and choose **Preview command** to inspect the exact arguments
without opening the video, checking its bounds, or starting an export.
Widget file exports now omit original audio and source tags by default.
The two **Keep** checkboxes opt back in separately; the CLI's ordinary
defaults are unchanged. File export remains a separate button.

The optional native **BlurCam** iNiR custom widget is supplied in
`share/blurcam/quickshell/inir/` alongside the unchanged standalone entry
point. To opt in, put the packaged directory's contents in a custom-widget
folder called `blurcam` under `$XDG_CONFIG_HOME/inir/widgets/` (normally
`~/.config/inir/widgets/`), then reload custom widgets in iNiR and select
the BlurCam face. Do not replace an existing folder without reviewing it.
The widget does not install itself or modify iNiR; use the matching BlurCam
package on PATH (or set `BLURCAM_BIN`).

Its native action only builds a JSON argument list for a new FFV1/MKV file
with fixed black rectangles, full-frame face fail-safe, no overwrite, and
audio/source tags dropped. The preview does not inspect those paths or start
an export. **Check local CLI** separately runs only `blurcam effects --names`;
a response verifies neither the model nor the requested media or option
support. Opening the window does not run even this check. Escape or Close
clears the entered paths and preview.

A SIGINT or SIGTERM observed during final file encoding, trailer writing,
or disk sync now cancels the export before the atomic publish step. The
staged file is removed, an existing destination is left alone, and no
successful privacy audit is printed. Once publication starts, an arriving
signal may be too late to stop it. Streamed bytes already sent to stdout
cannot be withdrawn, and a hard kill such as SIGKILL cannot run cleanup.

File exports and paced file replay are limited to standalone MP4-family,
Matroska and WebM containers, detected by contents. They refuse playlists
and disable external MP4 track references so a local manifest cannot import
other footage or audio. Other source containers require explicit conversion
first. Camera mode is unchanged.

With the privacy fail-safe enabled, a detector/tracker exception or detector
capacity overflow now forces a full-frame blackout even when regional
fallback is selected. Coverage remains full until two clean detections
reconfirm tracking; recovery checks every frame during this interval.
Full-frame censorship also suppresses debug labels so stale face positions
and tracking IDs are not burned into a blackout frame. Ordinary regional
fallback for observed track loss is unchanged and is not an anonymity guarantee.

Audio-copy exports now abort if the demuxer flags a corrupt audio packet
on a retained track. A file export publishes nothing, preserves any
existing destination, and emits no successful privacy audit. Choose
`--audio drop` to omit audio on a video whose picture remains decodable.
This does not decode or certify copied audio when FFmpeg reports no damage.

The tracker now skips grayscale preparation while there are no tracks to
predict and initializes it on the next detection. This is most relevant to
no-face/full-black file processing: detection cadence and censoring policy
are unchanged. To measure the real CPU file path with generated 720p frames:

```sh
python3 scripts/benchmark_file_privacy.py --binary ./build/blurcam \
  --model /path/to/local/pinned-yunet.onnx --frames 60 --trials 3 --roi-microbench
```

File throughput includes software decode, real detector calls, full-frame
censoring and FFV1 encode; each output is independently checked. The selected
effect is bypassed during those blackouts. The optional ROI measurements are
the separate built-in synthetic effect/flow microbenchmark, not camera or
file throughput. Add `--baseline /path/to/older/blurcam` for interleaved trials.

File export now keeps creation, publication and cleanup anchored to the
opened destination directory. If the directory path is redirected or the
staged name no longer identifies the writer's file at publication, export
is refused rather than falsely reporting success for unrelated bytes.
Use a stable output directory; this does not defend against every
concurrent write by a process with the same account privileges.
