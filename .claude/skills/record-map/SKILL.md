---
name: record-map
description: Record a Kill Team terrain layout (Tomb World, Gallowdark or WTC ITD) from a picture of its layout card (or of the set-up board) into a Battle Sight map file in data/terrain/<type>/maps/. Use when the user gives a layout card image and asks to record, save, add or create a map or layout.
---

# Record a map from a picture

You read a picture of a layout card and write one map file:
`data/terrain/<type>/maps/<layout>.toml`. No script detects the terrain. You
read the picture, write the file, draw it with the `map` command, and
compare. Format reference: `docs/cli.md`, section "Terrain maps".

First find the terrain type. Read its section below and its sizes in
`data/terrain/<type>/terrain.toml`. When you cannot tell the type from the
picture, ask the user.

| Type | Folder | File name | Worked example |
|---|---|---|---|
| Tomb World | `tomb-world` | `layout-<card number>.toml` | `layout-6.toml` |
| Gallowdark | `gallowdark` | `<source>-<number>.toml`, for example `squad-games-1.toml` | `squad-games-1.toml` |
| WTC ITD | `wtc-itd` | `wtc-itd-<number>.toml` | `wtc-itd-1.toml` |

## Grid (all types)

- The card shows the board in the same orientation as the board under the
  camera (corner tag 0 at the card top-left).
- 7 x 6 grid sections. A grid point is `[col, row]`: col 0..7 from left to
  right, row 0..6 from top to bottom. Row 0 and col 0 are the outer grid
  lines (12 mm in from the board edge), not the board edge.
- Points are on the grid or a half grid (steps of 0.5). When an item is off
  the half grid, use `at_mm = [x, y]` in board mm: x = 12 + 97 * col,
  y = 12 + 97 * row.
- The picture can have perspective and a fold. Count grid lines; do not
  measure pixels across the whole card.

## Walls, pillars and openings (all types)

| On the card | In the file |
|---|---|
| Black line between squares = wall, with its label (`A1`..`A4` = 2 grid long; other letters = 1 grid long, see the type) | `[[wall]]` with `key` (the label), `from`, `to` (pillar centres) |
| Black square at a wall end or junction | point in `pillars` |
| Wall end (see the type for the symbol) | point in `wall_ends` (half pillar past the grid point; the app adds it to the wall length) |
| Opening marker next to a wall (see the type) | `opening = true` (`breach_walls` of the type file makes it a breach point, else it is a hatchway) |
| No opening marker next to the wall | `opening = false` |

An opening sits at the centre between two pillars, never on a pillar.

- A wall without a middle pillar: leave out `opening_at`. The opening is at
  the wall middle.
- A wall with a middle pillar: give `opening_at` = the centre of the half
  next to the marker. Example: wall `[3, 1]` to `[5, 1]`, marker next to the
  right half: `opening_at = [4.5, 1]`.

The marker can be on either side of the wall. Only its position along the
wall matters.

## Objectives and zones (all types)

- Objective symbol: `[[objective]]`.
- Deployment area: `[[zone]]` with `name`, `from` top-left, `to` bottom-right
  grid point. A side on an outer grid line goes on to the board edge.

## Tomb World

- Pillars: black squares (a lighter one too), plus the middle of every `Ax`
  wall except `A2` (the card does not draw it).
- Wall end: square with an ✕.
- Opening marker: hexagon. Breach point on `A1` and `B2`.
- Objective: circle with a skull (white or red, same meaning).
- Black circle with `T`: `[[teleporter]]`.
- Black rectangle or octagon with `C1`..`C5` (light terrain): `[[light]]`
  with `key` (the label), `at` or `at_mm` (centre), `long = "x"` or `"y"`
  (board axis of the long side; C1 and C2 only, default `"x"`).
- Zones: dark grey = `"grey"`, dark orange = `"orange"`.
- Ignore: green squares along a wall, faded grey squares (unused pillar
  positions, mostly at the board edge), dashed lines, the light grey and
  light orange halves.

### Light terrain

The file holds the footprint of the card symbol, not the real outline of the
piece. Sizes are in `[terrain] light_mm` of the type file (long x short,
mm): C1 81 x 63 octagon, C2 62 x 46, C3 48 x 48, C4 45 x 45, C5 40 x 40. A
grid section is 97 mm, so C2 is about 2/3 x 1/2 of a section.

- Measure the centre, not a corner. Most C2 and C4 centres are on a grid
  point; C1, C3 and C5 are often off the half grid.
- To measure, warp the card picture to board mm with the four outer grid
  corners (homography to x = 12 + 97 * col, y = 12 + 97 * row), then find the
  dark shape around the label with a local threshold and take its bounding
  box. Check each outline by eye: shadows and a touching objective merge with
  the shape (use a darker threshold then).
- Snap the position with "Placement of objects".

## Gallowdark

- Walls: `A1`..`A4` (2 grid), `B1`..`B4` and `C1` (1 grid). The keys differ
  only in looks, but `C1` has the breach point.
- Pillars: black squares, plus the middle of **every** `A` wall, also when
  the card does not draw it.
- Wall end: two white rectangles.
- Opening marker: white bar. Breach point on `C1`, hatchway on the others.
- Objective: orange circle. The dark circle around it is the 1 in control
  range, which the app draws.
- Zones: blue = `"blue"`, orange = `"orange"`.
- Dark grey circle with `T`: `[[teleporter]]` (60 mm, as in Tomb World).
  Some cards have none.
- Light terrain: groups of white circles (barrels, for example 4 or 7
  circles). The type has no light terrain keys yet, so give each group as a
  bounding box: `[[light]]` with `size_mm = [width along x, height along y]`
  and `at` or `at_mm` (centre of the box). No `key`, no `long`. Measure the
  box around the outer circles, as for Tomb World light terrain, and round
  to whole mm. Snap the centre with "Placement of objects". The map draws a
  dark box with no label.
- Ignore: hazard stripes (striped circles and bars) and other board art.

## WTC ITD

The Gallowdark kit with other card symbols. Format: `docs/cli.md`, "Terrain maps".

- Walls: `A1`..`A4` (2 grid), `B1`..`B4` (1 grid). No C walls.
- Pillars: black squares, plus the middle of every `A` wall.
- Pillar split: a white diagonal line in a pillar. Put the pillar in
  `split_slash` ("/", bottom left to top right) or `split_backslash` ("\").
  The middle pillar of an A wall is solid: no split. Zoom in on each
  pillar: the line is thin.
- Wall end: a grey box with a black edge at the free end of a wall.
- Opening marker: red bar with pointed ends. Always a hatchway (no breach
  points).
- Red `C1` box: `[[heavy]]` `key = "C1"`, centre of the box, `long` from
  the box shape. Measure the centre as for light terrain.
- Red `C2`..`C5` label next to a pillar: `[[stub]]` at that pillar, `dir`
  toward the label (a stub goes along a grid line). A pillar can have more
  than one stub.
- Red and white dashed line from a pillar: `[[stub]]` `key = "pipe"`, `dir`
  along the line.
- Black and white dashed line between two pillars: `[[top_pipe]]`.
- Two small red boxes: `[[light]]` `key = "L1"`, centred on the objective
  under them (or on its own centre), `long` from the box shape.
- Objective: orange circle with a skull.
- Zones: dark orange = `"orange"`, dark grey = `"grey"`. Ignore the light
  orange and light grey halves.
- Ignore: grey squares at the board edge, the green and orange dashed
  lines.

## Placement of objects

The card designer puts light terrain, objectives and teleporters in one of
these ways. They are in order: the first is the most common. Measure the
position on the picture, then snap it to the first rule that fits within
about 5 mm, separately for x and for y. Write the rule in a comment.

1. Its centre is on a grid line (or a half grid line). Use `at`, for
   example `at = [4, 2]`.
2. Its side touches a grid line: a printed (whole) grid line, not a half
   grid line. Centre = line + half the size (light
   terrain: half its side along that axis; objective: 20 mm, teleporter:
   30 mm). Example: C5 (40 mm) with its left side on col 4 (x = 400):
   x = 420.
3. Its side touches another object (light terrain, objective, teleporter,
   wall end or pillar). Place the other object first, then this one next to
   it. Example: an objective that touches the left side of that C5:
   x = 400 - 20 = 380. A wall end reaches `wall_end_mm` past its grid point,
   a pillar half of `pillar_mm` from its grid point.

The board edge counts as a grid line for rule 2 (for example C1 81 mm along
x at the right edge: x = 703 - 40.5). Rules 2 and 3 give a point off the
half grid: use `at_mm` and give the sum in the comment. Only when no rule
fits, keep the measured point and say so in the comment.

Objects never overlap. When a rule gives an overlap with a neighbour (for
example an objective on a half grid point 2 mm into a C2), use rule 3
instead: the two touch. After you write the file, check that no light
terrain, objective or teleporter overlaps another or a wall.

## Steps

1. Find the terrain type. Find the grid lines and number them (col 0..7,
   row 0..6).
2. List every wall: label (`key`), `from`, `to`, marker or not, which half the
   marker is next to.
3. List the pillars: all wall ends and junctions, plus the wall middles that
   the type section gives. Put a wall end in `wall_ends`, not in `pillars`.
4. Light terrain, when the type has it: label, centre, long axis (or, with
   no label, the bounding box size and centre).
5. Objectives and teleporters. Snap light terrain, objectives and
   teleporters with "Placement of objects" (rule 1, then 2, then 3).
6. Deployment zones.
7. Write the file. Start from the worked example of the type: `schema = 1`,
   `name`, `terrain` (the type name, for example `"Tomb World"`), `source`.
   Give each wall its label as `key`. The same label can be on more than one
   wall.
8. Check and draw it. The folder of the file gives the terrain type:

   ```bash
   uv run battlesight map data/terrain/<type>/maps/<layout>.toml --out out/maps/
   ```

   Exit 1 prints the problem (for example a wall end with no pillar). Fix it
   and run again. The loader checks the key against the wall length and
   the middle pillar. Then open `out/maps/<layout>.png` and compare it with
   the picture, wall by wall: wall keys (above or right of each wall), walls,
   pillars, openings (yellow hatchway, orange breach), objectives (white
   ring), pads (cyan ring), light terrain (dark fill with its key), zones.
9. If a photo of the real board with this layout exists (for example
   `tests/images/<name>.empty.png`), draw the map on it to check the
   positions: rectify the photo with `Pipeline(cfg, until="rectify")`, then
   `overlay.draw_terrain` with `rectify.mm_to_rect`.
10. Tell the user the counts (the `map` command prints them) and each item
    that you were not sure of (an off-grid objective, a faint marker).
