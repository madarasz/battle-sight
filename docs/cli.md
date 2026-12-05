# Battle Sight CLI

Run all commands with `uv run` from the repository root.

```
uv run battlesight --help
uv run battlesight <command> --help
uv run battlesight --version
```

## All commands

| Command | Input | Use |
|---|---|---|
| `battlesight` (no command) | live camera, or one image for debugging | The app. Tracks the corner cards, shows the camera or the board from above with the grid, finds the bases and names the operatives on a key push. |
| `battlesight enroll` | live camera or saved photos | Add gallery photos of one operative. |
| `battlesight gallery` | gallery folder | List the gallery and check each photo against the rest. |
| `battlesight calibrate` | live camera or saved photos | Calibrate the lens with the ChArUco sheet. Write the `[lens]` table of `data/camera.toml`. |
| `battlesight image-pipeline` | saved photos | Run all stages on photos. Write a JSON report and overlay images. Use it for tests and automation. |
| `battlesight map` | map files | Check terrain map files and draw each on an empty board. |
| `tools/list_cameras.py` | cameras | Find the camera and save its source, frame size and frame rate to `data/camera.toml`. |
| `tools/make_tags.py` | none | Print sheet of the corner cards: `data/print/corner_tags.pdf`. |
| `tools/make_charuco.py` | none | Lens calibration sheet: `data/print/charuco.pdf`. |
| `tools/bench_bases.py` | test photos | Bases benchmark: metrics, parameter sweeps, baseline check. |
| `tools/bench_ident.py` | test photos | Identification benchmark: name metrics, baseline check. |
| `tools/bench_light.py` | test photos | Light terrain search: "Locate terrain" clicks and "Identify all terrain" card searches against `<name>.light.json` (`docs/testing.md`). |
| `tools/annotate_bases.py` | one test photo | Click the base ground truth of a test photo, and assign the operative names. |

## Option rule

The commands have as few options as possible. A feature that a key (later a
UI button) turns on or off, or a mode or view that a key changes, has no
option. Options are only for values that do not change while the app runs.

## Camera values

The camera values are not command options. They are in `data/camera.toml`
(see "Camera file" below):

| Value | Where to change it |
|---|---|
| Source (device index, stream URL, or `scrcpy[:SERIAL]`) | `tools/list_cameras.py --use INDEX`, `--url URL`, or `--scrcpy [SERIAL]`. For one run: `--source`. |
| Frame size | `tools/list_cameras.py --use INDEX --width W --height H` (or `--scrcpy --width W --height H`: the camera size asked from the phone). A stream gets its size from the phone app. |
| Frame rate | `tools/list_cameras.py --use INDEX --fps N` (or `--scrcpy --fps N`). |
| Lens | `battlesight calibrate` (`[lens]`), or `focal_35mm` by hand for the nominal lens. |

You can also edit the `[camera]` table in the file with a text editor. The
windows are resizable: drag the window edge to change the size on screen.
The analysis always uses the full camera frame.

## `battlesight`: the live app

```
uv run battlesight [--team NAME [NAME2]] [--gallery-root data/teams]
                   [--reference FILE] [--state FOLDER]
                   [--source S | --image-source FILE]
                   [--camera-file data/camera.toml] [--config data/settings.toml]
```

| Option | Default | Meaning |
|---|---|---|
| `--team` | all teams in `--gallery-root` | One or two team folders (two teams play). Labels are `<team>/<operative>`. More than two names: exit 2. Fills the two team lists of the window at start; the user can change them while the app runs (`team.set`). |
| `--gallery-root` | `data/teams` | Folder with one folder per team. |
| `--reference` | `data/snapshots/<type>/empty_board.png`. With `--image-source`: none. | Empty-board reference. Loaded at start when the file exists. The `e` key writes it. Git ignores the file (`data/snapshots/**/*.png`). |
| `--state` | none | Restore a saved game state: a folder of `data/saves` (Save state button or an auto-save). Teams, layout, openings, wounds, scores, turn, snapshot with names and the reference come back. See "Saved game state". |
| `--source` | from the camera file, else `0` | Camera index (Camo, built-in camera), network stream URL (`http://...`, `rtsp://...`), or `scrcpy` / `scrcpy:SERIAL` (Android phone camera over USB, see "scrcpy source" below), for this run only. A stream and `scrcpy` are read on a background thread that keeps only the newest frame. See [setup.md](setup.md), step 4. |
| `--image-source` | none | One image file to use instead of the camera, for debugging and tests. See "Image source" below. Not with `--source`, and not with a command. An image that the app cannot read: exit 2. |
| `--camera-file` | `data/camera.toml` | Saved camera settings. A missing file is not an error: the built-in defaults apply (camera 0, 1920 x 1080, nominal 24 mm lens). |
| `--config` | `data/settings.toml` | General settings (see "Terrain types"). |

### Image source

```
uv run battlesight --image-source tests/images/tomb-world-1.jpg
```

The app reads one image file and uses it as the camera. It gives the same frame
30 times per second (`camera.ImageSource`), so the drift status locks and all
keys, clicks and views work as with a camera. The app applies the EXIF
orientation of phone photos, and it accepts the image types of
`image-pipeline`. To use a frame of the real camera, push `s` in the live app
and give the saved file from `data/snapshots/`.

To get a report and no window, use `image-pipeline`.

| Item | With `--image-source` |
|---|---|
| Lens | From `--camera-file`, as with a camera. The calibration applies only when the image has the same aspect ratio. Else the nominal lens applies. Use `--camera-file` with a missing file to get the nominal lens, as in the photo tests. |
| Reference | The saved `empty_board.png` comes from the live camera, so the app does not load it. To use a reference, give `--reference FILE`. Without `--reference`, the `e` key sets the reference for this run only and writes no file. With `--reference`, the `e` key writes that file. |
| Gallery | A name fix, `a` and `u` change the real gallery in `--gallery-root`. To keep the gallery clean during a test, give another folder. |
| `s` key | Writes a copy of the image to `data/snapshots/`. |

### Live view

On every frame the app finds the four corner tags and runs the drift
monitor. By default it shows the board from above at `rectify.px_per_mm`, with
the lens distortion removed and the map grid on top (see "Map grid" below).
The UI calls this "Adjust perspective". `v` changes to the camera frame (tags,
board corners, grid). The camera frame also shows when the app has no board
fit, for example when a tag is not visible. The status bar under
the image shows the drift status and the lens in use: `calibrated` (from
`[lens]`) or `nominal`, and the result count of a snapshot. It has no key
hints. The video has no status text.

Drift status (`calib.DriftMonitor`):

| Status | Meaning |
|---|---|
| `locking reference` | The app saves the tag positions after `drift.settle_frames` still frames with all four tags. |
| `4 corners OK` | All tags are within `drift.tolerance_mm` of the saved positions. The top-down view uses the saved positions, so it does not jitter. |
| `BOARD MOVED` | One or more tags moved more than `drift.tolerance_mm`. The view follows the tags in each frame. |
| `board position updated` | After a move the tags were still for `settle_frames` frames, and all four cards moved as one piece (the board or the camera moved). The app saved the new positions by itself. |
| `CARD MOVED` | After a move, one card moved relative to the other three by more than `drift.tolerance_mm`: it is no longer on its board corner. The status stays until the card is back. |
| `TAG LOST` | A tag was not seen for `drift.lost_after_frames` frames. With one or two tags out of view (`calib.HOLD_MAX_LOST`) and the other tags within `drift.tolerance_mm` of the saved positions, the report is `held`: the view keeps the saved positions. With three or more tags out of view, or a moved tag in view, there is no board fit. |

The one-card check (`calib.card_offset_mm`): for each tag, a homography from
the other three tags (12 corners, saved -> now) predicts its corners. When
the board or the camera moves, all four predictions fit. A bumped card is
off by its shift.

### Snapshot

`space` runs all stages (`corners`, `rectify`, `bases`, `ident`) on one
frame. `b` runs only up to `bases`: no names, and the gallery and the model
do not load. The snapshot stays on the screen until `Esc` ("Go back to
Live", key and menu only) or the "Live" radio button (`view.live`). The
"Snapshot" radio button (`view.snapshot`, enabled with a snapshot or a camera
frame) shows the last snapshot again; with no snapshot it stops the video on
the current frame (`LiveSession._still_snapshot`: corners and rectify only, no
bases, no names; "Locate operative" from the live video with no names uses the same). Then the live video shows again, and the bases, names and selection
of the snapshot stay on it, in board mm, until the next `space` or `b`
(`LiveSession.frozen` is the mode, `result` the last snapshot). Clicks, rings
and distances work on the live video too, while it has a board fit. Without
a board fit (tags lost, camera view) `position_px` of each base is `null`.
The command prints each base to stdout.

The gallery and the model load on the first `space`, not at start. No team
folder: the app says so, and the bases have no names.

The snapshot shows each base with its operative name on a dark box (no score
in the live app; `image-pipeline` overlays keep the score). In the live app,
with teams chosen (`team_slots`), the circle and the name have the team
colour (`live.TEAM_COLORS`: left red, right blue; a base with no name grey,
`overlay.draw_idents(team_colors=...)`). Else: green =
sure, yellow = unsure (the lead over the second name is less than
`ident.min_margin`, or the one-to-one assignment gave the base its second
choice), red `?` = unknown (score under `ident.min_score`, or no operative
of this base size is left).

A snapshot opens in the top-down view. `v` changes its view. The live view
keeps its own view. The selection, the ring and the distance stay when the view
changes.

While a snapshot runs, the status bar shows `working ...`, the window stays
usable, and the app ignores keys and clicks. Only `q` works: the window closes
when the snapshot ends.

Over a snapshot, the status bar still shows the live drift status (for example
`TAG LOST`, `CARD MOVED`). Messages of keys and clicks (a failed stage, no
base found, nothing to undo, a name set, a photo added) print to the Terminal
and also show for 6 seconds at the right of the status bar: red for an error,
yellow for a hint, green for done. `live.Notice` holds the last message.

Rings and distances (plan priority 5, `measure.py`) work after `space` and
after `b`. A left click on a base selects it (on another base: selects that
one). A right click on another base makes it the target: the app draws the
shortest line between the two rims, and the status bar shows the distance in
inches (`5.93"`). Another right-clicked base moves the target, and a right click
on the target removes it. A left click on the selected base or on the empty
board clears the selection. Keys `1` to `9` draw a ring with radius = base radius +
N in on the selected base, and `0` removes it. A new selection starts with no
ring and no target. The ring keeps to the selected base and is sampled in
board mm, so it also bends with the lens in the camera view. Touching or
overlapping bases have a distance of 0.

Measurement around walls (`walls.py`, action `measure.walls`, key `w`, check
box "Measure around walls"; enabled only with a layout, on at each layout
load). The obstacles are axis-aligned rectangles from the terrain shapes
(`walls.obstacles`): walls, pillars, wall ends, closed hatchways and breach
points. An open opening cuts a gap of its width in its wall. The measure line
has no width: it can touch a corner or run along a wall face. Other bases do
not block it. Terrain on an outer grid line (`BoardConfig.grid_lines_mm`)
blocks as far as the board edge (its rectangle goes 1 mm past the edge), and
a path does not bend at a corner that is off the board: the printed margin
between a pillar and the board edge is no way around it.

- Distance: `Navigator.path` gives the shortest path between the two rims. A
  clear centre line gives the same result as `measure.rim_gap`. Else Dijkstra
  runs on the visibility graph of the rectangle corners (exact lengths; a base
  links to a corner through 64 rim points and the rim point on the line to
  its centre). `state["distance"]` is `{"mm", "in", "around"}`; with
  `around = true` and no path, `mm` and `in` are null and the UI shows
  `no path`.
- Ring: `Navigator.reach` gives the outline of all points with a path length
  of N in or less. Sources are the base centre, 16 rim points and each corner
  nearer than the range; each source fills a disc with the range that is
  left, without the shadow of each rectangle. The union is a mask at
  `walls.RANGE_PX_PER_MM` (4), its contours go back to board mm (a contour in
  another one is a hole). `overlay.draw_range_mm` fills it and draws the edge.
Movement (`moves.py`, action `measure.move`, key `m`, check box "Measure
movement" next to the ring control; works with and without a layout). With it
on, the ring of N in is the area that the selected base can move to, and the
front end sends the pointer position (`board.hover`, `x` / `y` in image pixels
or null) for the route to the pointer. The distance to a target does not
change.

- Rule: a move is a chain of straight steps of 1 in or less, each step counts
  as 1 in. Thus a straight increment counts as its length rounded up.
- `moves.move_field` makes a raster (`MOVE_PX_PER_MM` = 1) of the positions
  of the base centre. `stand`: board inset by the base radius, without the
  terrain rectangles grown by the base radius (`SLACK_MM` = 0.5 less) and
  without the enemy discs (radius = both radii), and without each open gap rectangle grown by the base radius (no stop on an open hatchway or breach point). `free` adds a zone around
  each open gap (`walls.open_gaps`, base radius + 3 mm around the gap line,
  without the terrain itself): the base can be over the wall parts there
  while it moves, but it cannot stop. A line in the gap (`barrier`) costs
  1 in more to go over.
- Field: level N + 1 = all points that a point of level N sees within 1 in
  (rays on the raster, `_visible`); far from terrain a plain dilation. Only
  the edge of level N is a source. A step over a gap line gives level N + 2.
  One straight line from the start gets the exact length rounded up
  (`_seen_from`). A base that starts a little in terrain gets out over
  `ESCAPE_MM`.
- `MoveField.outline`: reached `stand` positions, grown by the base radius
  (the area that the base covers), contours in board mm.
- `MoveField.route(point)`: goes back level by level to the start, then picks
  the chain positions that give the fewest inches and the fewest increments.
  An increment up to `ROUND_SLACK_IN` (0.06) over a full inch counts as that
  inch. A point on the covered area that the centre cannot get to goes to the
  nearest position in reach.
- Enemies: bases with a name of another team than the selected base
  (`LiveSession._enemies`). No name on the selected base: nothing blocks.
- All other bases are `friends` of `move_field`: they are taken out of
  `stand` only (disc of both radii), so a move goes through them but cannot
  stop on them. The outline has a hole at each one, and the pointer on one
  gives no route.
- Melee zone: with `measure.move` on and a selected base, each enemy base
  gets a yellow dashed circle at its radius + 1 in
  (`overlay.draw_dashed_circle_mm`). `LiveSession._move_melee`: the enemies
  whose centre is nearer to the route (`measure.path_distance`) than both
  radii + 1 in, less 0.5 mm; each gets `overlay.draw_melee_sign` in white at
  its centre. `state["move_melee"]` = their base indexes.
- `measure.avoid_melee` ("Avoid control range" check box next to "Measure movement",
  no key, off at the start, enabled only with `measure.move`): `move_field`
  gets `avoid_mm` = 1 in, which grows each enemy disc in `stand` and `free`.
  An enemy that is already within 1 in at the start keeps its plain disc, or
  the base could not move at all. `state["avoid_melee"]`.
- `measure.shoot` ("Shoot at" in the inspector, no key, enabled with a
  selected base; again, `Esc` or a new selection stops it): targeting lines
  from the pointer to the selected base (`shoot.aim`, `docs/specs/measure-and-move.md`
  section 10). Yellow dashed 1 in circles around the target and the shooter
  base under the pointer, white lines to the tangent points with a light fill,
  intervening heavy terrain and the light terrain that gives cover in red
  (`overlay.draw_targeting_mm`). `state["shooting"]`, `state["shot"]` =
  `{"obscured", "in_cover", "cover_by", "too_near", "intervening",
  "shooter"}` or null (`cover_by`: `heavy`, `light`, `both` or null;
  `too_near`: terrain is in the target zone, but the target is within 2 in
  of the shooter, so there is no cover).
- `state["movement"]`, `state["move"]` = `{"in", "increments"}` or null. The
  status bar shows `move 5" (3 + 2)`. Layout 6 at 9 in: about 0.15 s for a new
  field, about 2 ms for a route. The shell sends one pointer position at a
  time and keeps only the newest (`MainWindow._on_hover`).

Control marks: `view.marks` ("Control marks", off at the start, no key,
enabled only when a base has a name). After names (`LiveSession.session`), `LiveSession._control`
gives `state["control"]` = `{"melee": [[i, j]], "objectives": [[i, k]]}`
(null with the marks off or no names). `melee`: `measure.melee_pairs`,
named bases of two different teams with rim gap at most 1 in; one
`overlay.draw_melee_sign` (yellow crossed swords on a dark octagon,
`MELEE_SIGN_MM` radius, upright) at the middle of the rim gap of each pair,
drawn after names and health bars. `objectives`: `measure.objective_contacts`,
named bases with rim gap to the objective marker edge (`[terrain]
objective_mm`) at most `objective_range_mm`; index `k` in the objective
shapes of the layout. `overlay.draw_objective_arrows` (drawn under the names)
puts heads every `ARROW_STEP_MM` from the base rim toward the objective
centre, last tip not past the centre; with less than two steps from the rim
to the centre, four heads at 45 degrees outside the rim point to it.
`state["marks"]` is the check box.

- `LiveSession` keeps the navigator per layout and set of open openings, and
  the last path and area per base position, because the live view draws again
  on each frame. Layout 6 at 9 in: about 0.1 s for a new area.

Openings: a left or right click with no base under it selects the hatchway or
breach point of the map layout within 8 mm (`OPENING_HIT_MM`), live and
snapshot. One thing is selected at a time: a base or an opening. State
`selected_opening` = `{index, kind, open}`. `base.deselect` clears both.
A selected opening gets a yellow line 1 in around it and a yellow dashed line
2 in around it (`measure.offset_outline`, `overlay.draw_dashed_outline_mm`).
Each base with its rim within 2 in (`live.OPENING_NEAR_IN`,
`measure.near_polygon`) gets a yellow circle on its rim; `state["near_opening"]`
= their base indexes.

Missed bases: `base.add` ("Locate operative", no key; `Esc` stops it, the action
is off while `adding` or `busy`) sets `adding`. It needs a name session
(`_prepare_adding`, busy while it runs; it loads the gallery): a named
snapshot on the screen is used as it is; in the live video a new snapshot of
the frame runs until `rectify` and gets the bases and names of the last
identification at their board places (`_refresh_snapshot`; the name session
and its crops stay); with no names yet, a new snapshot of the frame runs until
`rectify` and gets an empty bases list and its `bases_image` (the user adds
each base); a bases-only snapshot (`b`) gets a session with all bases unknown. While
`adding`, the shell sends `board.hover` and `LiveFrame.crop` is the snapshot
bases image around the pointer (`_aim_crop`, the size of a selected
`AIM_DIAMETER_MM` base crop, a cross at the pointer). The next `board.click` calls
`pipeline.find_base_near`: the relaxed bases search (`BasesSearch.relaxed`,
no reference, known sizes of the gallery) on the snapshot bases image, in a
disc of `ADD_RADIUS_MM` (20 mm) around the click. The result nearest the click
counts, unless its centre lies inside a known base. No result: a notice, and
`adding` stays on for the next click. A result is added to the end of
`result.scratch` lists and `LabelSession.add`, named with `ident.identify` for
this one base (a name that another base holds is left out), selected, and
`state["new_base"]` is its index, so a layout can open the name list. Choosing
a name is the usual `base.choose`; `new_base` clears on any other selection.

Tokens: `token.locate` ("Locate token", no key; `Esc` stops it, the action is
off while `locating_token` or `busy`) sets `locating_token`. It needs no
snapshot, no model and no reference. It keeps the top-down image of its start
(`_top_down_image`: the snapshot bases image while the snapshot is on the
screen, else the newest frame warped). While it waits, the shell sends
`board.hover` and `LiveFrame.crop` is that image around the pointer
(`_aim_crop`). The next `board.click` calls `pipeline.find_token_near` (the
empty-board reference helps, see "Base detection"). No result: an error
notice, and `locating_token` stays on. A result goes to the end of
`LiveSession.tokens` (centres in mm, saved) and is selected
(`selected_token`). Tokens stay until `token.remove` ("Remove token"): a new
snapshot or a layout change keeps them. A left click on a token selects it. A
selected token: `LiveFrame.crop` is the board around it (`_board_crop`), the
ring actions work as on a base (`_source` is the selected base or token), the
bases and tokens in the ring distance get the yellow rim (`in_ring`,
`in_ring_tokens`). With a selected base or token, a right click on a base sets
`target`, on a token `target_token` (one of the two; the distance from rim to
rim). A right click on a token with nothing selected selects it. The movement
measurement and "Shoot at" are for bases only (`_moving`). Every token has an
outline in `colors.TOKEN_COLOR` (`token` in `data/color-settings.toml`) at the
width of a base outline; the selected token has the `selected` colour. State:
`tokens` (`[{index, center_mm, diameter_mm, position_px}]`), `selected_token`
(one of them or `null`), `target_token`, `in_ring_tokens`, `locating_token`.

A moved operative: while the new base has no name, its most probable operative
(`LiveSession._proposed`: the best candidate, also one that another base holds;
of several copies, a copy with no base, else the nearest) has
`candidates[].proposed` (the list highlights the row), and the move trail
(dashed circle, arrow) goes from its old place to the new base. A name that
the new base takes from another base removes that base (`_drop_base`; its
gallery photos stay). `names.undo` takes the name off the new base but does
not bring the old base back. A name that "Locate operative" gives by itself has
the move trail of "Identify all operatives" (`moved_from`).

False bases: `base.remove` ("Remove ID", no key: `Backspace` and `Delete` edit
the wounds box) removes the selected base from the snapshot (terrain or board
print found as a base). It works with and without names. The later bases move
one index down (`result.scratch` lists and `LabelSession.remove`), and the
selection clears. Gallery photos that a name fix of this snapshot added for
that base are removed too, and `names.undo` skips that fix. The next snapshot
finds the base again.

Suggested names: `names.accept` ("Accept all", `a`) confirms each named base
that is not confirmed and adds its crop to the gallery. `names.reject`
("Reject all", no key) removes each base with no confirmed name (a suggested
name or no name) from the snapshot (`_drop_base`, as `base.remove`); bases
with a confirmed name stay, and a selected base that stays keeps the selection. `base.accept` ("Accept ID", no key) does what `names.accept` does for
the selected base only; enabled only when that base has a name that is not
confirmed. The base stays selected (ring and target stay).

Game state (`LiveSession`, no window): wounds and openings.

- Wounds: `LiveSession.wounds` = `{label: current}` for operatives that are
  not at their maximum; the maximum is `wounds` of the operative in
  `team.toml` (`ident.Operative.wounds`). The values are by label, so a new
  snapshot and a name fix keep them. `wounds.minus` (`-`), `wounds.plus`
  (`+`) and `wounds.set(value)` change the selected named base, limited to
  0 .. maximum. Without a named base, a hint; without a maximum, an error
  notice (no change). State: `selected_wounds` = `None` (no named base) or
  `{label, current, max}` (`current` and `max` `None` without a maximum);
  each `bases` entry and `rosters` row has `wounds` and `max_wounds`.
  `overlay.draw_health_bars` draws a bar above each named base with a
  maximum: length `HEALTH_MM_PER_WOUND` (2 mm) per maximum wound, fill =
  current / maximum, colour by state: `HEALTH_UNHARMED` (green) at the
  maximum, `HEALTH_WOUNDED` (orange) for maximum / 2 <= current < maximum,
  `HEALTH_INJURED` (red) for current < maximum / 2; red edge at 0.
- Openings: `LiveSession.opened` = indexes in `openings` that are open. A
  layout load (`map.layout`, also the same layout again) closes all.
  `opening.toggle` (`o`) opens or closes the selected opening. State:
  `openings` = `[{index, kind, open}]`. `draw_terrain` draws an open opening
  (`terrain.Shape.open`) as a gap in its wall (the image under the terrain
  shows through) with a jamb in the opening colour across each end. An
  outline alone is not enough: a breach point is as thin as the wall.

Score (`score.py`, no window; `LiveSession.scores` = one `score.Score`
per side, not per team, so a team change keeps it; no save, an app start
gives the start values):

- Cells: Crit Op and Tac Op have one cell per turning point of
  `TURNING_POINTS` (2, 3, 4) with `SKULLS_PER_TP` (2) skulls. Points of a
  category = sum of its cells, at most 6.
- Kill Op is automatic (no action). An operative with 0 wounds is dead
  (`LiveSession._is_dead`; `dead` in `bases` and `rosters`). Starting number
  = the operatives in the enemy team list (each copy counts) that are not
  `expendable`; dead = how many of them have 0 wounds. `score.kill_grade`
  reads the row of the starting number in `[kill_grade]` of
  `data/kill-op.toml` (below the first row: first row, above the last row:
  last row): grade = the number of row values that the dead count reaches
  (0..5). `score.kill_scores`: the side with the higher grade gets 1 more
  (`kill_bonus`). `LiveSession._update_kill_scores` sets `Score.kill_grade` /
  `kill_bonus` at each `state()`. Kill points = grade + bonus, at most 6.
- Dead operatives: no melee control mark (`_control`), a skull on a disc at
  the base centre (`overlay.draw_dead_marks`, colours `dead_mark` /
  `dead_back`), a skull in front of the name in the team list.
- `score.skull(slot, category, tp, skull)`: `category` = `crit` / `tac`
  (`kill` gives an error notice: automatic), `tp` = 2..4, `skull` = 1..2. The cell
  fills up to that skull; a click on the last lit skull turns it off
  (`score.skull_value`). A bad value gives an error notice, no change.
- `score.tac_op(slot, name)`: `None` or a Tac Op of the side's team:
  `score.tac_ops_for` the team's `archetype` list in `team.toml`, ops from
  `[tac_ops]` of `data/approved-ops-2025.toml`. A team change clears a Tac Op
  that the new team does not have.
- `score.primary(slot, value)`: `hidden` / `crit` / `tac` / `kill`. Bonus =
  ceil(points of that category / 2); `hidden` = 0.
- `score.cp(slot, delta)`: command points, start `CP_START` (3), never below 0.
- State: `scores` = one entry per side: `{cells: {crit: [..3], tac: [..3]},
  kill_grade, kill_bonus, points: {crit, tac, kill}, tac_op, tac_ops, primary,
  primary_bonus, cp, total}`, `total` = crit + tac + kill + primary_bonus.
- UI: `ui/parts.ScoreCounter` below each `TeamRoster` in the `rosters` layout
  (no title): CP on top, Tac Op, Primary with `+bonus` at the row end, skull
  grid, total in `team_color(slot)` (the overlay `TEAM_COLORS`).

Teams: `team.set(slot, name)` sets the team of side 0 or 1 (`None` = none).
The same team on both sides is refused (the team list of the other side
shows it disabled). A change resets the gallery (it loads
again at the next `space`) and the known base sizes; the names of the last
snapshot stay until then. Without a team on either side, `space` uses all
gallery teams. State: `team_choices` (gallery teams), `team_slots`, and
`rosters` (per side `null` or `{team, operatives: [{label, name, base_mm,
base_index, score, confirmed, wounds, max_wounds}]}`, from `team.toml` and the operative folders,
with the base that has the name in the last snapshot). `base.select(index)`
selects a base by index. `operative.select(label)` (team list rows) selects
the base with that name (a confirmed one first); without one it selects the
operative alone: `selected_operative` = label, `selected` stays `None`, the
wounds actions work on it, and any other selection (`_set_selected`) clears
it. `selected_label` = label of the selected base or of `selected_operative`.
The `rosters` team lists draw identified operatives in the team colour of
their side, the `selected_label` row on a grey background; the inspector
page `roster_operative` shows only the title and the wounds.

Team list contents: `LiveSession.in_play[slot]` = labels in list order, `None`
= the start list: `default_copies` of each operative of the team (file order;
default 1, 0 leaves it out; also after `team.set` and at the start; not saved). `roster.remove(slot)` removes the selected operative
(`selected_label`) from the list of that side and clears the selection (a
hint when the selection is not in that list). `roster.add(slot, label)` puts
an operative of the side's team that is not in the list at its end (else an
error notice). Removed operatives are out of play: `Gallery.out_of_play`
(set at gallery load and at each change) takes them out of `Gallery.allowed`,
so `assign` and the name list never give their name; the known base sizes
(`Pipeline.set_roster`) are those of the operatives in play. The names of the
last snapshot stay until the next `space`. State: each `rosters` entry has
`missing` = `[{label, name, max, copies_in_play}]`, the team operatives that
can go in the list (not in it, or fewer copies than `max`). UI
(`ui/parts.TeamRoster`): "Add operative" (enabled with `missing`) opens a list
of `missing` above the buttons and is "Cancel" while it is open; "Remove
operative" is enabled when the selected operative is in that list.

Copies (`docs/specs/operative-copies.md`): an operative with `max = N` (N > 1) in
`team.toml` can be in a team list N times. Each copy has a copy label
`<team>/<operative>#<k>` (`ident.copy_label`, `type_of`, `copy_number`,
`display_name` = "Boy #2"); an operative with `max = 1` keeps its type label.
`in_play` holds copy labels; at the start each type has copies `#1` to
`#default_copies` (`team.toml`, 0 to `max`, default 1).
`roster.add(slot, label)` with a type label adds the lowest free copy (up to
`max`, else an error notice), with a copy label that copy. `roster.remove`
of a copy drops its wounds and position: it comes back with all wounds.
Wounds, selection and target use copy labels. Identification: the gallery
stays per type; `Gallery.copies` (type label -> copies in play, set with
`out_of_play`; a type that is not there: its `max`) gives `assign` one column
per copy (`Gallery.columns`), so a type goes to at most that many bases; the
margin compares with other types only. Then `LiveSession._pair_copies` gives
each base of the type one copy: Hungarian on the distance from the base to
the last known centre of each copy (`LiveSession.positions`, not saved;
`[copies] new_cost_mm` for a copy without one). Copies without a position
get their numbers by distance from the top-left board corner. When a swap of
two copies (or of a copy with a copy that has no base) costs less than
`[copies] swap_margin_mm` and the copies have different current wounds,
both names are unsure. Positions change for the sure bases, for a name
choice, and for "Locate operative". `base.choose(label)` with a type label
gives the base its copy, else a copy without a base, else the first copy; a
copy label that another base of the same type holds swaps the two bases (both
confirmed). Name photos go to the type folder. State: `bases` entries and
`rosters` rows have `type_label`, `copy` (number or `null`) and `name`
(display name); `copy_choices` ("Change ID" list of the selected base, empty
with fewer than 2 copies in play) lists each copy in play with `label`, `name`,
`copy`, `wounds`, `max_wounds`, `current`; `candidates` have no copy rows;
`selected_wounds` has `name`. The `image-pipeline`
report and the `ident` stage give type labels only; the benchmarks compare
type labels.

`[copies]` in `data/settings.toml`:

| Key | Default | Meaning |
|---|---|---|
| `swap_margin_mm` | 25 | A swap of two copies that costs less than this, with different wounds, makes both names unsure. |
| `new_cost_mm` | 150 | Pairing cost of a copy without a known position. |

Models (`counts_as` variants, `docs/specs/operative-copies.md` section 12): each
live label (copy label, or type label for `max = 1`) of a type with variants has
a model: `LiveSession.models` (live label -> type label of the original or a
variant) and `LiveSession.model_locked` (saved). After the copy pairing, and
after "Locate operative", `_read_model` takes the best model score of
`Ident.candidates`: the first time always, then only on a sure base and when it
wins by `[models] switch_margin`. A locked model does not change.
`base.choose(label)` with a type label (a model row of "Change operative") sets
and locks the model of a type with variants; with a copy label ("Change ID") the
models and locks stay with the bases (a swap swaps them). `base.model_auto(index)`
removes the lock and reads the model again. `roster.remove` and `team.set` drop
models and locks. The overlay and the team list never show a model. State:
`bases` entries have `model`, `model_name` (`null` for a type with one model) and
`model_locked`; `candidates` ("Change operative" list) has one row for each
model with `label`, `name`, `type_label`, `score`, `current`, `locked`,
`auto` = false, then an `auto` = true row ("Auto model") for a type with
variants.

`[models]` in `data/settings.toml`:

| Key | Default | Meaning |
|---|---|---|
| `switch_margin` | 0.05 | The auto model changes only when the new model's score is this much higher than the score of the current model. |

Fixes (plan priority 4, "user confirms or fixes with one click"): after
`space`, right-click a base, then click a name in the list (a popup at the base
in `panel` with the submenus "Change operative" and, with 2 or more copies of the
type in play, "Change ID"; the panel lists in `inspector`). A right click with no base
selected, or on the selected base, replaces the selection (`state["right_click"]`
= "name": the shell opens the popup); a right click on another base sets the
target of the distance (`right_click` = "measure", no popup). A name choice selects the named base (no ring, no target) and clears `new_base`. The list has the
operatives of this base size, best score first, then the operatives without
gallery photos. The crop of the base goes into the gallery of that operative.
A name that another base held moves to the clicked base; the other base
becomes unknown. A click outside the popup closes it, and the base stays
selected. `Esc` clears the selected base.

### Keys

| Key or mouse | Action |
|---|---|
| `space` | Snapshot: find the bases and name them. |
| `b` | Snapshot: find the bases only. |
| `v` | "Adjust perspective": change between the top-down view (default) and the camera view (live and snapshot). A snapshot opens top-down. |
| `g` | Grid on or off. |
| `e` | Use the current frame as the empty-board reference and write it to `--reference`. The frame must pass `corners` and `rectify`, else the app keeps the old reference and says why. |
| `c` | Clear the empty-board reference: single-frame detection. |
| check box "Align reference" | `reference.align`: move the reference onto each snapshot before the comparison (`bases.align_reference`). No key. |
| check box "Match light" | `reference.light`: give the reference the light of each snapshot (`bases.normalize_light`). No key. |
| left click on a hatchway or breach point | Select it (no base under the click). |
| `1` to `9` | Ring on the selected base: base radius + N in. |
| `0` | Remove the ring. |
| `w` | Measure around walls on or off (`measure.walls`, only with a layout). |
| `m` | Measure movement on or off (`measure.move`). |
| mouse pointer on the board | With `measure.move` and a ring: the route to the pointer; with "Locate operative" or "Shoot at": the board under the pointer in the inspector; with "Shoot at": the targeting lines from the pointer (`board.hover`). |
| `-`, `+` | One wound less or more on the selected named base (`wounds.minus`, `wounds.plus`). |
| `o` | Open or close the selected hatchway or breach point (`opening.toggle`). |
| left click on a base | Select it (on the selected base: clear the selection). |
| left click during movement measurement (movement on, ring set) | Lock the route at the pointer (`state["move_locked"]`); "Unlock" frees it (`measure.unlock`). |
| left click during "Shoot at" | Lock the shot at the pointer (`state["shot_locked"]`); "Unlock" in the inspector (`measure.unlock`) frees it. |
| right click on another base | With a selected base: measure the distance to it (again: remove the line). |
| right click on a base | No base selected, or the selected base: show its names (after `space`). |
| left click on a name | Set the name, add the crop to the gallery. |
| `a` | "Accept all": accept all names that are not confirmed, add their crops to the gallery. |
| `u` | Undo the last gallery photo of this snapshot (deletes the file, gives the old name back). |
| `s` | "Save screenshot": save the current camera frame to `data/snapshots/snap_<date>_<time>.png`. |
| `l` | Next layout. |
| `k` | "Save state": save the game state in `data/saves/` (see "Saved game state"). |
| `h` | Show the key list. |
| `Esc` | "Go back to Live": show the live video again, from the snapshot or the minimap; the bases, names and selection stay. In the live video: clear the selection. |
| `q` | Quit. |

The README section "What you see" tells what the overlay shows. The game
logic is in `live.LiveSession`: it has no window and no camera. `live.ACTIONS`
lists what the user can do, and `LiveSession.state()` is a JSON-safe dict of
what the user can see (`docs/specs/ui.md`, section 8). The window is PySide6:
`ui/shell.py` has the worker thread (camera and `LiveSession`), the keys, the
menu generated from `ACTIONS`, the status bar, the name popup and the layout
change. `ui/parts.py` has the shared widgets. The other commands keep their
OpenCV windows.

### Layouts

`ui/layouts/` holds the layouts, in the dict `LAYOUTS`: `rosters` (default),
`inspector`, `panel`. A layout has `name`, `name_popup` (the shell opens its
name popup at a clicked base), `build(shell, options)` and `on_state(state)`. A
layout uses only `shell.dispatch`, `shell.new_video` (one time in `build`),
`shell.selected_crop` and `shell.show_debug(on)` (debug values at the right end
of the status bar; off at each layout change). It must not import `pipeline`,
`ident`, `calib` or `camera`.

`rosters` (Option 3 of `docs/specs/ui.md`): a top bar with the sections View
(`MapPicker`, view toggles and `measure.walls`, bottom row: radio buttons `view.live`, `view.snapshot`, `view.minimap`; `Action.radio` gives a `QRadioButton`, one set per parent widget), Commands (`snapshot.name`, a row with `names.accept` and `names.reject`, half
of the width each, shown while a base has no confirmed name (`names.reject` enabled; "Accept all" is disabled with `unconfirmed = 0`), "Locate operative" = `base.add` (the inspector shows the instruction while `adding`)), Inspector (operative: title `Team - Name (40mm)`, crop,
`WoundsControl`, `RingSlider`, `measure.move`, distance, the model in italics
(`parts.model_text`, only for a type with variants), "Accept ID" = `base.accept` (shown only
for a name that is not confirmed), "Change operative" that shows a
`CandidateList` (models and scores; open at once for `new_base`; while open it hides the wounds,
ring, movement and distance, and the button reads "Cancel": it closes the list), "Change ID"
that shows a `CopyList` (`copy_choices`; the button shows only with 2 or more copies in play;
one list is open at a time), "Remove ID" = `base.remove`, "Shoot at" = `measure.shoot`
(reads "Cancel" while `shooting`; the crop is the board under the pointer, OBSCURED / IN COVER from `state["shot"]` take the place of the ring, movement and distance);
opening: "Hatchway" / "Breach point" and `OpeningControl`
(state and Open / Close button); `✕` = `base.deselect`) and Reference. The last check box of Commands is "Debug" (debug values in the status bar).
A `TeamRoster` each side of the video; the mark of a row starts with
`current/max` wounds when the operative has a maximum. `WoundsControl`
(`parts.py`, also in `inspector`): `-` and `+` buttons and a `QSpinBox` with
`ClickFocus` (it needs the focus to type; Return or a focus loss sends
`wounds.set` and gives the focus back, so the keys work again); a warning
instead of the controls without a maximum. `inspector` has an `opening` page
too.
A frame from before a check box command (`shell.CHECK_ACTIONS`, `MainWindow._check_sent`)
updates only the image and the status line, not the controls: the old state
must not put the box back for a moment.
`VideoWidget.set_badge(text, color, sign)` paints the mode at the top right of
the image: "Live" with a red `dot`, "Snapshot" with a blue `pause` sign,
"Minimap" with a green `square` (`live.shown_view`: `state["minimap"]`
goes before `state["mode"]`). Scores in all lists are percentages (`parts.percent`).

The layout name is part of the saved game state (see "Saved game state"): the
shell tells it to the session with the action `view.layout`, and `--state`
brings it back. There are no layout options: the defaults apply.

### Saved game state

`LiveSession` writes the whole game state to a folder (`battlesight/state.py`):

| File | Content |
|---|---|
| `state.json` | `schema` 1, `saved_at`, `ui_layout`, `files`, teams and team lists, positions of copies, `models` and `model_locked`, `terrain_type`, `map_layout`, `opened` openings, light terrain poses, `wounds`, `scores`, `turn`, `crit_op`, `view` (switches, `frozen`, `minimap`), `snapshot` (bases and names), `selection` |
| `frame.png` | Camera frame of the snapshot. Restore detects the bases on it again, then sets the saved bases and names. |
| `empty_board.png` | Copy of the empty-board reference. |

- Action `state.save` (key `k`, button **Save state** in the Reference section): writes `data/saves/<date>_<time>_turn<n>/` (a number is added when the folder exists).
- Auto-save: each action that reaches `LiveSession.dispatch` writes the state to `data/saves/autosave-<date>-<time>/`, except `board.hover` and `state.save` (`live.NO_AUTOSAVE`). The folder name comes from the app start, so each run has its own folder and writes the same one all run. A write problem is a notice (once), not an error. The files are written through a temporary file, `state.json` last.
- Restore: `--state FOLDER` (a folder or its `state.json`). A bad state: exit 2 with the problem on stderr. A team or layout that is gone gives a notice and the restore goes on. The run writes its own new auto-save.
- Git ignores `data/saves/*`.

### Terrain types

Each folder `data/terrain/<type>/` is one terrain type: `terrain.toml`,
`maps/` and `pieces/`. `data/settings.toml` holds the general values. The
loader lays `terrain.toml` over it, key by key in each table, so a type can
change any general value. An unknown table or key is an error.

The live app has no option for the type: the "Terrain type" list selects it.
A change loads the config, the maps, the pieces and the empty-board reference
of the type, closes the snapshot and removes the board positions of the
operatives. Teams, wounds and score stay. When the app has positions, the
list needs the same choice a second time.

The app writes the choice to `data/last-terrain` (git-ignored). Without this
file, `default_terrain` of `data/settings.toml` applies.

`--terrain TYPE` (`enroll`, `gallery`, `image-pipeline`,
`tools/bench_bases.py`, `tools/bench_ident.py`, `tools/annotate_bases.py`):
the type folder. Default: the last choice. `map` takes the type from the
folder of the map file. `tools/bench_light.py` takes it from the
`<photo>.light.json` file, and reads the type file in the `--pieces` folder.

`--config FILE` names the settings file. A file with a `[board]` table holds
all values, and then no type file is laid over it unless `--terrain` is given.

The debug values come from `state["debug"]`: `tags`, `fit_max_mm`, `fps`
(smoothed, of `LiveSession.step`) and `detect_ms` (tag detection of the last
frame).

## `enroll`: gallery photos of one operative

```
uv run battlesight enroll --team NAME --operative NAME [--base-mm 32] [--wounds W] [--counts-as ORIGINAL] [--expendable | --not-expendable] [--default-copies N]
                          [--archetype ARCH ...] [--faction-counter TEXT]
                          [--operative-count N|N-M]
                          [--images PATH ...] [--reference FILE]
                          [--gallery-root data/teams]
                          [--source S] [--camera-file FILE] [--config FILE]
```

Adds crops of one operative to `data/teams/<team>/<operative>/` and its base
size to `data/teams/<team>/team.toml` (created when new). `--wounds W` (a
whole number, 1 or more) sets or replaces the maximum wounds of the operative
in `team.toml` at the start, before the first crop; a bad value gives exit
code 2 and no change. `--counts-as ORIGINAL` enrolls the operative as another
model of an operative that is in the gallery already (for example a model with
another paint or pose): it has its own folder and photos, and `counts_as =
"ORIGINAL"` in `team.toml`. It takes the base size, wounds, `expendable` and
`max` of the original (`--wounds` and `--expendable` with it, or another
`--base-mm`, give exit code 2). Identification scores an original and its
variants as one operative (best score), so the screen, the team list, wounds and
copy pairing show the original (`Gallery.canonical`, `Ident.photo_label` = the
variant with the best score, where an accepted name puts its photo). In
`team.toml`, `counts_as` can also be a list of names (for example
`["Bombard", "Breacher"]`): the variant counts as the first name of the list
that is in the team list. These originals must have the same base size. Only the
"Change operative" list (also after "Locate operative") and the inspector model
line show the variants, with their own scores (`state["candidates"]`); a choice
names the original, locks the model of the base's copy, and the photo goes to
the variant. The live app keeps the model of each copy (see "Models" above). `--default-copies N` sets `default_copies` (copies in a new team list, 0 to `max` of `team.toml`; a new operative has `max` 1; another value, or the option with a variant, gives exit code 2 and no change). `--expendable` sets `expendable = true` for the
operative in `team.toml` (`--not-expendable` removes it; without either option
the value stays). `--archetype ARCH ...` (one or more of `Infiltration`,
`"Seek and Destroy"`, `Recon`, `Security`; the keys of `[tac_ops]` in
`data/approved-ops-2025.toml`; quote a name with spaces) and
`--faction-counter TEXT` set the team values in `team.toml`: each replaces the
old value of the team (`--faction-counter ""` clears it).
`--operative-count N` or `N-M` (whole numbers, 1 or more, a range goes up) sets
`operative-count` the same way (`--operative-count ""` clears it). Other values give
exit code 2 and no change. Live: push
`space`. With exactly one base (of `--base-mm` or the size in `team.toml`)
the crop goes in at once; with more, click the base, or push `Esc` to leave the
choice without a crop (`Esc` outside the choice quits). Turn and move the model
between grabs: 10 to 20 crops from different places on the board (the
parallax changes the look near the edges). A crop with the same pixels as a
gallery photo of the operative is not saved (`ident.DuplicatePhoto`,
`ident.same_photo`): the banner tells the user to turn and move the model. Two
camera frames are never the same, so this stops only a second grab of one
image (`--images`). A name fix on `--image-source` adds no photo at all (`LiveSession.record_photos`). `tools/dedupe_gallery.py` removes copies that are in a gallery already. The live video is
top-down (adjusted perspective) when the board fits: `live.BoardTracker`, the
same tag detection, drift monitor and board fit as the live app, so the view
stays at the saved position while one or two cards are covered. `u` undoes the last crop, `v`
changes the view (top-down or camera), `q` quits. `e` uses the current frame as the empty-board
reference and writes it to `--reference` (default
`data/snapshots/<type>/empty_board.png`, the file that the live app also uses). The
frame must pass `corners` and `rectify`, else the app keeps the old reference
and says why. With a reference, each crop also gets a background crop: the same
square of the empty board at `<operative>/bg/<crop name>`
(`ident.background_path`). It does not depend on the reference file after the
grab. Without a reference there is no background crop and the banner says so.
`t` runs the leave-one-out check of `gallery` on
the loaded team and keeps a strip under the banner until the gallery changes:
the score, the two most frequent misses (`app.leave_one_out_text`) and the
operatives that need more photos (`app.weak_text`). All misses and one `weak:`
line for each such operative go to the Terminal (see `gallery`). The banner shows the camera frame size and the measured frame rate of the window.

Locate: `l` waits for a click on the centre of the base (a yellow `+` at the
pointer, `overlay.draw_crosshair`; an OpenCV window cannot change the mouse
cursor). The click runs the "Locate operative" search of the live app
(`pipeline.find_base_near`: relaxed search, base size of the operative when
known, centre within `ADD_RADIUS_MM` of the click) on the current frame, with
the board fit of the live view (`BoardTracker`, so a covered card does no
harm). A found base adds its crop at once (`u` undoes it); with none, the
mode stays on for another click. `Esc` or `space` stops it.

`space` first runs the normal search, with only the base size of the operative
when `team.toml` has one. The size is then known, so this search keeps the
radius of that size ("Base detection", known sizes). When that finds no base, a
second search runs (`BasesSearch.relaxed`): the same fixed-radius fit, the
thresholds are `bases.relaxed_*`, and the empty-board reference is not used. It is a guess, so it never adds a crop by itself: the user clicks a
yellow circle. It searches the full board, so the true base is less often in
the shown circles: then push `Esc` and use `l`.

When a corner card is not seen, a red strip
names the missing cards (`app.corner_warning`, `app._CornerCheck`).

`--images`: takes the crop from saved photos. A photo with no base or more
than one base of the size is skipped with a message. So is a photo that the
gallery has already. Exit 0 when at least one
crop was added, 1 when none, 2 on a bad input or name. A name must not be
empty, start with `.`, or hold `/`, `\` or `:`. A `--base-mm` that differs
from `team.toml` is an error.

## `gallery`: check the gallery

```
uv run battlesight gallery --team NAME [NAME2] [--gallery-root data/teams] [--config FILE]
```

Lists each operative with its base size and photo count. Then it checks each
photo against the rest of the gallery (leave-one-out, size limit on, no
one-to-one assignment) and prints the score and the misses (`A looked like
B`). Then one `weak:` line for each operative with 2 wrong photos or more that
are 10 % of its photos or more (`app.weak_operatives`), worst first: the wrong
count, the operatives it looks like, and the advice to add photos of it.

## `calibrate`: lens calibration

```
uv run battlesight calibrate [--source S] [--camera-file data/camera.toml]
                             [--images PATH [PATH ...]]
                             [--min-views 10]
```

Do this one time for each camera mode (resolution, lens, zoom). Without a
calibration, the app uses a nominal lens: focal length from `focal_35mm` in
`data/camera.toml` (default 24 mm), no distortion. That is good for phones that correct the
distortion in the phone, but a calibration is better.

1. Print the target: `uv run tools/make_charuco.py`. This writes
   `data/print/charuco.pdf` (A4 landscape, ChArUco 10 x 7, 25 mm squares).
   Print at 100 % or fit to page. The print size does not change the lens
   values (focal length, centre, distortion): they are in pixels and do not
   depend on the square size. The scale must be the same in both directions.
2. Glue the print to something flat and stiff.
3. Run the command with the same camera as for play. It uses the saved
   camera file (`--source` for another source).
4. Hold the target in the camera view. Green dots show the found corners.
   Push `space` to keep the view. Keep 10 to 20 views: the target at the
   centre, at each edge and corner of the frame, some tilted 20 to 40 deg.
5. Push `c`. The command calibrates and writes `[lens]` to the camera file.
   The other values in the file stay.

With `--images`, the command reads the views from image files or folders.
All images must have the same size.

| Option | Default | Meaning |
|---|---|---|
| `--images` | none | Image files or folders. Use them instead of the camera. |
| `--source` | from the camera file | Camera for this run. |
| `--camera-file` | `data/camera.toml` | Camera file. The camera values come from it, and the command writes `[lens]` to it. |
| `--min-views` | `10` | Fewest views with the target. The command always needs at least 3. |

The command prints the reprojection error (`rms`). Under 0.5 px is good.

Exit codes: `0` calibration written, `1` too few views, `2` bad input or no
camera.

The app uses `[lens]` only for frames with the same aspect ratio as the
calibration images. It scales it to other sizes with that aspect ratio (4K
calibration, 1080p frames). For other frames it uses the nominal lens.

## `image-pipeline`: saved photos

```
uv run battlesight image-pipeline PATH [PATH ...] [--config FILE] [--camera-file FILE]
                                  [--reference FILE] [--team NAME [NAME2]] [--gallery-root DIR]
                                  [--out DIR] [--json FILE|-] [--show] [-q]
```

The command always runs all stages.

`PATH` is an image file or a folder. For a folder, the command reads all
images directly in it (not in subfolders), in name order. Accepted types:
`.jpg`, `.jpeg`, `.png`, `.bmp`, `.tif`, `.tiff`, `.webp`. The command applies
the EXIF orientation of phone photos. A folder does not give `<name>.empty.*`
files: these are empty-board references. To run the stages on a reference,
use its file name as `PATH`.

| Option | Default | Meaning |
|---|---|---|
| `--config` | `data/settings.toml` | General settings (see "Terrain types"). |
| `--camera-file` | `data/camera.toml` | Camera file. Only the lens (`focal_35mm`, `[lens]`) is used. The photo tests do not read it: they always use the nominal 24 mm lens. |
| `--reference FILE` | none | Empty-board photo (terrain set up, no operatives) from the same camera and light. The `bases` stage then runs in reference mode for all images. An unreadable file, or one where `corners` or `rectify` fails, gives exit code 2. |
| `--team NAME [NAME2]` | all teams | One or two gallery teams for the `ident` stage. Without it the command uses every team folder in `--gallery-root` (a folder with a `team.toml` or operative folders). An unreadable gallery, or more than two names, gives exit code 2. |
| `--gallery-root` | `data/teams` | Folder with one folder per team. No team folder in it: the `ident` stage names nothing and the model does not load. Point it at an empty folder to skip the names. |
| `--out DIR` | none | Write `<name>.overlay.jpg`, one `<name>.<view>.jpg` per stage view, and `<name>.json` for each image to `DIR`. The command makes `DIR` if it does not exist. |
| `--json FILE` | none | Write one report for all images to `FILE`. Use `-` to write it to stdout. |
| `--show` | off | Show each overlay in a window. Push a key for the next image. Push `q` or `Esc` to stop. |
| `-q`, `--quiet` | off | Do not print a status line for each image. |

### Examples

Check all test photos:

```
uv run battlesight image-pipeline tests/images
```

Write overlays and JSON files to a folder:

```
uv run battlesight image-pipeline tests/images --out out/
```

`--out` writes `<name>.overlay.jpg` (camera frame with all overlays),
`<name>.rectified.jpg` (top-down board with the map grid, from the
`rectify` stage), `<name>.bases.jpg` (top-down board with the found bases),
and `<name>.json`.

Find the bases with an empty-board reference:

```
uv run battlesight image-pipeline game.jpg --reference empty.jpg --out out/
```

Send the report to another tool:

```
uv run battlesight image-pipeline shot.jpg --json - | jq '.images[0].stages.corners.data.board_corners_px'
```

Look at the overlays of one photo:

```
uv run battlesight image-pipeline shot.jpg --show
```

### Output

Each image gives one status line on stdout. With `--json -`, the status lines
go to stderr, so stdout holds only the JSON.

```
ok   tests/images/tomb-world-1.jpg  corners ok: 4/4 tags
FAIL tests/images/blank.png  corners FAIL: 0/4 tags, missing [0, 1, 2, 3]
```

Errors (file not found, file is not an image) go to stderr as `error: ...`.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | All stages passed on all images. |
| `1` | One or more stages failed on one or more images. All images were read. |
| `2` | An input is missing or is not an image, or no image was found. Bad options also give `2` (argparse). |

The command does all images before it stops, also after a failure. One bad
image does not stop the others.

### Stages

The pipeline runs the stages in a fixed order. Each stage uses the results of
the stages before it. When a stage fails, the command skips the stages after
it on that image.

| Stage | Priority | Passes when |
|---|---|---|
| `corners` | 1 | All four corner tags are found. |
| `rectify` | 2 | The board plane fits the 16 tag corners: the largest error is not more than `rectify.max_reproj_mm`. |
| `bases` | 3 | Always, when it runs (no bases is a valid result). Fails only when the reference has another image size. |
| `ident` | 4 | Always, when it runs. Without a gallery (no team folder) or with an empty gallery it names nothing. Views: `ident` (top-down image with names). |

Each new priority adds a stage to this list. The live app runs all stages
on `space` and the stages up to `bases` on `b` (`Pipeline.analyze(...,
until=...)`).

### JSON report

The `--json` report:

```json
{
  "schema": 1,
  "config": "data/settings.toml",
  "stages": ["corners", "rectify", "bases"],
  "reference": null,
  "teams": ["Raveners"],
  "ok": true,
  "errors": [],
  "images": [ /* one image report for each image */ ]
}
```

One image report (also the content of `<name>.json` from `--out`):

```json
{
  "schema": 1,
  "source": "tests/images/tomb-world-1.jpg",
  "size": [3072, 4096],
  "ok": true,
  "stages": {
    "corners": {
      "ok": true,
      "skipped": false,
      "message": "4/4 tags",
      "ms": 210.4,
      "data": {
        "tags": {
          "0": {"corner": "top-left", "corners_px": [[x, y], ...], "side_px": 158.0}
        },
        "missing": [],
        "board_corners_px": [[x, y], [x, y], [x, y], [x, y]]
      }
    }
  }
}
```

| Field | Meaning |
|---|---|
| `reference` | Path of the `--reference` file, or `null`. Only in the combined report. |
| `teams` | Gallery teams that the `ident` stage used, or `null` without a gallery. Only in the combined report. |
| `schema` | Report format version. It increases when a field changes or is removed. A new stage or a new field in `data` does not change it. |
| `size` | Image `[width, height]` in pixels, after the EXIF rotation. |
| `ok` | `true` when all stages in the report passed. |
| `stages.<name>.skipped` | `true` when an earlier stage failed. |
| `stages.<name>.ms` | Run time of the stage. Do not compare it in tests. |
| `stages.<name>.data` | Results of the stage. Each stage has its own fields. |

Fields of the `corners` stage:

| Field | Meaning |
|---|---|
| `tags` | Found tags by id: board corner name, the four tag corners in pixels (tag order TL, TR, BR, BL), mean edge length in pixels. |
| `missing` | Ids of the tags that were not found. |
| `board_corners_px` | Board corners in pixels, order TL, TR, BR, BL. `null` for a corner without a tag. |

Fields of the `rectify` stage:

| Field | Meaning |
|---|---|
| `lens` | Lens in use: `source` (`calibrated` or `nominal`), image `size`, `fx`, `fy`, `cx`, `cy` in pixels, `dist` (OpenCV k1 k2 p1 p2 k3), `rms_px` of the calibration. |
| `H_mm_to_px` | 3 x 3 homography from board mm on the play surface to undistorted image pixels. Apply the lens distortion after it to get frame pixels. |
| `reproj_rms_mm`, `reproj_max_mm` | Fit error of the 16 tag corners, in mm. A large value means a tag card is off its corner, a tag is printed at the wrong size, or the board size in the config is wrong. |
| `camera_mm` | Camera centre: x and y in board mm, height above the table in mm. |
| `thickness_mm`, `surface_scale` | Board thickness from the config, and the scale it gives about the camera nadir (1.0 for thickness 0). |
| `board_corners_px` | Play surface corners in frame pixels, order TL, TR, BR, BL. |
| `rectified` | Top-down image: `px_per_mm`, `margin_mm` (table around the board), `size` in pixels. |
| `edges` | The board edges found in the top-down image, by name (`top`, `right`, `bottom`, `left`). `offset_mm`: distance from the nominal edge at its midpoint, positive into the board. `angle_deg`: tilt. `n`: samples used, `rms_mm`: fit error. `null` when not found. |
| `corner_angles_deg` | Board corner angles TL, TR, BR, BL from the found edges. `null` when an edge is missing. |
| `grid_lines` | Only with `grid.printed = true`. Offsets in mm of the printed grid lines from their nominal places: `x` for the vertical lines (left to right), `y` for the horizontal lines (top to bottom). Positive = right or down. `null` for a line that is hidden too much (under 10 samples, or the samples do not agree). Dark edges of walls and models do not count as samples: the board must be the same on both sides of the line. |

The edge and grid offsets are checks. They do not make the stage fail. A
large edge offset means the board is not on the L lines of the cards (the
board slid, or the board size in the config is wrong).

Fields of the `bases` stage:

| Field | Meaning |
|---|---|
| `mode` | `reference` (an empty-board reference is set) or `single_frame`. |
| `px_per_mm` | Scale of the top-down image for the circle fit (`bases.px_per_mm`). |
| `diameters_mm` | The size classes of the search: the base sizes of the teams when they are known ("Base detection", known sizes), else the config values. |
| `changed_fraction` | With a reference: part of the board that differs from the reference (after alignment and light match). A value near 1 means other light or a moved camera: take the reference again. `null` without a reference. |
| `reference` | With a reference: `align` (`dx_mm`, `dy_mm` at the image centre, `angle_deg`, `ok`; `null` when off), `light` (median L change given to the reference; `null` when off), `stale` (reasons: `camera size ...`, `camera moved N mm`, `light changed +N`, `changed area N%`), `fallback` (true: more than `bases.stale_changed` changed, the search ran without the reference and `mode` is `single_frame`), `changed_fraction`. `null` without a reference. |
| `bases` | Found bases, best rim coverage first. Each: `center_mm` (board mm), `center_px` (frame pixels), `diameter_mm` (size class), `fit_diameter_mm` (free circle fit before the class was chosen), `coverage` (0..1, part of the rim that supports the fit), `rms_mm` (fit residual), `contrast` (median Lab L step from the rim to the board). |

Fields of the `ident` stage:

| Field | Meaning |
|---|---|
| `teams` | Gallery teams, or `null` without a gallery. |
| `model` | Embedder (`ident.model`). |
| `gallery_photos` | Number of gallery crops. |
| `masked` | Number of bases compared with a masked crop (only with a gallery that has photos). |
| `reuse` | One entry per base: `reused` (the base kept the scores of the last identification of the run, no embedding), `reason` (`not moved`, `moved`, `crop changed`, `new base`, `no earlier result`), `moved_mm` (distance to the nearest earlier base of the same size, `null` when none), `diff` (crop difference 0..1, `null` when not compared). Only a run with several calls (live app) can reuse; one `image-pipeline` call always reads every base. |
| `embed_ms` | Time of the masks and the embedding of the bases that were read, in ms. |
| `bases` | One entry per found base, in the order of the `bases` stage: `center_mm`, `diameter_mm`, `label` (`<team>/<operative>` or `null` = unknown), `score` (mean cosine similarity of the `top_k` best gallery photos), `margin` (score minus the best other allowed name; negative when the assignment took a second choice; `null` when there is no other), `sure`, `confirmed`, `candidates` (up to 5 `[label, score]`, best first, only operatives of this base size). |

## Operative identity

`src/battlesight/ident.py`, stage `ident`. Plan priority 4. Detection and
identity stay separate: the stage only reads the bases of the `bases` stage.

1. Crop: square around the base in the bases image (`bases.px_per_mm`). The
   gallery keeps the crop with 40 mm of board on each side
   (`STORE_PAD_MM`). The model input is the centre square of base diameter +
   2 x `crop_pad_mm`, at `input_px`, grey outside the inscribed circle.
2. Embedding: DINOv2 (`model`, Hugging Face name; the first run downloads it
   to `~/.cache/huggingface`). Class token and mean patch token, each L2
   normalised, joined. Runs on Apple MPS when available. About 80 to 90 ms
   for 10 bases on an M4 Pro. `model = "color-hist"` is a colour histogram
   without ML, for the tests.
3. Gallery: `data/teams/<team>/team.toml` (`[operatives."Name"]`,
   `base_mm`, optional `expendable = true` (default false, `Operative.expendable`), optional `wounds` = maximum wounds for the live game state, not
   used by the identification; optional `max` = copies that a team can
   field (whole number, 1 or more, default 1, `Operative.max`,
   `ident.read_copies`; an operative name must not hold `#`); team values before the first table: `archetype`
   = list of archetype names from `data/approved-ops-2025.toml` (a team
   has one or more, usually two), optional `faction-counter` = string, optional
   `operative-count` = whole number (`5`) or range as text (`"4-6"`); read by
   `ident.read_team_info`, kept by every rewrite of the file). The order of
   the operative tables is the order of the team lists (`team_operatives`:
   file order, then operative folders that the file does not list, sorted);
   a rewrite keeps it and adds a new operative at the end. `data/teams/<team>/<operative>/*.png` crops. Each crop is
   embedded at `rotations` angles. `embeddings.npz` in the team folder caches
   the embeddings by file name and change time, with a key of the model and
   the crop values; a change of these values embeds all crops again. Git
   ignores the cache. `<operative>/bg/` holds the optional empty-board crop of
   each photo, from `enroll` or a name fix with a reference.
4. Score: per operative, the best rotation of each photo, then the mean of
   the `top_k` best photos. Only operatives whose `base_mm` is the size class
   of the base. One-to-one assignment (Hungarian, `scipy`) because each
   operative is on the board at most once. Score under `min_score`: unknown.
5. Fixes: `LabelSession` (no window calls, unit tested) holds the snapshot.
   A chosen name adds the crop to the gallery at once.
6. Mask (`ident.mask = true`, `mask_crop`): grey on all pixels that are not the
   operative, from the difference between a stored crop and its empty-board
   crop (`circles.foreground_mask`). Close gaps of 3 mm, cut out other found
   bases, always keep the base disc, keep only the part joined to the base,
   fill holes. No mask for a crop (`None`) when under `mask_min_base` of the
   base disc changed (the "empty" photo shows the operative) or when the kept
   part is over `mask_max_fraction` of the crop circle (light change, old
   photo). Gallery: each photo has raw and masked embeddings (`Gallery.view_emb`,
   `masked_emb`; both in the cache, NaN rows = no mask). Game: a base with a
   usable mask compares masked crops with `masked_emb`, other bases compare
   full crops with `view_emb`. No reference in the game, or an operative with
   gallery photos but no masked photo (`Gallery.can_mask` false): full crops
   for all bases. `leave_one_out` follows the same rule. Masked crops share
   more grey, so scores can be higher than with full crops: `min_score` and
   `min_margin` are not tuned for masks yet.

`[ident]` in `data/settings.toml`:

| Key | Default | Meaning |
|---|---|---|
| `model` | `facebook/dinov2-small` | Hugging Face model, or `color-hist`. |
| `crop_pad_mm` | 25 | Board around the base in the model input, each side, at most 40. The model body leans out of the base by parallax (up to about 19 mm at a board corner). |
| `input_px` | 224 | Model input size. A multiple of 14 for DINOv2. |
| `rotations` | 8 | Angles per gallery crop. |
| `top_k` | 3 | Gallery photos per operative in the score. |
| `min_score` | 0.5 | Unknown under this score. |
| `min_margin` | 0.03 | Unsure under this lead over the second name. |
| `mask` | `false` (`true` in `data/settings.toml`) | Use the mask of step 6. `false`: full crops only. A change embeds all crops again. |
| `mask_threshold` | 25.0 | Lab colour distance from the empty board that counts as foreground. |
| `mask_min_base` | 0.25 | No mask under this changed part of the base disc. |
| `mask_max_fraction` | 0.6 | No mask over this kept part of the crop circle. |
| `reuse_move_mm` | 2.0 | "Identify all": a base that moved less than this since the last identification of the run may keep its scores. |
| `reuse_crop_diff` | 0.03 | ... when its crop changed less than this (mean grey difference of the model input at 48 px, 0..1). 0 = read every base again. |

First check on the two test photos (no real gallery yet, each found base
enrolled as its own operative): the board around the base makes crops of
different operatives similar (cosine 0.5 to 0.87), and one model in both
photos scored 0.75. The done test (9 of 10 right) needs a gallery of 10 to
20 crops per operative from the real camera, and a labelled game photo
(`docs/testing.md`). Tune `crop_pad_mm`, `top_k`, `min_score` with it.

## Base detection

`src/battlesight/circles.py`, plan priority 3. Geometry only, no training.
The stage warps the frame to a top-down image at `bases.px_per_mm` (default
4 px per mm, the camera gives about 3.5 to 4) with a 5 mm border. Then:

1. With a reference: Lab distance to the reference image (warped the same
   way from its own tags), blur, threshold `bases.diff_threshold`. Centres
   must lie near changed pixels, and `bases.min_foreground` of the base disc
   must be changed. Before the comparison (`pipeline.prepare_reference`):
   - "Align reference" (`bases.align_reference`): ECC, Euclidean motion,
     coarse (0.5 px per mm) to fine (2 px per mm), board pixels only
     (`circles.align_reference`). A move over `bases.align_max_mm` is not
     used. The comparison then counts a colour as the same when it lies
     between the lowest and highest reference value within
     `bases.align_tolerance_mm` (`foreground_mask(tolerance_px=...)`): wall
     edges that the camera sees from a new place do not count.
   - "Match light" (`bases.normalize_light`): per Lab channel, the local
     median of the frame minus that of the reference (window
     `bases.light_window_mm`, cells of 4 mm) is added to the reference
     (`circles.normalize_light`).
   - Fallback: when more than `bases.stale_changed` of the board changed, the
     reference adds false bases and hides nothing: the search runs again
     without it (`reference.fallback`).
   The ident stage takes its background crops from the same prepared
   reference (`pipeline.used_reference`, scratch `reference_used`).
2. Proposals: each strong edge pixel with a dark band inside (at 0.5 and
   1.0 mm) and lighter board outside (at 1.25 mm) votes for the centre one
   radius inward along its gradient, for each diameter. The peaks of the
   vote maps are the proposals (`max_proposals` per diameter).
3. Verification: 120 rays from the proposal. On each ray the rim edge is the
   strongest dark-to-light step within 3.5 mm of the radius that passes the
   rim test: `outer - rim > bases.min_contrast` and
   `rim < bases.rim_ratio * outer`. A robust free circle fit gives the centre
   and the fitted diameter. Three rounds, each with rays from the new centre.
4. Class: the nearest diameter in `bases.diameters_mm`, when it is within
   `bases.diameter_tol_mm`. A last fit with the class radius gives the
   centre. `coverage` is the part of the 120 rays with an edge within 1 mm
   of that circle. It must be at least `bases.min_coverage`.
5. Overlapping circles: the best coverage wins. Bases can touch, so two
   circles overlap when their centres are closer than 0.8 times the sum of
   the radii.

The diameter is the bottom of the base, where it touches the board. The
bottom edge lies on the play surface, so the rectify homography maps it
without parallax. The top of the base is smaller and higher; the rim test
uses only the dark bevel next to the bottom edge. On the far side of a base
at a board corner (about 35 deg view angle) the top edge can hide the
bottom edge by about 0.5 mm.

Known sizes. The stage knows the base sizes on the board when it has a
roster: `Pipeline(roster=...)` or `set_roster`, else the sizes of the gallery
operatives (`Gallery.base_sizes`, from `team.toml`), else the one size of an
`enroll` search. The live app sets the roster from the team files at the start
(`ident.roster_sizes`), so the `b` key has it before the gallery loads. An
operative with no size in `team.toml` gives no roster. With known sizes
(`pipeline.detect_bases`):

- Only these sizes are searched. A base of another size is not found. On the
  test photos this removes 8 of 10 false bases (no team there has 25, 28 or
  50 mm bases).
- Steps 3 and 4 keep the radius of each size from the start
  (`circles._verify_fixed`). A free fit goes to the model or its shadow when
  a part of the rim is hidden: 7 of the 9 missed bases of the test photos have
  a fixed-radius fit with a coverage of 0.41 to 0.52, less than 1.1 mm off.
- With a reference too, the coverage limit is `bases.reference_min_coverage`
  (0.4). The changed area then stops the false circles. Without a reference
  this value gives 20 to 30 false bases on a photo, so `min_coverage` stays.

Without known sizes the fit is free, as in steps 3 and 4: sizes that are 3 mm
apart cannot be told apart with a fixed radius.

Single-frame mode (no reference) also finds round things with a dark rim:
tokens with a dark ring, round barricades, holes in a wall grating. Bases
with less than `min_coverage` of the rim visible (a model or a wall over
it) are not reported. Reference mode removes the static ones. Plan section
9 has the results on the test photos. `tools/bench_bases.py` (below)
measures them.

`[bases]` in `data/settings.toml`:

| Key | Default | Meaning |
|---|---|---|
| `diameters_mm` | `[25, 28, 32, 40, 50]` | Size classes, base bottom. |
| `px_per_mm` | `4.0` | Scale of the top-down image for the fit. |
| `diameter_tol_mm` | `3.0` | Largest distance of the fitted diameter from a class. |
| `min_coverage` | `0.5` | Smallest visible part of the rim. |
| `min_contrast` | `12.0` | Smallest Lab L step (0..255) from the rim band to the board. |
| `rim_ratio` | `0.75` | Rim band L at most this part of the board L outside. |
| `diff_threshold` | `25.0` | Reference mode: Lab distance that counts as changed. |
| `min_foreground` | `0.25` | Reference mode: changed part of the base disc. |
| `reference_min_coverage` | `0.4` | `min_coverage` in reference mode with known base sizes. |
| `align_reference` | `true` | Start value of the live switch "Align reference". |
| `normalize_light` | `true` | Start value of the live switch "Match light". |
| `align_max_mm` | `8.0` | Largest alignment move (with the turn at the image edge) that is used. |
| `align_tolerance_mm` | `1.0` | With alignment: colour tolerance radius of the comparison. |
| `light_window_mm` | `100.0` | Window of the local light match. |
| `stale_move_mm` | `10.0` | Stale reference: camera centre moved this far since the reference. |
| `stale_light` | `8.0` | Stale reference: board lightness (Lab L) changed this much. |
| `stale_changed` | `0.15` | Stale reference: this part of the board changed; the search runs without the reference. |
| `relaxed_min_coverage` | `0.3` | `enroll` second search: `min_coverage`. |
| `relaxed_min_contrast` | `6.0` | `enroll` second search: `min_contrast`. |
| `relaxed_rim_ratio` | `0.9` | `enroll` second search: `rim_ratio`. |
| `relaxed_max_found` | `5` | `enroll` second search: most circles shown, best coverage first. |

`[tokens]` in `data/settings.toml` ("Locate token", `pipeline.find_token_near`):

| Key | Default | Meaning |
|---|---|---|
| `diameter_mm` | `20.0` | Diameter of every token. |
| `search_mm` | `15.0` | The token centre must lie this near to the click. |
| `min_coverage` | `0.5` | Smallest visible part of the token edge. |
| `min_contrast` | `12.0` | Smallest Lab L step (0..255) from the token edge to the board. |
| `min_arc` | `0.3` | Longest unbroken part of the token edge (`CircleParams.min_arc`). The board print gives edge support in short pieces only. |

The token search uses `circles.CircleParams.any_polarity`: one fixed-radius
fit for a dark edge inside (like a base rim) and one for a light face inside,
the better one counts. Only the edge sample 0.5 mm inside counts, and the edge
search band is `pipeline.TOKEN_BAND_MM` (1.5 mm), so a light face inside a
thin dark ring does not pull the fit inward. `rim_ratio` is
`bases.relaxed_rim_ratio`. With an empty-board reference, the search first
needs `bases.min_foreground` of the disc changed; with no result, it searches
again without the reference. A circle that overlaps a known base or token by
more than `pipeline.TOKEN_OVERLAP_MM` does not count. Of the rest, the best
edge coverage wins.

## Map grid

The grid that `rectify` and the overlays draw depends on the map. Set it in
the `[grid]` section of `terrain.toml` of the type. All values are in board mm.

| Map | Grid | Config |
|---|---|---|
| Tomb World | 7 x 6 printed sections inside a 12 mm margin. Each section is 97 mm. An inch grid does not agree with the print. | `margin_mm = 12.0`, `sections = [7, 6]`, `printed = true` |
| Volkus | 1 in squares from the board edge. | `margin_mm = 0.0`, `pitch_mm = 25.4`, no `sections` |

| Key | Default | Meaning |
|---|---|---|
| `margin_mm` | `0.0` | Distance from each board edge to the first grid line. |
| `sections` | none | `[nx, ny]`: split the space inside the margin into nx by ny equal sections. The lines include both margin lines. |
| `pitch_mm` | `25.4` | Line spacing when `sections` is not set. The lines start at the margin. |
| `printed` | `false` | The grid lines are printed on the board. The `rectify` stage then finds them in the top-down image and reports `grid_lines`: a check of the rectification that does not use the tags. |

The Tomb World values come from the test photos: the thick section lines are
12 mm from each edge of a 703 x 606 mm board, (703 - 24) / 7 = (606 - 24) /
6 = 97 mm apart. For a new map, find the lines in `out/<name>.rectified.jpg`
and set the margin and sections or pitch.

## Terrain maps

`terrain.py` reads map files: one layout of one terrain type per file, in
`data/terrain/<type>/maps/<layout>.toml` (committed). An agent writes them
from a photo of the layout card with the project skill
`.claude/skills/record-map/` (reading rules there). No detection code.

The live app has no key and no option for maps. `MapPicker` (`ui/parts.py`)
at the top of the panel of each layout sends `map.terrain_type` and
`map.layout` (`name = None` = no layout); `view.terrain` ("Layout", on at
the start) shows or hides walls, pillars, openings, discs and light terrain; `view.zones`
("Drop zones", off at the start) shows or hides the zones; `view.keys`
("Terrain keys", off at the start) shows or hides the wall keys (above a
horizontal wall, right of a vertical wall), `T` on each pad and `C1`.. on
each light terrain piece. `view.minimap` ("Minimap" radio button, off at the start, no
key; "Live" or "Snapshot" ends it) shows a drawn board in place of the camera image
(`LiveSession._render_minimap`): the layout (also with "Layout" off), the
grid when "Grid" is on, a full disc for each base of the last snapshot (team
colour, grey without a name), names in the middle of the disc, larger
(`draw_idents(inside=True)`; on the camera image they are under the base), health bars and the selection with its
measurements. It has the size and scale of the top-down view, so clicks and
`position_px` work the same. It covers the live video and the snapshot:
`state["mode"]` does not change, `state["minimap"]` is true. It shows also
while the camera is down. It goes off when no layout is left. All four are
enabled only with a
layout. State: `terrain_types`, `terrain_type`, `map_layouts`, `map_layout`,
`terrain`, `zones`, `keys`. A bad file gives a notice, never a stop. `overlay.draw_terrain`
draws the shapes in the live view, both views, and the snapshot.

### File format

```toml
schema = 1
name = "Layout 6"            # shown in the "Layout" list
terrain = "Tomb World"       # shown in the "Terrain type" list
source = "layout card 6, photo"

pillars = [[0, 1], [1, 1], [3, 1], [4, 1]]   # grid points
wall_ends = [[6, 3]]         # half pillar, past the end of its one wall

[[wall]]
key = "A1"                   # wall label on the card: A1..A4 (2 grid), B1..B4 (1 grid)
from = [3, 1]                # pillar centres
to = [5, 1]
opening = true               # hexagon marker next to the wall; A1, B2: breach point, others: hatchway
opening_at = [4.5, 1]        # needed when a pillar is at the wall middle

[[objective]]
at = [5, 2]                  # or at_mm = [x, y] in board mm

[[teleporter]]
at = [2, 2.5]

[[zone]]
name = "grey"                # "grey" | "orange" (fill colour)
from = [0, 0]                # top-left grid point
to = [7, 1]                  # bottom-right; a side on an outer grid line goes to the board edge

[[light]]
key = "C2"                   # light terrain label on the card, a key of [terrain] light_mm
at = [5, 4]                  # centre; or at_mm = [x, y]
long = "y"                   # board axis of the long side: "x" (default) or "y"

[[light]]                    # light terrain of no known type (Gallowdark): a bounding box
size_mm = [62, 48]           # width along x, height along y; no key, no long
at_mm = [350, 120]

# WTC ITD only
split_slash = [[4, 1]]       # pillars whose halves meet on a "/" line, as the card shows it
split_backslash = [[2, 1]]   # pillars with a "\" line

[[heavy]]                    # heavy standalone terrain, a key of [terrain] heavy_mm
key = "C1"
at = [3.5, 2]                # centre; or at_mm = [x, y]
long = "x"

[[stub]]                     # wall part out of a pillar face, a key of [terrain] stub_mm = [length, thickness]
key = "C2"                   # C4, C5 heavy ([terrain] heavy_stubs); C2, C3, "pipe" light
at = [2, 3]                  # the pillar
dir = "right"                # "right" | "left" | "up" | "down"

[[top_pipe]]                 # pipe on top of the walls between two pillars; no effect on the game
from = [2, 1]
to = [4, 1]
```

WTC ITD items: heavy terrain blocks a move and makes a target obscured or in
cover; a heavy stub the same; a light stub blocks a move and gives cover
only. A measurement goes through all of them. Pillar splits and top pipes
show only with "Terrain keys". `load_map` also raises `MapError` for an
unknown heavy or stub key, a stub not at a pillar or along a wall of its
pillar, two stubs in one direction, a split or top pipe end with no pillar,
or a top pipe that is not horizontal or vertical.

Light terrain (`C1`..`C5`) is the footprint of the card symbol (rectangle,
C1 an octagon), not the real outline of the piece. Light terrain with
`size_mm` and no `key` is a box with no label. It is drawn only: it is
not in `walls.obstacles`, so it has no effect on measurement around walls or
on movement.

A grid point `[col, row]` is an intersection of the `[grid]` lines (index
from 0, steps of 0.5; Tomb World col 0..7, row 0..6). `at_mm` is board mm.

`load_map` raises `MapError` when: the schema is not 1, `name` or `terrain`
is missing, a key is unknown, a point is not on the half grid or is outside
the grid or board, a wall is not horizontal or vertical, a wall `key` is not
`A<n>` or `B<n>`, an A wall is not 2 grid or a B wall not 1 grid long, an A
wall (except `no_middle_pillar`) has no middle pillar or another wall has
one, `opening` is not true or false, `opening_at` is given with no opening, two walls are the same, a wall end has no pillar or wall end, a
wall end touches not exactly 1 wall, two pillars share a point, a pillar
inside a wall is not at its middle, an opening of a wall with a middle pillar
has no `opening_at`, `opening_at` is not the centre between two pillars, a
zone has `from` not top-left of `to`, a light `key` is not in
`[terrain] light_mm`, `long` is not `"x"` or `"y"`, a light footprint goes
more than 1 mm over the board edge.

### Shapes and `[terrain]` sizes

`shapes(map, cfg)` gives the footprints in board mm, with the sizes of
`[terrain]` in `terrain.toml` of the type:

| Key | Default | Shape |
|---|---|---|
| `wall_keys` | `{ A = 2, B = 1 }` | Wall key letters and their length in grid sections (1 or 2). |
| `wall_mm` | `4.0` | Wall: rectangle pillar centre to pillar centre, this thick. |
| `pillar_mm` | `13.0` | Pillar: square on the grid point. |
| `wall_end_mm` | `6.5` | Wall end: `pillar_mm` across the wall, this along it, from the point away from the wall (it adds to the wall length). |
| `hatchway_width_mm`, `hatchway_depth_mm` | `31.0`, `10.0` | Hatchway: at the opening centre, width along the wall. |
| `breach_long_mm`, `breach_short_mm` | `31.0`, `31.0` | Breach point on a 2-grid (A1) or 1-grid (B2) wall, as thick as the wall. |
| `objective_mm` | `40.0` | Objective marker diameter. In `[markers]` of `data/settings.toml`. |
| `breach_walls` | `["A1", "B2"]` | Wall keys whose opening is a breach point; the opening of another wall is a hatchway. |
| `no_middle_pillar` | `["A2"]` | A walls with no pillar at the middle. |
| `objective_range_mm` | `25.4` | Dashed circle this far from the marker edge (1 in), shape `objective_range`. In `[markers]`. |
| `teleporter_mm` | `60.0` | Teleporter pad diameter. |
| `light_mm` | `{}` | Light terrain: `[long, short]` or `[long, short, corner cut]` in mm. A corner cut gives an octagon. Shape `light` (half see-through dark fill), key `light_key`. |

### Light terrain pieces

A piece file `data/terrain/<type>/pieces/<key>.toml` holds the real outline of
one light terrain piece (`<folder>` = the folder name of the map files, for
example `tomb-world`). An agent writes it with the skill `record-terrain`.

```toml
schema = 1
key = "C1"
source = "c1.jpg"
outline_mm = [[-38.2, -20.1], [-30.5, -29.8]]   # 3 or more points
```

The outline is a polygon in the piece frame: origin = centre of its bounding
box, x = long side. `terrain.pieces_for(map)` loads the folder of a map;
a bad file gives a problem text and is not used. With a piece file and a
pose `poses[k] = (centre mm, angle)` for light item `k`,
`shapes(map, cfg, pieces, poses)` gives the outline at that pose
(`Shape.located`, drawn as a narrow line in the wall colour) in place of
the card symbol. A positive angle is clockwise on the screen (`Piece.at`).
The `map` command draws each recorded outline at the card pose.

Skill `record-terrain` (`.claude/skills/record-terrain/`): the user gives a
photo of the underside of the piece (the footprint rim is fully in view
there), the key, and the measured length and width in mm. The agent traces
the outer edge of the rim in photo pixels and checks it on zoomed views. Its
helper `outline.py`:

| Command | Use |
|---|---|
| `view PHOTO --out IMG [--points FILE] [--box X0 Y0 X1 Y1] [--no-grid]` | The photo (or a part) with a grid in photo pixels and the outline with point numbers. |
| `suggest PHOTO --out FILE` | First outline: the largest area that is not the table colour (Lab distance, Otsu) and does not touch the photo edge. |
| `simplify FILE --length MM --out FILE [--tolerance-mm 0.2]` | Fewer points (Douglas-Peucker): removes each point within the tolerance of the new line. Scale from the long side of the outline box and the length. Point order stays. |
| `save FILE --key C2 --length MM --width MM [--source NAME] [--terrain tomb-world] [--root data/terrain] [--check IMG]` | Write the piece file. |

`save` finds the piece frame: the angle, within 20 degrees of the photo
axes, where the sizes of the outline along and across the frame agree best
with length : width (a minimum area rectangle is not used: one long slanted
edge turns it away from the direction in which a person measures; on the
C2 piece that gave a 9.6 % scale difference for a correct outline). One
scale for both axes (mean of the length scale and the width scale), the
sign of x changes (the underside is the mirror image of the view from
above), the origin goes to the bounding box centre. A scale difference
above 3 % at the best angle gives a warning, above 8 % exit 1 (bad
outline, wrong size, camera tilt). The command also prints the scale range
of all frame angles that agree equally. Exit 2: bad input. The points file
is a JSON list of `[x, y]`. `view --no-grid` draws only marks at the edge.

"Identify all terrain" (action `light.locate`, enabled with a layout that has a
light item with a piece file) finds the pieces on the board
(`lightfit.locate`): each light item with a piece file and no pose yet. The
image is the top-down image of the snapshot while it is on the screen, else
of the newest frame. A snapshot does not search the terrain. The search
uses only the outline and the edges of the image, not the colour of the
piece (each owner paints differently):

1. Edge maps at 2 px per mm of the card rectangle plus `margin_mm`: Canny
   edges of each Lab channel after a blur of 1 px, in 12 direction
   classes, each grown by 0.75 mm. The high Canny threshold of a channel is
   the 90th percentile of its gradient (|gx| + |gy|) in this area, at least
   30; the low one is 0.4 of it. So a dark piece on the dark board and a
   blurred photo also give edges (fixed thresholds 60 and 150 lost them).
2. Raw score of a pose: the part of the outline points that are on an edge
   of their direction class (or a class next to it).
3. Coarse pass: all angles in 4 degree steps, positions in 1 mm steps, only
   poses with the outline in the card rectangle plus `margin_mm`. Fine pass
   around the best: 0.5 degrees and 0.5 mm.
4. Score = (best - median of the best of each angle) / (1 - median). A
   piece with much detail has edges everywhere; the median takes that
   level out.

No parallax correction. `[light]` in `data/settings.toml`:

| Key | Default | Use |
|---|---|---|
| `margin_mm` | `20.0` | The footprint of a piece is in its rectangle on the layout card, plus this on each side. |
| `min_score` | `0.47` | A score under this: the piece is not found, the card symbol stays. |
| `min_margin` | `0.05` | "Locate terrain": the score of the best piece must be this much above the next piece. |

"Locate terrain" (action `light.locate_at`, enabled with a piece file of the
terrain type, also with no layout; `state["locating_light"]`, `Esc` stops
it): the next left click is on a piece. While it waits, the inspector shows
the same page as "Locate operative": what to click and the board under the
pointer with a cross (`LiveFrame.crop`, `_aim_crop`, the largest piece file
plus 16 mm each side), cut from the top-down image taken at the start (the
snapshot, else the frame then); the click searches that image. `lightfit.locate_at` searches each
piece file of the terrain type (`state["light_files"]`, loaded with the
terrain type) with the same `lightfit.locate`, but only at poses with the
click in the outline (`hold_mm`), in a square of twice the largest outline
radius each side of the click. Without this, a strong edge next to the
piece (an objective ring, a base) took the search away from the clicked
piece. A piece is found with a score of `min_score` or more. The found
piece with the best score must be `min_margin` above the next found piece.
Else nothing changes and a notice tells why ("no light terrain piece found
there" or "not sure: C2 or C4"); the score of each piece goes to standard
output. The click ends the mode. With a layout the pose goes to the
nearest light item of that key with no pose; else, and with no layout, the
piece is a piece of its own (`LiveSession.loose_light`, after the layout
items in `state["light"]`; "Remove ID" takes it away). A click on an
identified piece does nothing. A layout load or change drops all poses and
these pieces.

"Identify terrain here" (action `light.locate_here`, in the inspector of a
selected card symbol, enabled with a piece file of the terrain type): the
same search (`LiveSession._locate_light_mm`) at the centre of the card
symbol, not a click. The found piece is then selected. The inspector of an
identified piece shows its image (`LiveFrame.crop`, `_light_crop`): the
outline bounding box, square, with 16 mm of board each side, from the
snapshot while it is on the screen, else from the frame at the selection.
A card symbol with an identified piece on it (the centre of one in the
other; for example a piece of another key, or a piece of "Locate terrain")
is `covered` (`terrain.Shape.covered`, `LiveSession._cover_card_symbols`):
the symbol and its key are not drawn, a click does not select it, and it
gives no cover.

Measured with `tools/bench_light.py` on the 5 test photos with a
`<name>.light.json` (21 pieces, all 5 piece files, 23 points with no piece:
bases, markers, prints, walls, bare board; `docs/testing.md`), 2026-11-17:

| | Before | Now |
|---|---|---|
| "Locate terrain", click at the centre | 16 of 21 | 21 of 21 |
| "Locate terrain", clicks 7 mm from the centre | about 61 of 84 | 84 of 84 |
| "Locate terrain", wrong key | 0 | 0 |
| "Locate terrain", click with no piece: a piece found | 1 of 23 | 1 of 23 |
| "Identify all terrain", card-sized square | 17 of 21 | 21 of 21 |
| "Identify all terrain", no piece there: found | 0 of 115 | 3 of 115 |

The misses before: dark or blurred pieces (scores 0.31 to 0.44 at the right
pose) and a C4 next to an objective marker (the search went to the
marker). The false find of "Locate terrain" is a pink cut-out frame that
is no light terrain; the 3 of "Identify all terrain" are at 0.47 to 0.52 on
bases. Rejected: a tolerance only to the outside of the outline (a high
piece leans out in the top-down image): it matched everything; a colour
contrast across the outline: bases and markers have the same. About 0.4 s
per piece file and click.

Other actions: `view.light` ("Light terrain", on at the start, enabled with
a layout or a located piece: shows the card symbols, the outlines and the light terrain keys),
a left click on a piece selects it (`state["selected_light"]`),
`light.remove` ("Remove ID", enabled for a selected piece with a pose: back
to the card symbol; "Identify all terrain" searches it again). State: `light` =
list of `{index, key, center_mm, angle_deg, located, outline}` (`outline`:
it has a piece file), `selected_light`, `light_can_locate`, `light_shown`,
`light_files`, `locating_light`.
The poses are not saved: each layout load starts from the card. The cover
of a shot uses the outline of a located piece, else the card symbol.

### `map` command

```bash
uv run battlesight map data/terrain/tomb-world/maps/layout-6.toml --out out/maps/
```

Checks each file and prints its counts. With `--out`, writes
`<file>.png`: the map on an empty top-down board with the grid numbers
(light terrain with its recorded outline, when a piece file exists).
Exit code 0 all files good, 1 a file has an error, 2 a file is missing.

## Automated tests

[testing.md](testing.md) tells about the unit tests and the photo tests. The
photo tests use the `<name>.json` files from `--out` as expected results.
The bases benchmark (`tools/bench_bases.py`, below) gives metrics and a
baseline for the bases stage. The identification benchmark
(`tools/bench_ident.py`, below) gives them for the `ident` stage.

In CI or a shell script, use the exit code of the `image-pipeline` command:

```
uv run battlesight image-pipeline tests/images -q --json report.json || echo "pipeline failed"
```

## Add a stage

Add the stage in `src/battlesight/pipeline.py`, after the existing stages:

```python
def _draw_tokens(frame, result, cfg):
    ...  # draw in place on the BGR camera frame

def _views_tokens(frame, result, cfg):
    return {"tokens": ...}  # optional extra images, written as <name>.tokens.jpg

@stage("tokens", draw=_draw_tokens, views=_views_tokens)
def _tokens(ctx: Context) -> StageResult:
    view = ctx.scratch["view"]              # BoardView from the rectify stage
    top_down = ctx.scratch["rectified"]     # top-down image, no overlays
    bases = ctx.scratch["bases"]            # list of circles.Circle from the bases stage
    ...
    return StageResult(ok=True, message="...", data={...})
```

Rules:

- `data` must be JSON-safe: numbers, strings, lists, dicts, `None`. Put NumPy
  arrays and other objects in `ctx.scratch` for later stages and for drawing.
- Put expensive objects (detectors, models) in `ctx.cache`. The cache stays
  for all images of one command.
- The stage must not open a window or read a camera.
- `views` is optional. It returns extra named images. `--out` writes each as
  `<name>.<view>.jpg`, `--show` shows each in its own window.

The `image-pipeline` command, the live app, and `test_photo_passes_all_stages`
use the new stage with no other change. Add the stage to the "Stages" table above.
Then update the photo test expected files (see [testing.md](testing.md),
"New stages").

## `tools/bench_bases.py`: bases benchmark

Plan: `docs/specs/bases-benchmark.md`. The tool measures the `bases` stage on
photos with ground truth (`<name>.bases.json`). It gives numbers, not only
pass or fail. Use it to tune `[bases]` and to stop changes that make the
result worse.

```
uv run tools/bench_bases.py [PATH ...] [--config data/settings.toml]
                            [--mode auto|single|reference]
                            [--set KEY=VALUE ...] [--sweep KEY=V1,V2,... ...]
                            [--out out/bench] [--json FILE|-]
                            [--baseline FILE] [--write-baseline FILE]
                            [--no-images] [-q]
```

| Option | Default | Meaning |
|---|---|---|
| `PATH` | `tests/images` | Photos or folders. Only photos with a `<name>.bases.json` count. `<name>.empty.*` is a reference, not a photo. |
| `--config` | `data/settings.toml` | Board config. |
| `--mode` | `auto` | `auto`: reference mode when `<name>.empty.*` exists. `single`: never use the reference. `reference`: only photos with a reference. |
| `--set` | none | Override a `[bases]` key for this run: `--set min_coverage=0.4 --set diameters_mm=32,40`. Unknown key or bad value: exit 2. A `diameters_mm` value (also in `--sweep`) turns off the roster of the photos: the search is then free over these sizes. |
| `--sweep` | none | Run all combinations. Values split by `,`. For `diameters_mm` split the alternatives by `;`: `--sweep "diameters_mm=32,40;25,28,32,40,50"`. Prints one total row per combination, best `f1` first, then fewer `false`. The table, `bench.json` and the images are for the best one. A `px_per_mm` sweep makes a new bases image for each value (slow). |
| `--out` | `out/bench` | Folder for `<name>.bench.jpg` and `bench.json`. |
| `--json` | none | Also write `bench.json` to a file, or `-` for stdout (the table then goes to stderr). |
| `--baseline` | none | Compare with a baseline file. Exit 1 when a rule is worse (see [testing.md](testing.md), "Bases benchmark"). |
| `--write-baseline` | none | Write the metrics as a new baseline. Keeps the `holdout` list of an existing file. |
| `--no-images` | off | No debug images (faster sweeps). |
| `-q` | off | No progress lines on stderr. |

The tool uses the nominal lens, as the photo tests do. It does not read
`data/camera.toml`. It runs `corners` and `rectify` once per photo and per
reference, and then only the base detection (`pipeline.detect_bases`) for
each combination.

Exit codes: 0 done, 1 worse than `--baseline`, 2 bad input (no photo with
ground truth, unreadable file, a photo or reference that fails `corners` or
`rectify`, bad `--set` or `--sweep`, bad ground truth file).

Text output: one row per photo, `TOTAL`, `target` (the priority 3 done
test), false bases by kind, recall by rim. Then one line for each miss
(`MISS`), wrong size (`SIZE`) and false base (`FALSE`), with the board mm,
so you can find it in the debug image.

`<name>.bench.jpg`: the top-down image at `rectify.px_per_mm` with green
circles (match, right size), orange (match, wrong size, `found/true`, line
to the true centre), red (false base, kind and coverage), yellow dashed
(missed base), grey dotted (`not_bases` entry). The banner has the photo
result.

`bench.json`:

```json
{
  "schema": 1,
  "config": {"diameters_mm": [25.0, 28.0, 32.0, 40.0, 50.0], "min_coverage": 0.5, "...": "all [bases] values used"},
  "overrides": {"min_coverage": 0.4},
  "git": "f56156b+dirty",
  "photos": [
    {"name": "tomb-world-1", "mode": "single_frame", "changed_fraction": null,
     "metrics": {"truth": 8, "found": 8, "matched": 6, "...": "..."},
     "by_rim": {"clear": {"...": "..."}, "hidden": {"...": "..."}},
     "matches": [{"truth": {"...": "..."}, "found": {"...": "..."}, "error_mm": 0.04, "size_ok": true}],
     "missed": [{"...": "truth entry"}],
     "false": [{"found": {"...": "..."}, "kind": "token"}]}
  ],
  "total": {"metrics": {"...": "..."}, "by_rim": {"...": "..."}, "by_mode": {"...": "..."}, "false_by_kind": {"other": 6}},
  "sweep": [{"overrides": {"...": "..."}, "total": {"...": "..."}, "holdout": null}]
}
```

`git` is `git rev-parse --short HEAD`, with `+dirty` when the work tree has
changes, or `null`. `sweep` is there only with `--sweep`. `holdout` (a list
of photo names) is there when the baseline has one. The metric fields are
in [testing.md](testing.md), "Bases benchmark".

Examples:

```
uv run tools/bench_bases.py                                            # all test photos
uv run tools/bench_bases.py --set diameters_mm=32,40                   # only the sizes of the teams on the photos
uv run tools/bench_bases.py --sweep min_coverage=0.4,0.45,0.5 --no-images
uv run tools/bench_bases.py --baseline tests/images/bases_baseline.json
```

## `tools/bench_ident.py`: identification benchmark

Plan: `docs/specs/ident-benchmark.md`. The tool measures the operative names on photos with `<name>.ident.json`. It
gives numbers, not only the pass or fail of the done test. Use it to tune
`[ident]` and to stop changes that make the names worse.

```
uv run tools/bench_ident.py [PATH ...] [--config data/settings.toml]
                            [--gallery-root data/teams] [--json FILE|-]
                            [--baseline FILE] [--write-baseline FILE] [-q]
```

| Option | Default | Meaning |
|---|---|---|
| `PATH` | `tests/images` | Photos or folders. Only photos with a `<name>.ident.json` count. `<name>.empty.*` is a reference, not a photo. |
| `--config` | `data/settings.toml` | Board config. |
| `--gallery-root` | `data/teams` | Folder with one folder per team. The teams come from each `<name>.ident.json`. |
| `--json` | none | Also write the report to a file, or `-` for stdout (the table then goes to stderr). |
| `--baseline` | none | Compare with a baseline file. Exit 1 when a rule is worse (see [testing.md](testing.md), "Identification benchmark"). |
| `--write-baseline` | none | Write the metrics as a new baseline. |
| `-q` | off | No progress lines on stderr. |

The tool runs all stages with the nominal lens and the empty-board reference
when there is one, as the done test does. It does not read
`data/camera.toml`. The code is in `src/battlesight/ident_bench.py`.

Copies of a test photo. A name fix in the live app on a test photo
(`--image-source`) puts crops of that photo in the gallery. With such a crop
the benchmark only finds the same image again (score 1.00). For each photo the
tool finds the gallery photos that show the same frame as a found base
(`ident_bench.copies_of`: half-size crops, a small move from the phase
correlation, under 0.3 % of the centre pixels more than 32 levels off) and
names the bases again without them (`Gallery.hidden`). The files stay in the
gallery. The table has one line with the count, the metrics have `hidden`.

Exit codes: 0 done, 1 worse than `--baseline`, 2 bad input (no photo with
names, unreadable file, a team with no gallery or no gallery photos, a failed
stage, a baseline of another gallery).

Text output: one row per photo, `TOTAL`, and the target. Then one line for
each wrong name (`WRONG`), unknown name (`UNKNOWN`), wrong base size (`SIZE`)
and missed base (`MISS`).

The report:

```json
{
  "schema": 1,
  "config": {"model": "facebook/dinov2-small", "top_k": 3, "...": "all [ident] values used"},
  "gallery": {"teams": ["Deathwatch", "Raveners"], "files": 554, "fingerprint": "9cbf949945da25ac"},
  "git": "9035073+dirty",
  "photos": [
    {"name": "tomb-world-1", "mode": "single_frame",
     "metrics": {"truth": 7, "right": 4, "hidden": 0, "...": "..."},
     "wrong": [{"true": "Raveners/Felltalon", "got": "Raveners/Prime", "sure": false}],
     "unknown": [],
     "wrong_size": [{"true": "Deathwatch/Sergeant", "found_mm": 28.0, "true_mm": 32.0}],
     "missed": ["Raveners/Prime"]}
  ],
  "total": {"metrics": {"...": "..."}}
}
```

A baseline has the same fields, but no `wrong`, `unknown`, `wrong_size` and
`missed` lists. The metric fields are in [testing.md](testing.md),
"Identification benchmark".

Examples:

```
uv run tools/bench_ident.py                                              # all test photos with names
uv run tools/bench_ident.py --baseline tests/images/ident_baseline.json
uv run tools/bench_ident.py --write-baseline tests/images/ident_baseline.json
```

## `tools/annotate_bases.py`: click the ground truth

```
uv run tools/annotate_bases.py tests/images/<name>.jpg [--config data/settings.toml] [--prefill] [--team NAME ...]
                               [--display-width 1600] [--display-height 950]
```

The tool runs `corners` and `rectify` (nominal lens), makes the bases image
(`bases.px_per_mm`), and shows it in a window. It loads
`<name>.bases.json` when it exists and writes it (schema 2) on `s`. The
ground truth then does not come from the detector.

| Key | Action |
|---|---|
| left click | Add a point on the bottom rim of a base. 5 or more around the visible part is best. |
| `Enter` | 3 or more points: fit a free circle and snap the diameter to the nearest class. `source: "clicked"`, `tol_mm` 2, the points go in `points_mm`. The rim is `clear` when the points span at least 180 deg. Fewer than 3 points: an estimate at the click, `source: "estimate"`, `tol_mm` 8, rim `hidden`. |
| `1` to `9` | With points: fit with size class 1 to 9 of `bases.diameters_mm`. Without points: set the size of the base under the mouse. |
| `0` | Size unknown (`null`). |
| `Backspace` | Drop the points. |
| `h` | Rim `clear` <-> `hidden` (base under the mouse, else the last one). |
| `t` | Note for the entry under the mouse. Type it in the terminal. |
| `x` | `not_bases` entry. With 3 or more points: of their fit. Else: of the base or the proposal under the mouse (the base moves, the proposal goes away). Type its kind in the terminal. |
| `n` | With `--team`: assign an operative to the base under the mouse. The terminal lists the operatives of that base size as 1 to 9. Push the number in the window. `0` clears the name, `n` shows the next page, `Esc` cancels. No other key works while the list is open. An operative already on another base is marked, but you can select it. |
| `a` | With `--prefill`: accept the detector proposal (cyan dashed) under the mouse, `source: "detector"`. The rim is `clear` when its coverage is 0.5 or more. |
| `p` | With `--prefill`: show all proposals. By default a proposal on a saved entry (within its `tol_mm`, at least 3 mm, or inside a `not_bases` circle) is hidden. |
| `d` | Delete the entry or proposal under the mouse. |
| `u` | Undo. |
| `+` / `-`, `z` / `Z`, mouse wheel | Zoom in / out at the mouse: 1x, 2x, 4x, 8x of the screen fit. |
| arrows, right-drag | Pan. |
| `s` | Save. |
| `q`, `Esc` | Quit. Asks in the terminal to save when there are changes. |

The banner shows the board mm under the mouse, the counts, the points, and
the free fit diameter, and the shown / all proposals. Green circles are clear bases, yellow hidden bases,
dashed circles estimates, cyan dashed circles detector proposals (not
saved), grey dotted circles `not_bases`, magenta the fit of the current
points. A label shows the size and the first letter of the source (`c`
clicked, `d` detector, `e` estimate).

With `--team` (teams in `data/teams/`) the tool loads `<name>.ident.json` when it
exists and writes it on `s` next to `<name>.bases.json`: the input of
the identification benchmark. Only named bases go in the file, each with the centre of its
base. The names are not in `<name>.bases.json`. On load, a name goes to the nearest
free base within `tol_mm`. A name with no base gives a warning and stays in the
file. A name of a team outside `--team` is an error (exit 2). The model is not
loaded without `--prefill`. The operative list comes from `team.toml` and the operative folders.

With `--prefill` and `--team` the tool also runs the identification of the app
(`Annotator.suggest`, the model loads at start) on the saved bases and the open
proposals. Each base with no name starts with the best guess, and `a` gives an
accepted proposal its guess. A name from the `.ident.json` stays, and a guess that
another base has is not set. `s` saves the guesses as names, so check each one:
an unchecked guess makes the done test compare the app with itself. A cyan `name?`
shows the guess on a proposal or an unnamed base. In the `n` list the guess is
key 1, then the other operatives by score. A new base or a new size runs the
suggestions again on the next `n`.

On `s` the tool also writes `<name>.expected.json` when it is missing, with the
stages up to `bases` and the empty-board reference when there is one (the same run
as `tests/test_photos.py`). It never replaces this file: the photo tests compare
later runs with it. To replace it, use `image-pipeline` and copy the report
(`docs/testing.md`, "Add a photo").

The edit logic is the `Annotator` class (no window calls). `tests/test_bench.py` drives it.

## `tools/list_cameras.py`: find and save the camera

```
uv run tools/list_cameras.py [--max 6] [--width 3840] [--height 2160]
uv run tools/list_cameras.py --use INDEX [--width 3840] [--height 2160] [--fps N]
uv run tools/list_cameras.py --url URL
uv run tools/list_cameras.py --scrcpy [SERIAL] [--width 3840] [--height 2160] [--fps N]
```

| Option | Default | Meaning |
|---|---|---|
| (none) | | List the device indices `0` to `--max - 1`: default size, size after the request, frame rate. Saves nothing. |
| `--use` | none | Check this device index at `--width` x `--height` and save it. When the camera gives another size, the script saves the size it gives. |
| `--url` | none | Check this stream (frame size, frame rate measured over 2 s after 1 s warm-up) and save the URL. Width and height are not saved for a stream. |
| `--scrcpy` | none | Check the Android phone camera over USB at `--width` x `--height` and save the source `scrcpy` (or `scrcpy:SERIAL`), with the requested size and `--fps`. SERIAL from `adb devices`, only when more than one device is connected. |
| `--width`, `--height` | `3840`, `2160` | Frame size to request from a device, or camera size to ask the phone for with `--scrcpy`. |
| `--fps` | none | Frame rate to save with `--use` or `--scrcpy`. |
| `--no-save` | off | Only check. Do not write the camera file. |
| `--camera-file` | `data/camera.toml` | Camera settings file to write. |

Exit code 0 when the camera works, 1 when it does not open or gives no frame.
The script writes only `[camera]`. `focal_35mm` and `[lens]` stay. When the
source changes and the file has a lens calibration, the script tells you to
calibrate again if the calibration is for another camera.

## Camera file

`data/camera.toml` holds everything about the camera. It is local to the
machine (it can hold the phone IP address), so git ignores it. Without the
file, the app uses the built-in defaults: camera 0, 1920 x 1080, nominal
24 mm lens.

```toml
[camera]                     # tools/list_cameras.py writes it
source = 1                   # device index, a URL string such as "http://192.168.1.20:8080/video", or "scrcpy" / "scrcpy:SERIAL"
width = 3840                 # devices and scrcpy (camera size asked from the phone) only
height = 2160                # devices and scrcpy only
fps = 30.0                   # optional
focal_35mm = 24.0            # nominal lens: 35 mm equivalent focal length

[lens]                       # battlesight calibrate writes it
image_size = [3840, 2160]    # frame size of the calibration views
camera_matrix = [[3012.4, 0.0, 1921.7], [0.0, 3010.9, 1078.2], [0.0, 0.0, 1.0]]
dist_coeffs = [0.0412, -0.1033, 0.0002, -0.0004, 0.0581]   # OpenCV k1 k2 p1 p2 k3
rms_px = 0.31                # reprojection error
views = 15
date = "2026-11-03 14:20:11"
```

`CameraSettings` in `src/battlesight/camera.py` reads and writes it. The
live commands and `image-pipeline` read the lens from it (`--camera-file`). The board
config (`data/settings.toml`) must not have a `[camera]` table: the app stops
with an error that tells you to move it.


## scrcpy source

Source `scrcpy` (or `scrcpy:SERIAL`) reads an Android phone camera over USB
with no extra app on the phone and no window on the Mac.
`src/battlesight/scrcpy.py` (`ScrcpyServer`) does what the scrcpy client does,
without the decoder and window:

1. Finds `adb` (`ADB`, else `PATH`) and the `scrcpy-server` file
   (`SCRCPY_SERVER_PATH`, else `../share/scrcpy/scrcpy-server` next to the
   `scrcpy` program, else the Homebrew and `/usr` places). The server version
   comes from the file itself: the server starts only with its own version.
2. `adb push` to `/data/local/tmp/scrcpy-server.jar`, `adb forward tcp:0
   localabstract:scrcpy_<scid>` (free local port, random `scid`).
3. `adb shell app_process ... com.genymobile.scrcpy.Server <version>` with
   `tunnel_forward=true audio=false control=false video_source=camera
   camera_facing=back video_codec=h264 video_bit_rate=20000000
   raw_stream=true camera_size=WxH [camera_fps=N]`. `raw_stream` sends plain
   Annex B H.264: no device name, codec or frame headers.
4. `Camera` opens `tcp://127.0.0.1:<port>` with FFmpeg
   (`OPENCV_FFMPEG_CAPTURE_OPTIONS` gets `input_format;h264` for this open).
   The forward accepts a connection before the server listens and then closes
   it, so the open is tried again (every 0.2 s, up to 10 s) until a frame
   arrives or the server stops. The start takes about 3 to 4 s.
5. `LatestFrameReader` reads it, as for a stream. `Camera.release` first
   stops the server (`pkill -f scid=<scid>` on the phone, `adb forward
   --remove`), so a blocked read returns at once and a restart finds the
   camera free.

An open that fails puts the reason in `Camera.error` (adb message with a hint,
or the server error lines); the live app and `list_cameras.py` print it. The
phone can take a camera size that is not in its list
(`scrcpy --video-source=camera --list-camera-sizes`) and send a near size.
Tested with scrcpy 5.0.1 on a Xiaomi 13T: 1920x1080 and 3840x2160 at about
28 fps. Unit tests: `tests/test_scrcpy.py` (no phone).

## Add a command

Add a `cmd_<name>(args)` function and a subparser in `main()` in
`src/battlesight/app.py`. Return the exit code from the function. Add the
command to "All commands" at the top and a section for it to this document.
Follow the option rule: no option for a thing that a key can change.
