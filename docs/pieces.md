# The piece map

A stained-glass panel as closed pieces of glass, each with its colour, and the lead lines between them (M20 in mqucifer/project-print `ROADMAP.md`, mqucifer/print-shop#152, mqucifer/print-shop#153). It's the handover between what draws a panel's pieces and what fixes and builds them. Two things draw one: a traced picture (`pieces trace`), and rules for a repeated pattern (`pieces dome`, mqucifer/print-shop#154), whose map is a dome's and is cut into flat slices (`pieces flatten`), each a map like any other. Every `pieces` command reads and writes this one format (`bench/piecemap.py`), so both ways in share everything after the pieces are drawn. [The bench](bench.md#a-piece-map-traced-checked-fixed-and-built) says what each command answers.

## The format

JSON, in millimetres, x to the right and y up from the panel's bottom-left:

```json
{
 "piece_map": 1,
 "units": "mm",
 "panel": {"width_mm": 220.0, "height_mm": 160.0},
 "lead_mm": 1.4,
 "colours": {"blue": {"rgb": [40, 110, 220]}},
 "pieces": [
  {"id": 1, "colour": "blue", "outline": [[0, 80], [0, 40.7], [39.3, 40.7], [39.3, 80]]},
  {"id": 2, "colour": "gold", "outline": [[40.7, 80], [40.7, 40.7], [120, 40.7], [120, 80]],
   "holes": [[[60, 55], [70, 55], [70, 65], [60, 65]]]}
 ],
 "flags": [{"flag": "sliver", "piece": 7, "figure": 2.0, "limit": 3.0, "at": [41.7, 60.4]}],
 "source": {"by": "pieces trace", "image": "scene.png", "image_path": "references/scene.png", "px_per_mm": 5.0, "dark_under": 40, "glass_share_pct": 91.2},
 "history": [{"fix": "merge", "a": 12, "b": 9}],
 "surface": {"kind": "dome-slice", "slice": 1, "folds": [{"fold": 1, "y_mm": 55.03, "bend_deg": 13.74}]}
}
```

| Key | It holds | Read by |
|---|---|---|
| `piece_map` | the format's version, 1 | every command: anything else isn't a piece map |
| `panel` | the panel's size, a rectangle from (0, 0), or with `outline` any closed shape | every command: the lead is the panel less every piece |
| `lead_mm` | the lead line's usual width | `split` and `extend`, which draw a new line at it; `check`, whose dead ends and wide lead are sized by it; `build`, whose border is twice it unless given |
| `colours` | each colour's name and its `rgb` | `build`, which writes one pane file a colour; the pictures |
| `pieces` | each piece: `id`, a whole number from 1; `colour`; `outline`, three points or more; `holes`, where another piece or a line lies inside it; and from a trace `paint`, the picture's colour over it and how far it runs across | every command |
| `thickness_mm` (a piece's) | its pane's own thickness, where it isn't the frame's usual | `build` refuses a map that names several: panes of several thicknesses in one frame aren't built yet |
| `flags` | the rule breaks as `trace` or a fix last read them | a reader only: `check` reads the pieces again, and no command trusts these |
| `source` | what drew the map, and its glass share then; from a trace, the picture (`image`, and `image_path` as the trace was given it), its scale and the darkness it was read at | `check` and each fix, which say the share now against it; `retrace`, `paint` and `check`, which read the picture again ([below](#a-file-of-fixes)) |
| `history` | each fix made, in order | a reader only |
| `surface` | what the map lies on, where that isn't a flat panel: a dome's chart, or one flat slice of a dome with its folds and edges ([below](#a-dome-from-rules-and-its-flat-slices)). A flat panel's map has none | `flatten`, which cuts a dome's chart; `build --seam`, `came`, `ring` and `seam`, which read a slice's edges and folds; every fix keeps it |

**A piece is its glass.** Its outline is where the glass meets the lead, so the lead is the panel less every piece and no line is stored twice. Two pieces never overlap, and every piece lies inside the panel: a map that breaks either is refused, saying which pieces. A map from rules writes each cell inset by half its lead.

**A map is written to a tenth of a micron,** and read back before it's saved, so no command writes a map the next can't read. A fix writes a new file and leaves the one it was given: `scene.pieces.json`, then `scene.pieces-1.json`, `-2` and so on, or `--to FILE`.

## A file of fixes

`pieces fix MAP STEPS` makes a list of fixes in one call (mqucifer/print-shop#161). STEPS is JSON: a list of steps, or `{"steps": [...]}`, each a fix's name and what its own command takes:

```json
[
 {"fix": "merge", "a": 12, "b": 9},
 {"fix": "split", "piece": 4, "line": [[40, 15.3], [80, 15.3]], "lead_mm": 1.4},
 {"fix": "extend", "at": [20, 55], "aim": [20, 80]},
 {"fix": "drop-line", "at": [41.5, 60]},
 {"fix": "widen", "a": 46, "b": 47},
 {"fix": "retrace", "box": [20, 10, 70, 30], "dark": 20},
 {"fix": "fill", "at": [30.2, 20.1]},
 {"fix": "paint", "piece": 7, "colour": "teal", "rgb": [0, 128, 128]},
 {"fix": "move-line", "a": 3, "b": 4, "line": [[30, 0], [26, 10], [30, 20]]}
]
```

| Step | It needs | It may have |
|---|---|---|
| `merge` | `a`, the piece that joins, and `b`, the neighbour it joins | |
| `split` | `piece`, and `line`, two points or more from one of its edges to another | `lead_mm`, the new line's width: the map's unless given |
| `extend` | `at`, a point on the dead end | `aim`, a point to run it toward |
| `drop-line` | `at`, a point on the line | |
| `widen` | `a` and `b`, the two pieces the line lies between | `lead_mm`, the line's least width: 0.4 unless given |
| `retrace` | `box`, `[x0, y0, x1, y1]`, the place to trace again | `dark`, the darkness inside it: the map's own unless given. `palette`, as `--palette` takes it |
| `fill` | `at`, a point in the patch of lead | `lead_mm`, the width of the lines left between the shares: the map's unless given |
| `paint` | `piece`, and `colour`, the colour's name | `rgb`, `[r, g, b]`, for a colour new to the map |
| `move-line` | `a` and `b`, the two neighbours, and `line`, the new path's points | |

- **The steps run in order,** each on the map the one before left, and a piece's number is what it is by then: a merge keeps B's, and a split's new pieces take the next numbers.
- **A map's `history` is a steps file.** Each fix is written there as a step is given (an extension's `from` and `to` are read as `at` and `aim`), so the fixes a map has had can be made again on the map they began from, and give the same pieces.
- **A retrace and a paint read the picture** the map was traced from: `source.image_path`, as the trace was given it, or `--image FILE` on `pieces fix`. It's read once, the first time a step needs it.
- **It stops at the first step that's refused,** and writes the map up to it. Every step is read before any is made, so a file with a step that can't be read changes nothing.

## What a map from rules needs

`piece_map`, `panel`, `lead_mm`, and `pieces` with `id`, `colour` and `outline`. `colours` gives the pictures their colours, and `source.glass_share_pct` gives later readings something to be said against. Curves are points close enough that the lines and arcs `build` fits to them, within `--fit` of each point, are the curve meant: `tests/bench_cases/planted_pieces.py` writes such a map (`rules.json`), and `pieces dome` writes a dome's.

## A pane level with the lead

`pieces build MAP ... --flush` (mqucifer/print-shop#287). A pane drops into its pocket at the pause and is held by a lip on each face, so on each face it sits a lip below the lead. A panel printed face down that's meant to be a surface, a shelf or a table top, comes out a grid of shallow wells. The Sponsor decided, 2026-11-25: "the panes need to be actually a little bit taller and have lips of their own so that the lead and pane are actually level". So with `--flush` each pane is stepped:

- **Its body** is a flat pane, in its pocket as now: on the lip the frame prints on the bed, and under the lip printed over it after the pause.
- **Its raised face** is its opening's shape, `--face-play` smaller all round (`--play` unless given), from the body down through the opening to the bed. So the pane's face and the lead's are both the bed's: level within a layer as printed, and to 0.002 mm read back from the files.

**A flush pane is the flat pane plus a raised face, a plateau filling its opening to the bed: the same lead and the same light** (mqucifer/print-shop#396). With the same map and the same `--lip`, `--play` and `--min-visible`, a build with `--flush` and one without have the same lips and the same openings, sliced at either face of the frame. Each pane's visible glass is its opening, flush or flat: the body lies under the ring of play round its raised face, so its colour shows right to the lead. So `--min-visible` sizes each lip by the pane's body, as without `--flush`; `light` reads a flush build's panes as it reads the flat build's, to the same figures; and `capture --min-visible` asks the same rim of each. Only the raised face's own play is a flush pane's, and it's checked by itself: the face clear of the lead as its body moves in its pocket, as below.

This is a section across a lead line between two panes of the test panel (`tests/bench_cases/planted_pieces.py`'s `flush.json`), cut from the files a build wrote, as it prints, the bed at the bottom. The lead's middle stands between the two pockets; each body lies on the lower lip and under the upper; each raised face goes down through its opening, its play either side:

![A section across a lead line between two flush panes: each body on the lower lip and under the upper, each raised face down through its opening to the bed, level with the lead](pieces-flush.png)

- **When:** a panel that's a surface, its face printed on the bed. On its other face the panes sit a lip below the lead, as a flat panel's do.
- **How dark the glass reads is the print's.** Body and face together are thicker than a flat pane, 1.8 mm against a flat pane's 1 mm on the test panel, and read darker; how dark is set when it's sliced, with wall loops and infill (the Sponsor, 2026-11-25), not by the build.
- **The heights.** `--lip-thick MM` is the lip under the panes, and so each raised face's height: on a layer line, two layers or more, a flat pane's lower lip unless given. `--body MM` is the body, two layers or more, `--pane` unless given. Either can be thinner than a flat pane's. The pocket's top is the first layer line 0.1 mm or more over the body, and the pause comes after the layer that tops out there: the reply gives the layer (`pause_after_layer`) and its height (`pause_z`), counted with every layer `--layer`, and `pause` reads the same. A frame 3 mm thick, a 1 mm body on 0.8 mm of lip, pauses after layer 10, at z=2; a frame 2 mm thick with `--lip-thick 0.4 --body 0.6` after layer 6, at z=1.2. A lip or body under two layers, a lip off a layer line, or a lip over the body under 0.4 mm is refused, with the figure that fits.
- **Printing.** `pane_COLOUR-laid.step` is each colour's panes turned over, each body on the bed and its raised face up, with nothing in the air: those are the files to print. `pane_COLOUR.step` is where each pane sits, for the checks. The frame prints as before.
- **A raised face that would touch the lead is refused**, and nothing is built. The reply says it as the person sees it, then why: "piece 1, round (10.7, 20.1), is refused: the pane pushed to one side in its pocket would put its raised face on the lead, here at (1.3, 1.5). --face-play 0.25 keeps it off", with how far the body moves that way and the room the face has there. Why: a pane lies loose in its pocket, and pushed one way its raised face goes that way too. So each pane is pushed every 5 degrees round, as far as its body goes in its pocket, and where its face would then reach past its opening's wall by over 0.012 mm, what a pane and its own pocket may differ by, it's refused (`face_reach_mm` is the furthest any face reaches). It's at a corner first: a body's sharp corner moves the play over the sine of half the corner into its pocket's corner, so a face with less play than its body meets the lead there. That's the test panel at `--face-play 0.1` with `--play 0.25`: a square corner's body moves 0.354 mm toward a wall its face is 0.141 mm from. At `--play`, as unless given, a face has as much room as its body every way. A pane turned in its pocket isn't read, only pushed.
- **A raised face that isn't one face** 0.8 mm wide once its play is taken from its opening is refused too, with a narrower `--lip` or `--face-play` to leave it more.
- **A tip under a nozzle's width** is cut back and rounded, as a pane's is: a slicer prints a tip that narrow a line wide, into the lead. The reply says where each face stops short of a sharp corner of its opening, and how far (`face_tips`): there the body shows, a lip down.
- **Second method,** from the files' meshes, with no curve the build made: each pane file's lowest point against the frame's; each raised face, cut at the lip's middle, at least its play from the lead at points round it; each body's edge under the lip over it, at least the lip less the play; the bodies' undersides on the lip, against their sections less their faces; and each laid file, with nothing facing down over the bed. Where the two readings differ, the reply says `DISAGREE` and names the piece or the file. The build writes `section.png`, as above, for each flush build.
- **The checks read it.** `pieces check MAP --lip L --flush [--face-play C]` flags each piece a flush build would refuse for its raised face (`no-face`), by the build's own plan, in its words; its second reading is the piece's pixels further than the lip and the face's play from its edge, where a face can be. `light` names each stepped pane (`stepped`) and reads it as the same pane built flat: the glass that shows is its opening, the ring of play round its raised face too, where its body shows, by both methods. `capture`, `pause` and `thin` read a flush build as any, with the body as the pane's thickness, as the reply's line gives them; `clearance` with a box between the bed and the lip's top reads a face's play from the solids.
- **A dome's slice takes it.** A slice prints on its inner face, so `--flush` levels its panes with the inside of the shade, where the came strips lie, and `--seam`'s grooves and the lip over them are as without it. The outer face, which is seen, is up as it prints, and a raised face can't be made to reach it: standing up through the layers printed after the pause, it would be in the nozzle's path.
- **Without `--flush` a build is as it was:** on the test panel and the traced test scene, its files hold the same STEP data as main's did before it, byte for byte, but the second each file was written.

## A dome from rules, and its flat slices

(mqucifer/print-shop#154, M20's lamp.) A shade is a dome of stained glass: one motif repeated round it, in bands from its top to its hem. Its pieces follow the dome's own lines, down and around, so they're made from a few figures, in code (decided at M20's planning session, 2026-11-17). A real dome is made of flat pieces, and its curve comes from slight angles along the lead lines. So the dome's map is cut along lead lines into slices, each laid flat as its own map, and those are what `check` reads and `build` builds. They join edge to edge by bevelled seams, held by came strips and two rings ([below](#the-seams-between-slices)); bending them, and the lamp's fitting, are still to come.

### The bands file

`pieces dome --diameter D --height H --repeats N --bands FILE` reads the bands from the top to the hem:

```json
{
 "lead_mm": 1.4,
 "colours": {"moss": {"rgb": [90, 120, 60]}},
 "bands": [
  {"pattern": "grid", "height_mm": 48, "rows": 2, "columns": 2, "colours": ["amber", "moss"]},
  {"pattern": "swag", "height_mm": 38, "depth_mm": 12, "colours": ["blue", "cream"]},
  {"pattern": "jewels", "height_mm": 18, "diameter_mm": 8, "count": 2, "colours": ["red", "gold"]},
  {"pattern": "strip", "height_mm": 8, "colours": ["green"]},
  {"pattern": "triangles", "height_mm": 16, "count": 2, "colours": ["amber", "blue"]},
  {"pattern": "scallop", "depth_mm": 10, "colours": ["red"]}
 ]
}
```

- **`height_mm`** is the band's height down the dome, along it. The heights add up to the dome's side, from its opening's edge to its hem, which the reply gives (`meridian_mm`: 161.18 mm for a dome 200 across and 130 tall). One band may leave its height out, and takes what the others leave. Heights that don't add up are refused, saying both figures.
- **`lead_mm`** is each lead line's width, 1.4 unless given. **`colours`** gives the rgb of any colour the bench has no name for.
- **Each pattern** is laid once in a repeat, and its figures are its own. A figure is to the middle of a lead line, but a jewel's diameter, which is its glass:

| Pattern | Its cells in one repeat | Its figures | Its `colours`, in order |
|---|---|---|---|
| `grid` | `rows` by `columns` cells, between lines down and round the dome | `rows`, `columns`, each 1 unless given | cell (row, column) takes colour row + column, counted round the list, so two colours make a chequer |
| `swag` | a drape hung between the repeat's two sides, and the ground under it | `depth_mm`, how far its middle hangs under its ends; `shoulder_mm`, how far its ends are under the band's top: half of what the depth leaves unless given | the drape, then the ground |
| `jewels` | `count` round jewels on the band's middle, each with a line up and a line down from it, so the ground beside it is two pieces and no piece surrounds another | `diameter_mm`, the jewel's glass; `count`, 1 unless given | the jewel, then the ground |
| `strip` | `count` pieces side by side | `count`, 1 unless given | each piece in turn |
| `triangles` | `count` triangles point down from the band's top, `count` − 1 point up between them, and half of one at each side | `count`, 1 unless given | those that point down, then those that point up |
| `scallop` | `count` cells whose bottom edge is the dome's hem, each curving `depth_mm` down from its sides to its middle. The last band only | `depth_mm`; `count`, 1 unless given | each cell in turn |

- **Lines meet as lines, by construction.** Each band's top and bottom are lines all the way round, each repeat's sides are lines from the top to the hem, and every other line runs from one of those to another. So no line ends in glass, no piece is inside another, the dome can be cut at any repeat's side, and it bends at any band's edge.
- **What isn't refused is still checked.** A cell its lead leaves no glass in is refused, saying which band. A cell that's a sliver, or a ground with a thin neck beside a jewel, is made, and `pieces check` on the slice flags it.

### The dome's map

- **The surface** is half an ellipsoid, open at its top: its side is a quarter of an ellipse, half `--diameter` out and `--height` up, turned round the dome's axis. It's a hemisphere where the height is half the diameter. `--top` is the opening at its top, across, a fifth of the diameter unless given: it's for the lamp's fitting, and slices that met at a point would have no width there. At 200 by 130 with 12 repeats, a slice is about 161 mm from top to hem and 52 mm across at the hem, as M20 planned.
- **The map is the dome's chart.** x is the way round, in mm as it is at the hem, from 0 to the hem's whole length; y is up the dome from the hem, along it. It's true to size up and down, and round the hem. Nearer the top everything is drawn wider than it is, by the hem's radius over the dome's there.
- **A piece is its cell less half the lead along each line, on the dome itself:** a distance round is the angle times the dome's radius at that point, so the lead is as wide near the top as at the hem, and wider on the chart near the top. The dome's top and hem are the glass's own edges, as a panel's edge is.
- **The picture** comes with the map, as a trace's does, since a shade is judged by eye: the dome in its colours from the side and from 35° over it, one slice of its repeats laid flat with its pieces numbered and each fold's bend, and the chart. This is the six-band dome above:

![A dome of six bands from the side and from above, one slice laid flat with its folds, and the dome's chart](pieces-dome.png)

- **`surface`** says so: `kind` `dome`, `profile`, `diameter_mm`, `height_mm`, `top_mm`, `meridian_mm`, `repeats`, each band's figures and where it lies, and the glass share on the dome.
- **`check`, the fixes and `build` read a flat panel,** so on this map their widths and areas aren't the glass's, and `check` says so. Cut it first.

### A slice's map

`pieces flatten MAP --slices N` writes `MAP's name.slice-01.pieces.json` and so on, one for each slice. N is the map's repeats unless given, and the cuts are evenly round from the map's x = 0. A cut that crosses a piece is refused, naming the pieces: 12 repeats cut into 12, 6, 4 or 3.

- **A slice is a stack of flat rows.** A fold is a lead line that runs all the way round: each height no piece of the map reaches across, read from the map as it is now. Between two folds a slice is one flat row, its four corners on the dome where its folds meet its cuts.
- **How many rows.** A slice folds at every lead line that runs all the way round, so its rows are those lines and one: 7 for the six-band dome. That's the most a map allows, and the nearest its slices come to the curve. `--rows R` asks for fewer: it then folds at the R − 1 lines that leave its rows nearest the dome, every way of choosing them tried, and is flat across the rest. The reply says the rows it used of those the map allows, how far they stand from the dome, and for every count what that distance and the sharpest bend would be (`rows_choice`), so rows are traded against bends by eye: on the six-band dome 7 rows stand 4.17 mm off with folds up to 16.0°, 4 rows 4.46 mm with folds up to 23.6°, and 2 rows 10.02 mm with one fold of 35.2°. More rows than the map has lines for come from the bands file: another band, or another row of a grid.
- **A place on the dome goes to the row's place** as far between its folds, by the way down the dome, and as far between its cuts, by the angle round. A line down the dome stays straight, and a line round it becomes a straight line across, so a slice bends along straight lines. A flat row is a little shorter and narrower than the dome it stands for, and away from a slice's middle its lines down the dome lean toward the top, so a shape is a little off true there. On the six-band test dome the lead between two neighbours reads 1.34 to 1.40 mm flat where the dome's is 1.4, and a round jewel of 8 mm, a quarter of the way across its slice, is 7.70 by 8.13 mm (`~/print-shop/proofs/m20-dome/six/`).
- **It's drawn as seen from outside the dome,** its hem at the bottom, in mm from its outline's bottom-left.
- **Its panel's edge is the glass's edge,** half a lead inside each cut's middle. So `pieces build MAP --border 0.7`, half the lead, puts the frame's edge on the cut's middle, and two slices meet in one line as wide as the lead. A wider border overlaps its neighbour's.
- **`surface`** holds what `build --seam`, `came`, `ring` and `seam` read, each y in the map's own mm:

| Key | It holds |
|---|---|
| `kind`, `of`, `dome` | `dome-slice`, the dome's map it was cut from, and that dome's size |
| `slice`, `slices`, `turn_deg` | which slice of how many, and its middle's angle round the dome |
| `hem` | where the slice's middle meets the hem: `at`, on the map; `out_mm`, how far that is from the dome's axis; `z_mm`, its height; `tilt_deg`, the lowest row's tilt from level |
| `rows` | each row from the hem up: `y_mm`, its bottom and top; `tilt_deg`; `join_deg`, the angle between it and its neighbour's row across a cut |
| `folds` | each fold from the hem up: `y_mm`, and `bend_deg`, the angle the line bends through, toward the dome's axis |
| `edges` | `left` and `right`: `slice`, the neighbour it's shared with; `half_line_mm`, from the panel's edge to the cut's middle; `flat`, the cut's middle on the map, a point at the hem, each fold and the top; `on_dome`, those points in space, x, y, z from the dome's axis at the hem's height; `join_deg`, each row's |
| `dome_pieces` | each piece's number on the dome's map, in the slice's own order |

- **Bent back, a slice gives the dome back.** From the hem's place and tilt, each row runs on by its length and turns by its fold's bend; the slice is then turned `turn_deg` round the axis. `flatten` does this from each file it wrote, and holds it to the dome: each corner within `--tolerance`, 0.01 mm, of its place by the ellipse and the angle round, each piece's points as near the flat through their row's corners, and each edge as near its neighbour's. Further apart is `DISAGREE`.
- **How far the flat rows stand from the curved dome** between their corners is a reading (`rows_off_dome_mm`), at least the chord across a slice at the hem: 3.4 mm for 12 slices of a 200 mm dome, and 4.2 with a row 33 mm tall there. It's a limit only where `--max-off` gives one. More slices, or more lines round the dome, bring it nearer.
- **Slices that are the same** are said (`alike`), and written point for point the same, so one check and one build stand for each group.
- **`--bed X,Y`** is the bed each has to fit, 256 by 256 unless given: `FAIL` where one doesn't.
- **A fix on a slice keeps its `surface`.** One that joins two pieces across a fold leaves glass where the slice bends: a slice bends only along lead, so don't.

### The seams between slices

(mqucifer/print-shop#166, mqucifer/print-shop#190.) The Sponsor, 2026-11-18: "I'm not a fan of glued seems for 3d prints. It needs some mechanical hold." So a seam is held as a glass worker's is, by came, and the shade is kept round by a ring at its hem and its top. Pins in the seam came first and were dropped: on a lead of 1.4 mm each half of a seam's line is 0.7 mm, too thin to hide a pin's hole. The first came was an H with a flange over each slice's outer face, and on the outside each seam showed a raised strip 2.9 mm wide and 0.8 mm proud over lead lines otherwise 1.4 and flat. The Sponsor, 2026-11-20: "Not a great look on the face", and the seam "should be hidden". So a seam is held from the inside only, and on the outer face it's the two slices' edges and the gap between them.

**The seam, `pieces build SLICE ... --seam`.** Two neighbouring slices stand at an angle to each other, a different one at each flat row: `join_deg`. So a slice's long edge is a row of straight lengths, one a row, and each is bevelled by half the join there. The two faces are then parallel to the plane through the dome's axis and the cut, and stand face to face.

- **The faces stand `--seam-gap` apart,** 0.6 mm unless given, each half of it back from the cut's middle. Nothing lies in the gap.
- **The frame's inner face lies on the slice's rows,** whose corners are on the dome. A length's face leans out toward the outer face, the one the map is seen from, by its bevel. So a bevel takes no lead from beside a pocket: only the gap does.
- **Each length has a groove in the inner face** for a came strip's rib: 0.6 mm wide and 0.4 deep, 0.4 mm in from the seam's face, and running 0.25 mm past each end of its strip. It's a box square to the frame, with its roof a bridge 0.6 mm across as the frame prints, on its inner face. Under a pane's lip it leaves 0.4 mm of lip over it, two layers, where the pocket's floor is at 0.8.
- **`--border` is then the frame at the top and the hem only.** At a seam the frame's side is set by the cut.
- **The reply gives** each length's bevel (`seam`), the gap (`seam_gap_mm`), the least lead a seam leaves beside a pocket (`seam_wall_mm`), each groove (`grooves`, `groove_mm`), the least lead between a groove and a pane's opening (`groove_wall_mm`), and the lip over a groove (`lip_over_groove_mm`).
- **What's refused, with nothing built:** a face that leaves under 0.4 mm of lead, a nozzle's width, beside a pocket at the pocket's floor, or stands back past a pane's edge at the inner face; and a groove that leaves under 0.4 mm of lead beside a pane's opening, or under 0.4 mm of lip over it. Each place is named with its figure, and the reply says the lead that would leave room (`lead_needed_mm`): each mm the lead is wider takes each opening half a mm further from the cut's middle. On a lead of 1.4 mm and a frame 3 mm thick at 12 slices, a gap of 0.6 leaves 0.45 mm beside a pocket, and a groove 0.57 mm beside an opening at a lip of 1.2; a lip of 0.9 leaves it 0.27, and is refused with a lead of 1.7 needed.
- **Second method.** Each join by the rows' own corners on the dome, against `flatten`'s figure: apart by 0.01° is `DISAGREE`. Each seam's face read back from the frame, against its bevel. Each groove asked of the frame at its middle: empty where the rib goes, and solid on both sides of it and over it. The frame's volume by OpenCascade, against its sections in Shapely at 13 heights less the grooves. The dome's own surface turns a little more than its flat rows do: that's the curve's angle and not the rows', another thing measured, so it's a note.

**Why this hold.** The Sponsor's brief left the hold to the build, with two named: a barb into a groove in the seam's face, and a flush flange in a rebate along the inner face. Neither fits a lead of 1.4 mm:

- **A barb in the seam's face** needs something in the gap to carry it, and a gap of 0.6 mm less the Sponsor's slide fit of 0.15 a side leaves 0.3 mm: under one line, where a strip has nothing under two (0.8 mm). Widening the gap takes lead from beside the pockets, and a groove in the seam's face comes out of the 0.45 mm of lead beside one.
- **A flange in a rebate along the inner face:** a frame prints on its inner face, so a rebate open to the seam has its roof printed in the air, and a rebate open on that side doesn't stop the two slices parting.
- **A groove closed on both sides** is a bridge as it prints, it lies under the lip where the frame is solid, and its seam-side wall is what holds the slice to the strip.

**The came strips, `pieces came SLICE --thickness T --lip L`.** One strip for each straight length of the slice's right seam: a bar inside the dome, over both slices' inner faces, with a rib into each slice's groove.

![A came strip's section on two slices' edges: a bar inside the dome under both inner faces, a rib in a groove in each, and nothing over the outer face or in the gap](pieces-came.png)

- **The bar's top is the two inner faces,** at the angle between the slices there, and its underside is flat. It reaches past each groove's far wall, 1.7 mm from the cut's middle unless `--bar REACH,THICK` says, and is 0.8 mm thick at each edge, its ends square to each slice's face. Across, it's 3.3 mm, inside the dome.
- **Each rib is square to its slice's inner face,** so the two stand `join_deg` apart. It's the groove's 0.6 mm and `--grip` on each side, 0.10 unless given, the Sponsor's PETG snap: 0.8 mm. It's 0.3 mm tall, `--play` (0.1) short of the groove's roof.
- **How it holds.** A strip goes on one slice, pressed along that slice's own normal, and the next slice is pressed onto it along its own. The ribs aren't parallel, so once both slices are on, the strip comes off neither: each rib against its groove's seam-side wall holds the two edges together, and the bar under both inner faces holds them in line. The rings at the top and the hem keep the shade round. How hard a rib is to press home, and how much it holds by, are PETG's: the snap is the Sponsor's figure.
- **A strip never reaches a pane's opening.** It may cover the lead beside the seam and the lip over the pane's edge, `--lip`, the least the frames were built with. One that reaches further is refused, saying the reach that fits.
- **A strip stops short of a fold** by 0.5 mm, and of the hem and the top by `--hem` and `--top`, 5 mm unless given, where the rings are. `build` cuts its grooves for those defaults: a strip made longer than its groove is found by `pieces seam`.
- **Printing.** A strip lies on its bar's flat underside, its length along the bed and its ribs up, each leaning by half the join there, 15° at the most. Nothing in it is narrower than two lines, 0.8 mm, read by rays square to its outline (`least_feature_mm`), and it stands on its whole underside (`on_bed_mm2`: 72 mm² for the shortest strip on the test dome, where the H stood on two flanges' ends, 36 mm²). The reply's `prints` reads that from each strip as laid: nothing in the air and no bridge.
- **It writes** `came/strip-01.step` and so on, each laid for the bed; `came/placed-A-B.step`, the strips where they sit on the seam; and `came/section.png`, the section on both slices' edges, with each slice's lead up to its nearest pane's opening and the glass past it. A dome's other seams take the same strips where its slices are alike.
- **`--hold h`** makes mqucifer/print-shop#166's strip, kept to read against: an H that clips over both edges, with a web in the gap and a flange over each slice's outer face and its inner (`--flange REACH,THICK`, 1.5 and 0.8 mm), each ending in a bead that stands `--grip` (0.05) into its face. It stands 0.85 mm proud of the outer face, and its web and beads are under two lines, so `came` makes it and says `FAIL`.
- **Second method:** each strip's angle and its rib's width read back from its own faces, and its volume against its section's area in Shapely.

**The rings, `pieces ring SLICE --thickness T`.** Each has a groove `--depth` deep (4 mm) that takes every slice's edge, the frame's thickness and `--play` (0.2) across, with walls `--wall` thick (1.2).

- **The hem ring** is one part, a channel that opens upward. A scalloped hem isn't one level edge, so it has no hem ring, and the reply says so.
- **The top ring is two parts,** a seat under the slices' top edges and a cap over them. Near its top a dome's rows lie nearly level, 25° on the test dome, so one part's groove would have a wall printed in the air. Each part prints with its sloping face up, the cap the other way up (`-laid` files).
- **The hole** through both, `--hole` (10 mm across its flats), is for the lamp's own fitting to hold the two together. It's a stated figure until that fitting is chosen.
- **`--border`** is `build`'s, half the map's lead unless given: where the frame's hem and top edges are.
- **Second method:** each of the slices' edges, at its middle, asked of the rings: solid just past the frame's outer face, its inner and its end, and empty where the edge goes.

**Two slices placed, `pieces seam A B --frames FA FB [--came FILE] [--rings FILE...]`.** Each frame is cut at its folds into its flat rows, and each row is set where its slice's map puts it: bent by the folds from the hem up, and turned round the dome's axis.

- **At each length:** how far off parallel the two faces are (`faces_apart_deg`), how far apart they stand (`gap_mm`, `gap_least_mm`) against `--gap`, the gap they were built for, and what the two rows share (`overlap_mm3`).
- **`--came`** reads the strips as `pieces came` placed them, each against the two rows it's on, from its corners: what of it lies over each slice's outer face (`over_outer_face`, the strips that do, and `over_outer_face_mm`, how proud) and its inner (`over_inner_face_mm`); how it holds each slice, by a rib in its groove with the strip under the inner face, or by a channel round its edge (`strips_holding`, and each strip's `holds`); how far it presses into a slice (`press_mm`, held to `--press`, 0.1 mm, the snap); and each place its end lies over a pane's opening (`strips_over_openings`).
- **Verdict:** `OK` where the faces stand the gap apart within 0.05 mm, nothing is shared, every strip holds both slices and lies over neither outer face nor any opening, and the edges are in the grooves. `INTERFERE` where slices, strips or rings share more than the grip. `FAIL` where the faces stand another gap apart, a strip lies over an outer face, doesn't hold both slices or lies over an opening, or an edge isn't in a groove. Two slices that aren't neighbours are `NO ANSWER`.
- **It writes the two slices as placed** (`placed`, and each slice's own file beside it), for `render`:

![Two neighbouring slices of a twelve-slice test dome, bent by their folds and placed in the hem ring and the top ring's seat and cap, with the came strips along their seam: from the side, on the outer faces, the seam is the two slices' edges, and from above the strips show inside the dome](pieces-seam.png)

- **Second method:** points, with no boolean. Each face's own corners, moved 0.02 mm into their own row, are asked whether they're inside the other row too; and the nearest the two rows come is read by OpenCascade's distance between shapes. What lies over an outer face is read again by points 0.3 mm past it, from the slice's edge 2 mm in: apart from the corners' reading is `DISAGREE`.
- **What it can't read:** how a heated lead line bends. Each row is placed as a rigid flat piece, so they overlap a little at a fold's inner side, and a real seam is as true as its folds are bent.
