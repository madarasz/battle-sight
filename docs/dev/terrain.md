# Terrain layouts and light terrain (priority 6)

Modules: `terrain.py`, `lightfit.py`, their handlers in `live.py`. Tests: `tests/test_terrain.py`, `test_lightfit.py`. Skills: `.claude/skills/record-map/` (map files), `.claude/skills/record-terrain/` (piece files). CLI: `docs/cli.md` "Terrain maps".

Design rule: walls and openings are not detected. Each layout is a map file, written from the layout card photo with the skill `record-map`.

## Map files (terrain.py)

- `data/terrain/<type>/maps/<layout>.toml` (committed; types: `tomb-world`, `gallowdark`, `wtc-itd`), written by an agent from a layout card photo with the skill `record-map` (reading rules there).
- `load_map` / `parse_map` check the file (`MapError`) and turn grid points `[col, row]` (0.5 steps) or `at_mm` into board mm.
- Walls: each wall has its card `key` (letters and lengths in `[terrain] wall_keys`; 2-grid walls except `[terrain] no_middle_pillar` have a middle pillar) and `opening = true|false` (breach on `[terrain] breach_walls`, else hatchway); an opening sits at the centre between two pillars (`opening_at` picks the half of an A wall with a middle pillar).
- Light terrain `[[light]]` (`C1`..`C5`, `at` / `at_mm`, `long = "x"|"y"`, sizes in `[terrain] light_mm`, card-symbol footprint) is drawn only: not in `walls.obstacles`, no effect on measurement or movement.
- Light terrain of no known type (Gallowdark for now): `[[light]]` with `size_mm = [x, y]` and no `key` or `long`. `Light.key = ""`, `Light.box_mm` = (long, short, 0), long axis from the larger side; `Light.size(cfg)` gives the size for both kinds. Drawn as a box with no `light_key` label; no piece file can match it (the key is empty), so "Locate terrain" puts a found piece in `loose_light`.
- Teleporters: `[terrain] teleporter_mm` of the type (both types: 60 mm).
- WTC ITD (the Gallowdark kit; no C walls, no breach points, all openings are hatchways):
  - Heavy standalone terrain `[[heavy]]` (`C1`, `at` / `at_mm`, `long`, sizes in `[terrain] heavy_mm`): `TerrainMap.heavy` (`Light` with `heavy = True`), shape `heavy` (card box, darker fill) and `heavy_key`. A piece file and a position search come later.
  - Stubs `[[stub]]` (`key` of `[terrain] stub_mm`, `at` = a pillar, `dir` = right/left/up/down): a wall part from the pillar face, on the pillar centre line, `stub_mm = [length, thickness]`. Keys in `[terrain] heavy_stubs` (C4, C5) give shape `stub`, the others (C2, C3, `pipe` = the diagonal pipe) `light_stub`. All in the wall colour, except `pipe` (colour `pipe`, `overlay.PIPE_KEY`). A label as `wall_key`. Not along a wall of the same pillar, not two in the same direction.
  - Light standalone terrain `L1`: a normal `[[light]]` key (`light_mm`), often centred on an objective.
  - `split_slash` / `split_backslash`: pillars with the line between their two halves, as the card shows it ("/" or "\"); shape `pillar_split` (2 points). The middle pillar of an A wall has none.
  - `[[top_pipe]]` (`from`, `to`: pillars on one grid line): the insignificant pipe on top of the walls, shape `top_pipe` (2 points), no effect on the game.
  - `pillar_split`, `top_pipe` and `heavy_key` show only with "Terrain keys" (`LiveSession._draw_terrain`).
  - Effect: `walls.obstacles(also=BLOCK_KINDS)` for a move (`heavy`, `stub`, `light_stub` block it), `also=HEAVY_KINDS` for a shot (`heavy`, `stub`: obscured and cover); a measurement goes through them (`_nav` is unchanged). `LiveSession._cover_outlines` = light terrain, then the `light_stub` shapes: cover only.
- `shapes` gives footprints with the `[terrain]` sizes of `terrain.toml` of the type; `overlay.draw_terrain` draws them.
- Command `map` checks and draws files.

## Terrain type switch (live.py)

`TypeSwitch` (from `app.cmd_live`) gives the config, reference path and memory of a type. `_set_terrain_type` is the action (second choice when `positions` or `last_positions` are not empty, `state["terrain_pending"]`); `_switch_type` loads without asking (also `state.apply`, before the reference); `_use_config` builds again all that holds the config. A new object that keeps `cfg` must be built there. Without a `TypeSwitch` (tests) only maps and pieces change.

## Piece files (terrain.py)

- `data/terrain/<type>/pieces/<key>.toml` (`Piece`: real outline in the piece frame, origin = bounding box centre, x = long side; no height: the search and the cover use the footprint only). Images are git-ignored.
- Written by an agent from a photo of the underside of the piece with the skill `record-terrain`. The agent traces the rim in photo pixels; its helper `outline.py` shows the photo with a pixel grid and `to_piece` gives the frame angle (best fit of length : width within 20 degrees of the photo axes, not a minimum area rectangle), one scale from the measured length and width, the mirror to the view from above, and the piece frame.
- `pieces_for(map)` loads them (`pieces_folder(root, type)` = `<root>/<type>/pieces`); `shapes(map, cfg, pieces, poses)` puts the outline at `poses[k]` = (centre, angle; + = clockwise on the screen; `Shape.located`, drawn as a narrow line in the wall colour); without a pose the card symbol stays.
- A missing piece file is not an error: the card symbol stays.

## Live actions for terrain

- `list_maps` feeds `map.terrain_type`, `map.layout`. No keys, no options: `ui/parts.MapPicker` drop-down lists at the top of each layout panel, the choice is part of the saved game state (`--state`); a normal start has no layout.
- `view.terrain` ("Layout"), `view.zones` ("Drop zones", off at start), `view.keys` ("Terrain keys", off at start: wall and stub keys, `T` on pads, heavy terrain keys, pillar splits, top pipes; drawn last), `view.light` ("Light terrain", on at start).
- `view.minimap` ("Minimap" radio button with `view.live` / `view.snapshot`; off at start, needs a layout): `LiveSession._render_minimap` draws the layout, grid, a full disc per base, names in the disc (`draw_idents(inside=True)`), health bars and the selection on a dark board in place of the camera image, with the top-down scale; `state["minimap"]`, `state["mode"]` does not change.

## lightfit.py

- Pose of the light terrain pieces in the top-down bases image, no window, from the outline only (no colour, no image of the piece: each owner paints differently). No parallax correction.
- `edge_maps`: Canny on the Lab channels at 2 px per mm, thresholds from the 90th gradient percentile of the searched area, at least 30; 12 direction classes, grown by 0.75 mm.
- `outline_points`, `origin_box` (poses with the outline in the card rectangle plus `[light] margin_mm`).
- `locate`: coarse 4 degrees and 1 mm, fine 0.5 degrees and 0.5 mm; score = (part of the outline on edges - median over the angles) / (1 - median); under `[light] min_score` (0.47) the nominal pose, `confirmed = False`; `hold_mm` = a point the outline must hold.
- `locate_at`: "Locate terrain" search of all piece files around a click, `ClickResult`; `progress(done, total)` after each piece file.
- Ground truth `tests/images/<name>.light.json` (pieces: key, centre, angle; `not_pieces` points). `tools/bench_light.py` measures both searches; do not change the limit or the edge values without that measurement (`docs/specs/measure-and-move.md` section 10).

## LiveSession light terrain

- State: `pieces`, `light_poses`, `light_shown`. The poses are not saved.
- `_locate_light` (action `light.locate`, "Identify all terrain"): each piece with a file and no pose, in the snapshot image while frozen, else the newest frame; never run by a snapshot or a layout load.
- `_start_locating_light` / `_locate_light_at` (`light.locate_at`, "Locate terrain", works with no layout): the next click is on a piece. While it waits, `LiveFrame.crop` is the board under the pointer (`_aim_crop` of `_locate_image`, the top-down image at the start, also searched by the click) and the inspector shows the "Locate operative" page (`ui/parts.aim_texts`). `lightfit.locate_at` searches each piece file of the terrain type (`_read_pieces`) at poses that hold the click. One clear result (the best found piece `[light] min_margin` above the next) sets the pose of the nearest layout item of that key, else a `loose_light` piece. No clear result: nothing changes, a notice tells why, the scores go to standard output. `_locate_light_mm` is the search at a board point, returns the light shape index.
- `_locate_selected_light` (`light.locate_here`, "Identify terrain here" in the inspector of a selected card symbol): the search at its centre, then the found piece is selected.
- `_light_crop`: `LiveFrame.crop` of a selected identified piece, cached per selection.
- `_cover_card_symbols`: a card symbol with an identified piece on it gets `Shape.covered`: not drawn, not clicked, no cover; `_light_outlines(cover=True)` for `shoot.aim`.
- `_remove_light` (`light.remove`, "Remove ID").
- `_build_shapes` keeps the opening order, raises `_light_version` for the `_aim` cache.
- A click on a piece sets `selected_light`. `ui/parts.LightControl` (piece image; "Remove ID" for an identified piece, else "Identify terrain here"; no disabled button) in the inspector of `rosters` and `inspector`.
