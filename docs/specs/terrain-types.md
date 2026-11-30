# Plan: more than one terrain type

Status: built. Differences from the plan:

- `[rules]` is not built: both types have the same rules.
- A map file still needs `terrain = "<name>"`.
- Saved states keep the type name ("Tomb World"), not the folder, so old saves need no change.
- A settings file with a `[board]` table is a complete config (used by tests).

Section 2 and the work steps describe the state before the change.

## 1. Goal

The app supports terrain types with different board sizes, grids, terrain elements and terrain rules. One file holds the values that do not depend on the terrain type. Each terrain type has its own file.

## 2. Problem today

- `data/board.toml` mixes general values with Tomb World values.
- `--config` selects the board. The "Terrain type" list selects maps and pieces only. It does not change the board size or the grid.
- The "Terrain type" list comes from the map files. A type without a map is not in the list.
- Maps are in `data/maps/<id>/`, pieces in `data/terrain/<id>/`, the sizes in `data/board.toml`.
- The empty-board reference is one file for all boards.
- The code has Tomb World rules: grid walls A and B, openings, no measurement through walls, terrain on an outer grid line blocks as far as the board edge.

## 3. Files

```
data/settings.toml                    general values (new name of board.toml)
data/terrain/tomb-world/terrain.toml  board, grid, element sizes, rules
data/terrain/tomb-world/maps/         layout-1.toml ... (from data/maps/tomb-world/)
data/terrain/tomb-world/pieces/       C1.toml ... (from data/terrain/tomb-world/)
data/terrain/gallowdark/...
```

The folder name is the id of the type. One folder holds all data of one type.

### 3.1 Where each value goes

| Table today | New file | Reason |
|---|---|---|
| `[board]` name, width, height, thickness | type | the board |
| `[grid]` | type | the board print |
| `[terrain]` wall keys, wall, pillar, wall end, hatchway, breach, walls with breach, no middle pillar, teleporter, `light_mm` | type | the terrain kit |
| `[terrain]` objective_mm, objective_range_mm | general, `[markers]` | game rules |
| `[tags]` | general | one set of tag cards for all boards |
| `[drift]`, `[rectify]`, `[copies]`, `[models]` | general | camera and game |
| `[bases]`, `[ident]`, `[light]` | general; a type can override a key | the detection values were tuned on the dark Tomb World board |

### 3.2 Merge rule

The loader reads `settings.toml`, then lays `terrain.toml` over it, key by key in each table. A type file can override any general value. The loader reports an unknown table or key, so that a spelling error does not pass in silence.

`BoardConfig` stays one flat frozen dataclass. Thus the code that reads `cfg.<field>` does not change. Only `load` changes:

```python
BoardConfig.load(terrain="tomb-world", settings=DEFAULT_SETTINGS)
```

Remove the Tomb World values from the dataclass defaults (`terrain_light_mm`, `terrain_breach_walls`, `terrain_no_middle_pillar`). The type file gives them.

### 3.3 Example type file

```toml
schema = 1
name = "Tomb World"

[board]
width_mm = 703.0
height_mm = 606.0
thickness_mm = 1.0

[grid]
margin_mm = 12.0
sections = [7, 6]
printed = true

[terrain]                     # today's [terrain], without the objective values
wall_mm = 4.0
pillar_mm = 13.0
# ... and the other sizes, light_mm
```

## 4. Select the terrain type

- Live app: the "Terrain type" list selects the type. The list comes from the folders in `data/terrain/`. The app keeps the last selection in a git-ignored file. No new option for the live app (CLI design principle).
- `image-pipeline`, `enroll`, bench tools: new option `--terrain ID`. Default: the last selection, else `terrain` in `settings.toml`.
- `map`: the type comes from the folder of the map file. No option.
- `--config FILE` now names the general settings file.

A change of type in the live app must:

1. Load the new `BoardConfig`.
2. Build again all objects that keep the config: `BoardTracker` (with `DriftMonitor`), `Pipeline`, `BoardWindow`.
3. Clear the snapshot, the selection, the layout, the light terrain poses and the board positions of operatives.
4. Load the pieces, the maps and the empty-board reference of the type.
5. Keep the teams, wounds and score.

Put this in one method of `LiveSession`. If a game is in progress, the action asks for a second push, because step 3 removes positions.

Related changes:

- Empty-board reference: `data/snapshots/<id>/empty_board.png`.
- Saved state: keep the type id. Restore the type first, then the reference. Today `state._apply` sets the reference first. Old saves hold the name "Tomb World": map it to `tomb-world`.
- Map files: `terrain = "..."` is not necessary, the folder gives the type. Keep it as an optional check.

## 5. Gallowdark, the second type

Gallowdark uses the same physical board as Tomb World: size, thickness, grid and rules are the same. Only the terrain kit is different. It uses the same map syntax (walls and pillars on the grid). No wall is at an angle and no rule needs height. Thus `walls`, `moves` and `shoot` do not change.

| Item | Tomb World | Gallowdark |
|---|---|---|
| Wall thickness | 4 mm | 5 mm |
| Pillar | 13 x 13 mm | 25 x 25 mm |
| Wall end (across x along the wall, past the grid point) | 13 x 6.5 mm | 25 x 12.5 mm |
| Hatchway (along x across the wall) | 31 x 10 mm | 31 x 5 mm |
| Breach point (along x across the wall) | 31 x 4 mm | 31 x 5 mm |
| Wall keys | A (2 grid), B (1 grid) | A (2 grid), B (1 grid), C1 (1 grid) |
| Walls with a breach point | A1, B2 | C1, at the wall middle |
| Middle pillar | each A wall except A2 | each A wall |
| Opening marker on the card | hexagon | white bar |
| Light terrain | yes (C1..C5) | bounding boxes with no type (`size_mm`), types later |
| Teleporters | yes, 60 mm | yes, 60 mm, optional |
| Drop zones on the card | grey, orange | blue, orange |
| Objectives | 40 mm, 1 in range | the same |

The hazard stripes on the Gallowdark card are decoration. Ignore them.

The wall keys A1 to A4 and B1 to B4 differ only in looks. For the app they are labels.

Because the type file gives these values, the code needs only these changes:

- Wall keys and their lengths come from the type file: `wall_keys = { A = 2, B = 1, C = 1 }`. Today `terrain.WALL_KEY` and `parse_map` accept only A and B.
- `breach_walls`, `no_middle_pillar` and the element sizes come from the type file (they are config values today).
- An empty `light_mm` table is valid. The light terrain actions stay off without piece files.
- A drop zone colour for "blue" (`overlay.ZONE_FILL`, `data/color-settings.toml`). Today a zone with an unknown name is grey.

Free placement of terrain, polygon obstacles and rules per type are not necessary. Add them when a type needs them.

## 6. Skill `record-map`

Keep one skill. Change its description to cover all types.

- Common part: the grid, pillars and wall ends, objectives, zones, the check and draw steps.
- One section for each type: card symbols, wall keys, middle pillar rule, which walls have a breach point, the map folder, a worked example.
- The grid and the sizes come from `terrain.toml` of the type, not from `data/board.toml`.

The skill `record-terrain` changes only its paths.

## 7. Work steps

| Step | Content | Done when |
|---|---|---|
| 1 | Split the config, move the folders, `BoardConfig.load` with merge, `--terrain` | all tests and `-m photos` pass with no change to expected files or baselines |
| 2 | Type switch in the live app, reference and saved state per type | with a second type: switch, snapshot, save, restore give correct values |
| 3 | Gallowdark type file, wall keys from config, blue zone | a Gallowdark test map loads and draws with the sizes of the table |
| 4 | Update `record-map`, record layout "Squad Games 1" (`squad-games-1.toml`) | the drawn map agrees with the card, and with the set-up board |
| 5 | Docs | a user can select the type and add a layout |

## 8. Other files that change in step 1

- `tools/make_tags.py`: reads `[tags]` from `settings.toml`.
- `tools/bench_bases.py`, `bench_ident.py`, `bench_light.py`, `annotate_bases.py`: `--terrain`; `bench_light --pieces` default.
- `.claude/skills/record-map`, `record-terrain` (and `outline.py`): new paths.
- Tests: `test_config`, `test_terrain`, `test_ident`, `test_ident_bench`, `test_photos`, `conftest`. The test photos are Tomb World photos.
- Docs: `CLAUDE.md`, `docs/cli.md`, `docs/dev/board-and-camera.md`, `docs/dev/terrain.md`, `docs/testing.md`, `docs/setup.md`.

Commit the open changes of `data/board.toml` before step 1.
