# Tests

Battle Sight has two test sets. Both use `pytest`. Neither needs a camera.

| Set | Marker | Command | Input | Checks |
|---|---|---|---|---|
| Unit tests | none | `uv run pytest` | Synthetic boards made in code | Each function and the CLI give the correct result. |
| Photo tests | `photos` | `uv run pytest -m photos` | Real photos in `tests/images` | The pipeline result on each photo agrees with a reviewed expected result. |

To run all tests:

```
uv run pytest -m ""
```

`pyproject.toml` sets `addopts = "-m 'not photos' -n auto --dist loadgroup"`.
Thus `uv run pytest` runs only the unit tests, on all cores (pytest-xdist).
A `-m` option on the command line replaces the marker default. Use `-n 0`
for one process: one test, a small file, `-x`, `--pdb` or `-s`.

### Categories

Each unit test file has one category marker. `CATEGORIES` in
`tests/conftest.py` sets it from the file name. A test file that is not in
`CATEGORIES` stops the collection with an error, so add each new file there.

| Marker | Files | Serial time |
|---|---|---|
| `core` | calib, camera, config, measure, moves, score, scrcpy, shoot, terrain, walls | about 1 s |
| `vision` | bases, bench, ident, ident_bench, pipeline, rectify | about 25 s |
| `live` | live | about 20 s |
| `ui` | ui | about 30 s |

CLAUDE.md "Which tests to run" says which categories to run for a change.

### Speed

- `named` (`tests/test_live.py`): the gallery of three operatives is enrolled
  once per test process (`named_template`) and copied into the `tmp_path` of
  each test.
- `find_circles_memo` (`tests/conftest.py`): each result of
  `circles.find_circles` is kept for the test process, with the image,
  parameters, region and foreground as the key. A repeated call gives a copy.
  Set `BATTLESIGHT_TEST_NO_MEMO=1` to compute each call.
- The photo tests stay on one xdist worker (`xdist_group("photos")`), so
  the `results` fixture runs the pipeline once per photo. The benchmark
  tables go to the main process in the test reports.

## Unit tests

| File | Tests |
|---|---|
| `tests/test_bases.py` | Circle fit on synthetic boards: each base size (centre within 0.5 mm, right class), neighbour sizes 25, 28, 32, a model over 40 % of the rim, a rim hidden too much (no result), touching bases, a base against a wall, light tokens and other sizes rejected, printed grid gives no bases, region limit. Reference mode: a static dark print is removed, noise is not foreground. Pipeline stage in single-frame and reference mode, no bases, bad reference, `image-pipeline --reference`, the `[bases]` config table. Known sizes (roster): other sizes dropped, 32 and 40 mm told apart, a rim visible on 45 % found only with a reference and a roster, `set_roster(None)`. |
| `tests/test_bench.py` | Bases benchmark: one-to-one global greedy match (with the case where a per-truth match differs), tolerance, unknown size, decoy and `inside_base` categories. Metrics for a hand-made case, a negative photo, no detections, `done_ok`. Each baseline rule, a new photo, a better run. Ground truth schema 1 and 2, bad `rim` and `kind`. `tools/bench_bases.py` end to end on two synthetic photos (one with a reference): `bench.json`, `--mode`, `--set`, `--sweep`, `--write-baseline` and `--baseline`, exit codes, debug images. Click tool logic: fit of a known circle, class keys, hidden rim, estimate, save and load, undo, delete. |
| `tests/test_ident_bench.py` | Identification benchmark with the colour-histogram embedder: losses split by cause, same result as the done test, metrics, each baseline rule, a gain on one photo that must not hide a loss on another, gallery fingerprint (content counts, cache and `team.toml` wounds do not), copies of a test photo (found, also 1 mm off; hidden photos give no score; the run counts them and leaves them out). `tools/bench_ident.py` end to end: report, `--write-baseline` and `--baseline`, a baseline of another gallery, bad input. |
| `tests/test_camera.py` | Camera source parsing: device index, stream URL, file path. The stream reader keeps only the newest frame, waits for a new frame, and stops at the end of the stream. Camera settings file: defaults without a file, save and load for a device and a stream, `--source` overrides the saved source, `list_cameras.py` keeps the lens when it saves a new source. No camera or network needed. |
| `tests/test_config.py` | Load of `data/settings.toml` with a terrain type file. Rejection of bad tag ids and bad grid sections. Grid lines for Tomb World sections and for a Volkus 1 in pitch. |
| `tests/test_ident.py` | Operative identity with the colour-histogram embedder (no model download): crop size, grey mask, rotation. One-to-one assignment (second choice, size limit, unknown). Gallery: `team.toml`, add, embedding cache reused, remove, two teams, leave-one-out. `ident` stage on synthetic boards with painted models, moved and turned between enrollment and game; no gallery, empty gallery. Fix logic (`LabelSession`: pick, menu order, a name moves, accept all, undo, remove a false base with its photos), done-test scoring, `[ident]` config, `enroll --images`, maximum wounds (`team.toml` read and write, bad values, `ensure_operative` sets and replaces, `enroll --wounds` saved at the start), enroll `e` key (reference saved and used, no board writes nothing), enroll `Esc` (leaves the base choice, then quits), enroll live view (top-down, held while two cards are covered), enroll `l` key (locate: a click finds the base, a miss keeps it on, `Esc` stops it), background crops (`bg/` folder not a photo, removed with the photo, cut only with a reference, banner without a reference), mask (keeps base and body, greys board and tokens, cuts a touching neighbour, refuses a wrong background, off by default, masked views and cache, `can_mask`, board colour ignored, stage report), `image-pipeline --team`, `gallery`. |
| `tests/test_live.py` | Game core of the live app (`LiveSession`) on synthetic boards. Action list: unique ids and keys, a handler for each core action. State dict: JSON-safe, in live, snapshot, selected base and camera down. View and grid actions. Adjusted perspective stays with one or two tags covered, stops with three covered or a moved board. Terrain map: terrain type and layout actions, overlay on and off, drop zones and terrain keys off at start and on their own toggles, bad map file and unknown type give a notice. View radio buttons: one checked, Snapshot with no snapshot stops the video on the current frame, Esc leaves the minimap. Minimap: off at the start, needs a layout, no camera image in it, shows with the camera down, keeps the layout with "Layout" off, full disc in the team colour, name in the middle of the base, clicks, off with no layout, the snapshot scale comes back. Bases snapshot, failed snapshot, no gallery. Name fix: click at the base position from the state (also with a scaled image), set a name, undo, accept all. "Accept ID" (only the selected base) and "Reject all" (bases with a suggested name or no name go, the accepted base stays selected). Remove a false base (`base.remove`), with and without names. Locate terrain (`light.locate_at`): with no layout (click far from the piece centre, a piece of its own, select, "Remove ID"), with a layout (pose of the layout item), the board under the pointer while it waits (largest piece size), identify terrain here from a selected card symbol (the found piece is selected, its image is the crop), a piece of another key covers the card symbol (not drawn, not clicked, no cover), and with no piece there, no piece there (notice), two files with the same outline (no clear result, notice and text on standard output), `Esc`, no piece file. Add a missed base (`base.add`): before `space` (empty snapshot, add two operatives), after `b` (bases unknown), from the live video (a new snapshot with the named bases), a moved operative (proposed row, the old base goes when it is named), a click with no base waits, a click near a removed base adds it with a name list, a click on a known base adds nothing, `Esc` stops it, the board under the pointer is the crop while it waits. Left click on another base selects it, right click on another base sets the target. Reference take and clear, bad frame, saved frame. `v` over a snapshot. `ImageSource` and `--image-source` options. Model preload (fake slow embedder): progress, `snapshot.name` and `base.add` off and refused while it loads, a failed load is a notice, no thread for a loaded model, one embedder per model name. Progress of long actions: steps of "Identify all operatives" (with and without the gallery load), `b`, the "Locate operative" click, "Identify all terrain", "Locate terrain"; busy and progress at the start, none at the end. Game state: wounds start at the maximum, `-` / `+` / set stay in 0 .. maximum, roster and base state, kept by a new snapshot, warning without a maximum, no wounds without a named base; hatchway open and close, open drawn differently, a layout load closes all. Selected opening: 1 in and 2 in lines, bases within 2 in get a yellow rim. Control marks: off at the start, a melee sign only between two teams, objective arrows only with a layout, arrow heads to the objective centre or in an X around the base. |
| `tests/test_state.py` | Saved game state (`live` category). Guard: each `LiveSession` attribute is in `state.SAVED` or `state.NOT_SAVED`, each `Score` field is saved or derived. Save state action (3 files), restore gives the same state (layout, openings, wounds, scores, turn, names, reference, removed base), bad saves give a notice, auto-save (written after an action, same folder all run, new folder per run, not for `board.hover`, frame not rewritten, a problem is a notice, off), `--state` through `main`. |
| `tests/test_ui.py` | The PySide6 window, offscreen (`QT_QPA_PLATFORM=offscreen`), with a fake camera. Status text for each state and drift value. Click mapping of the video widget. A key and a menu item for each action, name popup (right click: choose, close, empty place), ring key and second base in the status bar of each layout, commands dropped while busy, clicks after a resize, a bad command, camera down, quit. `--image-source` through `main`: all stages, saved reference not used, `--reference` loaded. `MapPicker` fills from the state and sends only a user choice. Layout contract for each layout in `LAYOUTS`: `build`, `on_state` for each recorded state (before the first frame, live, busy, loading model, camera down, each drift value, snapshot, base selected, ring, target, base selected without names), no focus on controls and lists, a layout error keeps the frame flow, no import of `pipeline`, `ident`, `calib` or `camera`. `panel` controls. `inspector` pages, crop, ring buttons, distance, name list, operative rows, debug toggle. `rosters` (default): mode badge (text, colour and sign for live, snapshot and minimap), team lists (eye / percent / `?` in front of the name, team colour, selected row background, row click selects also an operative without a base, team choice, "Add operative" chooser and "Cancel", "Remove operative"), score counter (skulls, Tac Op, Primary bonus, CP, total), Commands visibility, inspector for an operative (title, crop, wounds control: buttons, typed value, warning without a maximum; ring slider, "Change ID" list, "Remove ID" shown only for an operative and drops the base, "Locate operative" and "Locate terrain" instruction page with the pointer crop, open name list hides wounds, ring and distance, "Cancel" closes it) and for an opening (state, Open / Close button) and a light terrain piece (identified: image and "Remove ID"; card symbol: "Identify terrain here", no disabled button), `x/y` wounds in the team list, debug values in the status bar, progress view at the right end of the status bar (text, steps, naming commands off while the model loads, hidden at the end; the steps of "Identify all operatives" from the worker). Scores as percentages. Layout change: `l` key, menu, the session keeps the layout name, unknown layout, the worker and the selected base stay. |
| `tests/test_measure.py` | Board geometry of priority 5: ring radius, rim-to-rim gap and its end points, base hit test, melee pairs and objective contacts (1 in, edge to edge). Health bar of the game state: length in proportion to the maximum wounds, fill in proportion to the current wounds. |
| `tests/test_walls.py` | Measurement around walls: no obstacle gives the straight rim gap, the path goes around a wall end (hand-computed length), same length in both directions, a line along a wall face or through a corner is clear, closed hatchway blocks and open hatchway is a gap, closed room has no path, range without obstacles is the ring, range stops at a wall and bends around its end, range edge is at the range from the rim, pillar in the range is a hole, no leak behind a long wall next to the base, cut at the board edge, a pillar on an outer grid line blocks as far as the board edge (path and range). |
| `tests/test_moves.py` | Movement of a base: open floor costs the length rounded up (one straight increment), the budget limits the reach and the outline is the ring, the base goes around a wall with its full width, a hole in a wall must be as wide as the base, an open hatchway lets each base through for 1 in more (straight, slanted and bent routes, no stop over the wall), an enemy base blocks, a base that touches a wall can move away, the base stays on the board, a point on the covered area goes to the nearest centre in reach, the base goes through a friend but cannot stop on it (hole in the area), no stop on an open hatchway or breach point, avoid keeps the rim 1 in from the enemy rim (area and route) and does not lock a base that starts in melee. |
| `tests/test_shoot.py` | Targeting lines: tangent points, a wall between obscures, a wall near the target gives cover, a wall near the shooter does not obscure, 1 mm line width, 1 in zone. Light terrain: cover in the target zone and never obscured, beside or behind the lines gives nothing, the outline counts and not its bounding box, 0.5 mm line reach, heavy and light together (`cover_by`), no cover within 2 in of the shooter (pointer and shooter base). |
| `tests/test_lightfit.py` | Light terrain pose from the outline only, on a synthetic floor with noise, grid lines and a token: found at 4 poses with 4 different paints within 1 mm and 1 degree, the turn direction agrees with `Piece.at`, no piece or another piece is not confirmed (nominal pose), `origin_box` and the card rectangle limit position and angle, a piece partly under a base, an image at 1.4 px per mm, a dark blurred piece on the dark board, the click point (`hold_mm`) keeps the search on the clicked piece when a better match is next to it. |
| `tests/test_terrain.py` | Piece files: outline to the piece frame, map pose and found pose in `shapes`, folder of a map, write and load, each validation error. Helper of the skill `record-terrain` (`outline.py`): an outline in pixels of an underside photo gives the measured sizes, long side on x, mirror image; sizes that do not agree show in the scale ratio; first outline within 0.7 mm on a synthetic photo; the view image; the commands write the piece file and give exit 1 and 2. Open hatchway and breach point: a gap in the wall (floor at the centre), closed: filled. Terrain map files: the Layout 6 file loads with the right counts, grid point and `at_mm` to board mm, a zone on an outer grid line goes to the board edge, shape sizes (wall, pillar, hatchway, breach on a 1-grid and a 2-grid wall, wall end past the wall end, dashed 1 in circle of an objective), `opening_at` of an A wall with a middle pillar, wall key gives the opening kind and the middle pillar rule, key position above or right of the wall, each validation error, `list_maps` with a bad file, `draw_terrain` on a rendered board, `map` command exit codes 0, 1, 2. |
| `tests/test_terrain_types.py` | Type file over the settings file, last choice, unknown keys and bad `wall_keys`, the Gallowdark sizes on layout "Squad Games 1", WTC ITD (layout 1 loads, stub (length and thickness) and heavy terrain boxes, pillar split and top pipe lines, each validation error, the shape kinds that block a move, a shot or a measurement, the heavy rectangles and cover outlines of a session), `map` takes the type from the folder, `map` with a missing settings file, type change in `LiveSession` (config rebuild, second choice, saved state). |
| `tests/test_calib.py` | Tag corner geometry in mm. Tag detection (flat, perspective and blur, low pixel density, wrong tag ids). Board corner position. Drift monitor: reference lock, moved board, one moved tag, lost tag, `held` report with one or two tags out of view and the other tags still, new position saved after the board moved as one piece, `CARD MOVED` after one card moved. |
| `tests/test_pipeline.py` | Pipeline stages: a good board, a missing tag, skip of later stages after a failure, an error in a stage, an unknown stage name, `analyze(..., until=...)` (the live `b` key). The `image-pipeline` command: exit codes 0, 1, 2, the JSON report, the `--out` files. |
| `tests/test_rectify.py` | Board plane fit with an exact virtual camera: homography, camera position, board thickness correction, lens distortion. Top-down image of a rendered board: board edges, corner angles, printed grid lines, a board that slid over still cards, lens distortion removal. Stage report, failure on a bad fit, hint for swapped board width and height. Lens in the camera file: nominal lens and its focal length, calibrated lens at another scale, other aspect ratio. ChArUco lens calibration on virtual camera views, and the `calibrate` command (writes `[lens]`, keeps `[camera]`). |

The unit tests use `render_board` in `tests/conftest.py`. It makes a top-down
image of the board on the four tag cards, with an optional perspective,
pixel shift, and printed grid lines (`print_grid=True`). With `bases`, `walls`
and `discs` it also draws round bases (black rim, lighter top, optional
model over part of the rim), dark wall pieces, and flat tokens or prints.
It also gives a function from board mm to image pixels. The tests use this function as the
true position. `tomb_world_grid()` gives a test config with the Tomb World
board size and its 7 x 6 printed sections. Use this harness for new vision
unit tests. Do not use camera captures in unit tests.

`tests/test_rectify.py` also uses a virtual pinhole camera
(`cv2.projectPoints`). It projects the tag corners on the table and the
board points on the play surface. This gives exact true positions for the
thickness and distortion tests.

## Photo tests

The photo tests are in `tests/test_photos.py`. They use the board config in
`data/settings.toml`.

### Files

Each test photo has an expected file next to it, and optional files for the
bases stage:

```
tests/images/
  tomb-world-1.jpg
  tomb-world-1.expected.json   # reviewed report of `image --out`
  tomb-world-1.bases.json      # bases ground truth, optional
  tomb-world-1.empty.jpg       # empty-board reference, optional
  tomb-world-1.ident.json      # true operative names, optional
  tomb-world-1.light.json      # light terrain pieces and points with no piece, optional
  tomb-world-2.jpg
  ...
  bases_baseline.json          # bases benchmark baseline (tools/bench_bases.py --write-baseline)
  ident_baseline.json          # identification benchmark baseline (tools/bench_ident.py --write-baseline)
```

There are three kinds of photos for the bases stage:

| Kind | Files | Use |
|---|---|---|
| Game, single | `<name>.jpg`, `<name>.bases.json` | Single-frame mode. |
| Game pair | `<name>.jpg`, `<name>.empty.jpg`, `<name>.bases.json` | Reference mode, and single-frame mode on the same photo (`bench_bases.py --mode single`). The done test of priority 3. |
| Negative | `<name>.jpg`, `<name>.bases.json` with `"bases": []` | False bases only. |

`<name>.empty.jpg` (or `.png`) is the same board with the terrain and the
tokens, but no operatives, from the same camera and light. When it exists,
the test runs the bases stage in reference mode. The tests do not use it as
a photo of its own. The two Tomb World game photos have no empty-board
photo.

A negative photo (terrain and tokens, no operatives) can also be a test
photo of its own. Give it a `<name>.bases.json` with an empty `bases`
list, so each base found in it is a false base. Do not name it
`<name>.empty.jpg`: that name makes it a reference, not a test photo.

`<name>.bases.json` is the ground truth (schema 2). Files without
`schema` are version 1: a clear base reads as `source: "detector"`, a
hidden base as `source: "estimate"`, with no `not_bases`.

```json
{
  "schema": 2,
  "comment": "free text",
  "roster_mm": [32, 40],
  "bases": [
    {"center_mm": [329.8, 186.5], "diameter_mm": 40, "rim": "clear", "source": "clicked", "note": "tyranid, top centre", "points_mm": [[349.8, 186.5], "..."]},
    {"center_mm": [527.0, 268.0], "diameter_mm": 40, "rim": "hidden", "tol_mm": 8, "source": "estimate", "note": "tyranid against wall"},
    {"center_mm": [164.6, 240.3], "diameter_mm": null, "rim": "hidden", "tol_mm": 10, "source": "estimate", "note": "model on a token"}
  ],
  "not_bases": [
    {"center_mm": [551.0, 350.0], "diameter_mm": 60, "kind": "teleporter", "note": "dark teleporter"}
  ]
}
```

| Field | Meaning |
|---|---|
| `roster_mm` | Base sizes of the teams in the game. Optional. The benchmark and the photo tests give them to the bases stage, as the app does from the gallery teams ([cli.md](cli.md), "Base detection", known sizes). They do not come from the gallery, so the bases baseline is the same on each machine. Without the field the stage searches all `bases.diameters_mm`. Write it by hand: the click tool keeps it. |
| `bases[].center_mm` | Centre of the base bottom in board mm. |
| `bases[].diameter_mm` | Base bottom diameter. `null` when not known: any size class matches, no size check. |
| `bases[].rim` | `clear`: at least half of the bottom rim is visible. `hidden`: less (a model, a wall or a token hides it). |
| `bases[].tol_mm` | Match radius. Default 2 mm (the done test). Use a larger value for a position known less well. |
| `bases[].source` | `clicked` (rim points clicked in `tools/annotate_bases.py`), `detector` (a checked detector fit), `estimate` (approximate). |
| `bases[].points_mm` | Clicked rim points, so a person can check the fit. Optional. |
| `not_bases[]` | Known round things that are not bases. Only labels: a false base within half of `diameter_mm` of the centre gets `kind` as its category. |
| `not_bases[].kind` | One of `teleporter`, `token`, `print`, `barricade`, `wall`, `model`, `other`. |

The clear-rim ground truth of `tomb-world-1` and `-2` comes from detector
fits (schema 1), checked by eye. Their centre errors in the benchmark are
thus near 0 and do not show the true error. Click them again with
`tools/annotate_bases.py` ("Click the ground truth" below).

The expected file is the image report that `battlesight image-pipeline --out` writes
(see [cli.md](cli.md), "JSON report"). A person checked the overlay image
before the report became the expected file.

### What the tests check

For each photo:

| Test | Passes when |
|---|---|
| `test_photo_passes_all_stages` | All pipeline stages pass. |
| `test_photo_size_matches` | The image size after the EXIF rotation is the same as in the expected file. |
| `test_corners_match_expected` | The found tag ids are the same as in the expected file. Each of the four board corners and each of the 16 tag corners is within the tolerance of its expected position. |
| `test_rectify_match_expected` | The lens source is the same. 81 board points through the expected and the found homography are within `RECTIFY_TOL_MM` (1 mm). Each board edge offset and each printed grid line offset is within 1 mm of the expected value. |
| `test_bases_benchmark_no_worse` | One test for all photos. The bases benchmark is not worse than `bases_baseline.json` (rules in "Bases benchmark" below). Skipped without the baseline file. |
| `test_ident_benchmark_no_worse` | One test for all photos with names. The name metrics are not worse than `ident_baseline.json` (rules in "Identification benchmark" below). Skipped without the baseline file, without a gallery, or with another gallery than the baseline. |
| `test_rectify_done_criteria` | The done test of priority 2 in `docs/specs/plan.md`, with no expected file: all four board edges found and tilted less than `EDGE_ANGLE_TOL_DEG` (0.3 deg), board corners at 90 deg within `CORNER_ANGLE_TOL_DEG` (0.5 deg), each printed grid line found (walls can hide at most `MAX_HIDDEN_GRID_LINES`, 1 per axis) and within `GRID_TOL_MM` (3.5 mm) of its nominal place, neighbouring grid lines spaced right within `SPACING_TOL_MM` (1.5 mm). |

`GRID_TOL_MM` is large because it includes the card placement error: in the
two test photos the board right edge is 2.5 to 3.3 mm inside the L on the
cards, and the grid lines near it move with the board (largest line offset
3.0 mm). The spacing test does
not depend on the card placement. A 1.5 mm error over a 97 mm Tomb World
section is 0.4 mm per inch. The plan allows 1 mm per inch. The test photos
give at most 1.4 mm.

A change of `board.thickness_mm` moves the fitted board plane (up to about
1 mm at the board edge for each 1 mm of thickness at these camera heights).
`test_rectify_match_expected` then fails. That is a correct change: make the
expected files again ("Update an expected file" below).

The corner tolerance is `CORNER_TOL_MM = 1.0` mm in `tests/test_photos.py`. The test
changes the pixel distance to mm with the size of the tag at that corner
(tag edge in pixels divided by `tags.size_mm`). Thus the same tolerance
applies to photos with different resolutions and camera heights.

Results on the four test photos, with `roster_mm` 32 and 40 mm (baseline of
2026-11-10):

| Photo | Mode | Bases found | False bases | Not found |
|---|---|---|---|---|
| `tomb-world-1` | single frame | 6 of 7 | 1 (a round barricade) | 1 hidden rim |
| `tomb-world-2` | single frame | 5 of 8 | 0 | 2 hidden rims, 1 clear rim (a model on a teleporter) |
| `tomb-world-4k-1` | reference | 10 of 10 | 0 | |
| `tomb-world-4k-2` | reference | 9 of 9 | 0 | |

The two 4k photos pass the done test of priority 3. The bases that are not
found are all on the photos without an empty-board reference: there the
coverage limit must stay at `min_coverage`.

The tests ignore the `ms` run times and the `message` texts.

A failure message gives the corner and the distance:

```
AssertionError: board corner 2 off by 1.68 mm (tolerance 1.0 mm)
```

### Operative names

The done test of priority 4 is at least 9 of 10 bases named right on the first
try. The identification benchmark shows it in the `done` column. It is not a
pass rule: a test fails only when the result is worse than the baseline. A
photo counts only when it has a `<name>.ident.json` and every team in it has a
gallery in `data/teams/`:

```json
{
  "teams": ["kommandos"],
  "tol_mm": 10,
  "bases": [
    {"center_mm": [123.4, 456.7], "label": "kommandos/Boss Nob"}
  ]
}
```

Each true base matches the nearest found base within `tol_mm`. A missed base
counts as wrong. To write the file, confirm the bases and assign the names with
`uv run tools/annotate_bases.py tests/images/<name>.jpg --prefill --team <team> ...`
(key `n`, see `docs/cli.md`; `--prefill` starts each base with the best guess, check each one), then push `s`. Name every base on the photo: an unnamed
base is not in the test. Make the gallery with `battlesight enroll`
from other photos than the test photo, else the test checks nothing.

### Add a photo

1. Put the photo in `tests/images`. To get a frame from the real
   camera, push `s` in the app (`battlesight`), then move the file from
   `data/snapshots/`.
2. Run the pipeline on it:

   ```
   uv run battlesight image-pipeline tests/images/<name>.jpg --out out/
   ```

3. Open `out/<name>.overlay.jpg`. Make sure that each white cross is on its
   board corner and each green outline is on its tag. Open
   `out/<name>.rectified.jpg`. Make sure that the board is upright, its
   edges are on the cyan outline, and the yellow grid lines are on the
   printed section lines.
   Open `out/<name>.bases.jpg`. Make sure that each green circle is on the
   bottom edge of a base.
4. Copy the report to the expected file:

   ```
   cp out/<name>.json tests/images/<name>.expected.json
   ```

   `s` in `tools/annotate_bases.py` also writes this file when it is missing. It
   never replaces a file. Do the check of step 3 for that file too: the
   tool does not show the tags or the grid.

5. Optional, for the bases tests: click `<name>.bases.json` with
   `tools/annotate_bases.py` ("Click the ground truth" below). For the done
   test, take `<name>.empty.jpg` too ("Add a game pair" below), and run
   step 2 with `--reference tests/images/<name>.empty.jpg`.
6. Run `uv run pytest -m photos`. A new photo with ground truth gives no
   baseline failure ("new photo, not in baseline"). Write the baselines again
   when you want to keep their numbers (see "Bases benchmark" and
   "Identification benchmark").
7. Commit the photo and its files together.

A photo without an expected file makes `test_photo_size_matches`,
`test_corners_match_expected` and `test_rectify_match_expected` fail. The failure message gives the commands
above.

### Update an expected file

Update an expected file only when the change is correct. Example: a better
corner detector that puts the corners nearer to the true board corners.

1. Run step 2 and step 3 of "Add a photo" on the photo.
2. Compare the new overlay with the old one.
3. Copy the new report over the expected file. Tell in the commit message
   why the expected result changed.

Do not update an expected file only to make a failed test pass.

### New stages

`test_photo_passes_all_stages` runs all stages, so it includes a new stage
at once. After you add a stage (see [cli.md](cli.md), "Add a stage"):

1. Make the expected files again for all photos, with the procedure in
   "Update an expected file". The new files hold the data of the new stage.
2. Add a `test_<stage>_match_expected` test to `tests/test_photos.py`. Use a
   tolerance in mm, as in `test_corners_match_expected`.
3. Add the test to the table in "What the tests check".

## Bases benchmark

`tools/bench_bases.py` ([cli.md](cli.md)) and the photo tests use the same
code, `src/battlesight/bench.py`. Plan: `docs/specs/bases-benchmark.md`.

### Matching

1. All (true base, detection) pairs with distance `<= tol_mm`.
2. Sort by distance, then by the order in the file.
3. Take the pairs in that order. Skip a pair when its true base or its
   detection is already taken (one to one, global greedy).
4. True bases without a pair are missed. Detections without a pair are
   false.
5. Category of a false detection: the `kind` of the nearest `not_bases`
   entry within half its diameter; else `inside_base` when the centre lies
   inside a true base (half its diameter, or 20 mm for an unknown size);
   else `other`.

### Metrics

For each photo and for the total (counts summed over the photos, then the
ratios). Also by rim (`clear`, `hidden`) and by mode.

| Metric | Meaning |
|---|---|
| `truth`, `found` | Number of true bases, number of detections. |
| `matched` | Number of matches. |
| `size_ok`, `wrong_size` | Matches with the right and the wrong size class (true size known). |
| `missed` | `truth - matched`. |
| `false`, `false_by_kind` | False detections, and their number by category. |
| `recall` | `matched / truth` (1.0 when `truth` is 0). |
| `precision` | `matched / found` (1.0 when `found` is 0). |
| `f1` | `2 p r / (p + r)` (0 when both are 0). |
| `size_accuracy` | `size_ok / (size_ok + wrong_size)` (1.0 when no size is known). |
| `center_err_mm` | Median, 90th percentile and maximum of the centre error. Only clear rims with `source` `clicked` or `detector`. |
| `done_ok` | Nothing missed, no wrong size, no false base, each clear match within 2 mm: the done test of priority 3. |
| `ms` | Base detection time. |

The by-rim metrics have no `found`, `false` or `precision`: a false
detection has no rim.

### Table

`uv run pytest -m photos` prints the table after the tests (a
`pytest_terminal_summary` hook in `tests/conftest.py`). It prints nothing
when the photo tests did not run.

```
photo                 mode    truth found match size_ok miss false  recall  prec    f1  err_med err_max  done    ms
tomb-world-1          single      8     8     6       5    2     2    0.75  0.75  0.75     0.04    0.07    no  1953
...
TOTAL                            16    19    11       9    5     8    0.69  0.58  0.63     0.05    0.09   0/3
target                                                     0     0    1.00  1.00  1.00        -    2.00   3/3
false by kind: inside_base 2, other 6
clear rims: recall 1.00 (9/9), hidden rims: recall 0.29 (2/7)
```

The `target` row is the done test. It is not a pass rule now.

### Baseline

`tests/images/bases_baseline.json` is the output of
`--write-baseline`: the config, the git commit, the per-photo and the total
metrics, no match lists. It is committed.

A run is worse than the baseline when one of these is true (totals, then each
photo):

| Rule | Limit |
|---|---|
| `matched` (all rims) | lower |
| `matched` (clear rims) | lower |
| `false` | higher |
| `wrong_size` | higher |
| `center_err_mm.max` | more than 0.5 mm higher |
| `matched` of a photo | lower |
| `false` of a photo | higher |
| a photo with `done_ok` true in the baseline | now false |
| a photo in the baseline | missing in the run |

A new photo (not in the baseline) gives no failure. When the run is better
on a rule and worse on none, the tool prints "better than baseline: run
with --write-baseline to keep it".

Move the baseline only on purpose: run
`uv run tools/bench_bases.py --write-baseline tests/images/bases_baseline.json`,
and commit it with the new numbers in the commit message. Do not write a
baseline only to make a test pass.

`"holdout": ["<name>", ...]` in the baseline file keeps photos out of the
tuning: a sweep ranks the combinations without them and shows their `f1`
in its own column. `--write-baseline` keeps the list.

### Click the ground truth

```
uv run tools/annotate_bases.py tests/images/<name>.jpg --prefill
```

Click 5 or more points on the bottom rim of each base (where the black
bevel touches the board), push `Enter`. Push `h` when less than half of the
rim is visible. Give each base a note (`t`). Mark round terrain, tokens and
prints that the detector finds as `not_bases`: mouse on the cyan proposal,
`x`, type the kind. With `--prefill`, `a`
accepts a detection, but check it at 4x zoom first. Push `s`. The keys are
in [cli.md](cli.md).

### Add a game pair

A game pair is the done test of priority 3.

1. Set the terrain and the tokens. Take the empty photo.
2. Put the operatives on the board. Take the game photo. Do not move tokens
   or terrain between the two photos.
3. A hand-held phone is allowed: the rectify stage maps both photos to the
   same board mm. Tall terrain does not map the same. A wall top 75 mm above
   the board moves about 75 x d / H mm when the camera moves d mm at height
   H (d = 100 mm, H = 700 mm: about 11 mm). The foreground mask then marks
   wall edges as changed. Hold the phone at about the same place, straight
   above the board centre. The benchmark shows `changed_fraction`.
4. Lock exposure and white balance if the camera app allows it. Do not change
   the lamps between the two photos.
5. Save them as `<name>.jpg` and `<name>.empty.jpg`. Add the expected file
   ("Add a photo") and click `<name>.bases.json`.

## Identification benchmark

`tools/bench_ident.py` ([cli.md](cli.md)) and the photo tests use the same
code, `src/battlesight/ident_bench.py`. Plan: `docs/specs/ident-benchmark.md`.

### Causes of a loss

A true name takes the nearest free found base within `tol_mm`, as in the done
test. Then each true name has one result:

| Result | Meaning | Cause |
|---|---|---|
| `right` | The base has the true name. | |
| `wrong` | The base has another name. | Naming |
| `unknown` | The base has no name. | Naming |
| `wrong_size` | The found size is not the `base_mm` of the true operative, and the base does not have the true name. | Detection |
| `missed` | No found base within `tol_mm`. | Detection |

### Metrics

For each photo and for the total (counts summed over the photos, then the
ratios).

| Metric | Meaning |
|---|---|
| `truth` | Number of true names. |
| `right`, `wrong`, `unknown`, `wrong_size`, `missed` | Number of each result. |
| `sure_wrong` | Wrong names without an unsure mark. The user does not see a warning on these. |
| `accuracy` | `right / truth`: the score of the done test (1.0 when `truth` is 0). |
| `naming_accuracy` | `right / (right + wrong + unknown)`: only the bases with a correct detection and size (1.0 when there are none). |
| `score_right_mean` | Mean score of the right names. Only for information: no rule uses it. |
| `done_ok`, `done`, `photos` | Done test: `accuracy` at least 0.9. For the total: all photos pass, the number that pass, the number of photos. |
| `hidden` | Gallery photos that the run did not use for the photo: copies of a base of the photo (see below). |
| `ms` | Time of all stages. |

### Copies of a test photo in the gallery

A name fix or the `a` key in the live app adds the crop of the base to the
gallery. If you do this on a test photo (`battlesight --image-source
tests/images/<name>.png`), the gallery then holds crops of the test photo. The
benchmark would find the same image again and show a score of 1.00, which
tells nothing about a moved operative.

The benchmark thus does not use a gallery photo that shows the same frame as a
found base of the photo (`ident_bench.copies_of`). It names the bases of that
photo again without these photos. The table has a line with their number. The
files stay in the gallery: they are correct photos for a game.

The app does not save the same crop two times for one operative
(`ident.DuplicatePhoto`), so a second fix on the same image adds no file.

`uv run pytest -m photos` prints the table after the tests. It prints nothing
when the photo tests did not run.

### Baseline

`tests/images/ident_baseline.json` is the output of `--write-baseline`: the
`[ident]` values, the gallery state, the git commit, the per-photo and the
total metrics, no name lists. It is committed.

A run is worse than the baseline when one of these is true. The totals use
only the photos in both the run and the baseline, so a new photo cannot
change the result.

| Rule | Limit |
|---|---|
| total `right` | lower |
| total `naming_accuracy` | lower |
| total `sure_wrong` | higher |
| `right` of a photo in the baseline | lower |
| a photo with `done_ok` true in the baseline | now false |
| a photo in the baseline | missing in the run |

A new photo (not in the baseline) gives no failure. When the run is better
on a rule and worse on none, the tool prints "better than baseline: run
with --write-baseline to keep it". A better detection can add a base that the
naming gets wrong, and then `naming_accuracy` falls. Examine that result, and
then write the baseline again if the change is correct.

The baseline holds only for one gallery. Git ignores `data/teams/`, and the app
adds a crop each time that you confirm a name, so the scores change with no
code change. `gallery.fingerprint` is a hash of the names and the content
of all gallery files of the teams (photos, background crops, `team.toml`). The
embedding cache does not count. Of `team.toml` only the names and base sizes
count, so a change of the `wounds` values keeps the fingerprint. With another gallery, `--baseline` gives exit
2, and `test_ident_benchmark_no_worse` gives a skip. A skip thus does not tell
that the names are good. After a gallery change, compare the table with
the last numbers, and write the baseline again.

Move the baseline only on purpose: run
`uv run tools/bench_ident.py --write-baseline tests/images/ident_baseline.json`,
and commit it with the new numbers in the commit message. Do not write a
baseline only to make a test pass.

## Light terrain benchmark

`uv run tools/bench_light.py [PATH ...] [-v]` measures the light terrain
search (`lightfit.py`) on the photos with a `<name>.light.json`, with the
piece files of `data/terrain/<terrain>/pieces/` and the `[light]` values of the
config. It is a tool, not a test: no baseline file.

`<name>.light.json` (schema 1): `terrain` (folder of the piece files),
`pieces` (`key`, `center_mm`, `angle_deg` of each light terrain piece on the
board, the pose that the search gives, reviewed on the image) and
`not_pieces` (board points in mm with no piece: bases, markers, prints,
walls, bare board).

| Column | Meaning |
|---|---|
| clicks right | "Locate terrain" at the centre of each piece and 7 mm from it in 4 directions along the piece axes: right key, centre within 5 mm. |
| wrong | Another key or another place. |
| missed | No piece, or no clear result. |
| false | A click on a `not_pieces` point that gives a piece. |
| cards found | "Identify all terrain" in a square of the card size plus `margin_mm` around the true centre. |
| false | Each `not_pieces` point with each piece file: a confirmed pose. |

`-v` prints one line per miss, wrong key and false find with the score of
each piece file. Add a photo: take the top-down image, click each light
piece with "Locate terrain" (`--image-source`), check each outline, and
write the poses and some points with no piece. Run it after a change of
`lightfit.py`, the `[light]` values, or a piece file.

## In CI or a script

```
uv run pytest
uv run pytest -m photos
```

Both commands give exit code 0 when all tests pass. The photo tests need the
photos in the checkout. When `tests/images` has no photos, pytest
skips the photo tests.
