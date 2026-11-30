---
name: designing-stained-glass
description: Designs a printed stained-glass piece, a frame of leading with panes set in at a pause, from the 2D layout through each bench check. Use when the request's kind is stained glass, or it asks for panes, leading, lips, a sun-catcher or a panel that light passes through, and before settling needs for light, lips, pane thickness or a hanging hole.
---

# Designing stained glass

A printed stained-glass piece is a frame printed in plastic, with panes printed apart and set into it at a pause, then printed over so the frame's shape holds them. Nothing is glued. This skill is the workflow, the terms, and the exact checks. The design itself is yours.

## The terms

Each is used in one sense only, here and in every bench reply.

- **cell**: one region of the 2D layout, where one pane goes.
- **pane**: the piece of glass for one cell: its own file, such as `pane_1.step`.
- **leading**: the frame between cells, as a person sees it from the front. It has to be one piece.
- **pocket**: the space in the frame a pane sits in, from the pocket's floor to its top.
- **play**: the gap all round between a pane's edge and its pocket's wall.
- **opening**: where light passes through the frame: the pocket less its lips.
- **lip**: the frame over a pane's edge, on each face. Its width is said before or after play.
- **lip before play**: from the pocket's wall to the opening's edge.
- **lip after play**: the lip before play less the play: how far the lip covers the pane, with the pane in the middle of its pocket. `capture`'s `least_lip_mm`.
- **rim**: a request's figure for a lip before play, unless it says after: its **full rim**, the most a pane has, and its **smallest rim**, the least.

With play of 0.25 mm and the opening 1.2 mm in from the pocket's wall, the lip before play is 1.2 mm and the lip after play 0.95 mm.

## The workflow

Copy this checklist into your notes and tick it off as you go:

```
- [ ] 1. How the piece is built, written down
- [ ] 2. The 2D layout, checked
- [ ] 3. Every height named once
- [ ] 4. The needs, each with what it measures and the request's own limits
- [ ] 5. The frame and the panes in 3D
- [ ] 6. Each bench check: run it, fix, run it again, until it passes
- [ ] 7. `ask` or `done`
```

If the request has `## Stops`, each stop goes where it names: the plan after step 1, the 2D layout after step 2. Show it with `ask` and wait for the pick before going on.

### 1. How the piece is built

Before any layout, write down how the reference and the request are built, not only what they show: the cells, the leading between them, and what joins the leading into one piece. A ring of cells is held to the next ring and to the border by bars across it. A ring with no bars falls out of the frame as a separate piece, and a floor under the panes isn't the fix, as it blocks the light.

### 2. The 2D layout

Lay the piece out flat first, as numbers, and check it with Shapely before any CAD. The numbers are the layout: each circle's centre and radius, each bar's angle and width, each straight cell's corners, the leading, the play and the rims, as constants at the top of the script. Shapely checks them in 2D. In 3D, step 5 builds the solids from the same numbers with CadQuery's own curves, never from Shapely's points: Shapely's circles are polygons.

- Split the outline into cells that share their edges. Don't cut holes from a solid: that leaves separate bodies, and panes that merge.
- Take every shape of a cell from that one cell, by offsets, so they always fit:

```python
import shapely

leading = 1.0  # the leading's width between cells, mm
play = 0.25  # from the request
rim = 1.2  # the request's full rim: a lip before play, from the pocket's wall
pocket = cell.buffer(-leading / 2, join_style="mitre")
pane = pocket.buffer(-play, join_style="mitre")
opening = pocket.buffer(-rim, join_style="mitre")
frame_2d = outline.difference(
    shapely.unary_union([c.buffer(-leading / 2, join_style="mitre") for c in cells])
)
assert frame_2d.geom_type == "Polygon", "the leading is in pieces: add bars"
```

- **The leading is one piece:** `frame_2d.geom_type == "Polygon"`. A `MultiPolygon` is a frame in pieces. Add bars until it's one, before any CAD.
- **Every rim starts at the full rim:** give every cell the request's full rim, and never less than its smallest rim. Don't work out a smaller one yourself. After you build, `capture` measures how much of each pane its rim leaves visible, and tells you which panes need a smaller rim and exactly what, or which pane to remove (step 6). Keep the rim of each cell a number of its own in the script, so one can change.
- **No sharp tips:** a cell that tapers to a point (a triangle's apex, a feather's tip) gets its tip cut off or rounded in 2D, so no pane or pocket is narrower than two nozzle widths (0.8 mm).
- Draw the layout to a picture with matplotlib and `read` it, each cell in its colour, before going on.

### 3. Heights

Name each height once at the top of the script, and derive every other from those: the pocket's floor, the pane's thickness, the lip's thickness above and below. The pocket's top is its floor plus the pane's thickness plus the room the request asks over it. Pass z to one helper that makes every solid, and print each solid's z range after each run. Parts at the wrong height cost more runs than anything else.

### 4. The needs

Each bench need gives `measures`, what it's about, and its command has to measure that. Every limit is the request's, quoted. If the request gives no figure for something it asks, ask with `questions`: there's no default.

| The request asks | `measures` | Its check |
|---|---|---|
| light through each pane | `light` | `light FRAME PANE... --min-open P` (P in percent) |
| panes no thicker than | `pane-thickness` | `thickness PANE... --max T` |
| each pane held by its lips, at a full rim and a smallest rim, with a share of each pane visible | `pane-hold` | `capture FRAME --pocket-z Z --clearance PLAY --pane-thickness T --full-rim R --least-rim R2 --min-visible P --panes N` |
| each pane held by one lip all round | `pane-hold` | `capture FRAME --pocket-z Z --clearance PLAY --pane-thickness T --min-lip M --panes N` |
| the frame in one piece | `one-piece` | `thin FRAME --one-body` |
| wall round the hanging hole | `wall` | `wall FRAME --hole X,Y,Z --min-wall W` |
| room over the pane at the pause | `insert` | `pause FRAME --pocket-z Z --pane-thickness T --min-room R` |

- `--pocket-z` is a height inside the pocket, never on a level face: the pocket's floor plus half the pane's thickness.
- `--full-rim` and `--least-rim` are the request's rims, before play, as it gives them; if it gives them after play, add the play. `--min-visible` is its share of each pane visible, in percent. `--clearance` is the play.
- `--min-lip` is one lip for every pane, the lip after play less the play again, for a pane slid to one side. Use it only where the request gives one lip and no visible share.
- `--panes` is the number of panes, from the layout.
- The hanging need is `wall` at the hole. `info`'s size and `thin`'s thinnest figures are the whole part's, not the wall round a hole.

`references/checks.md` (the skill `checking-stained-glass`) says what each of these answers and how to read it.

### 5. The frame and the panes

Build the solids last, from the layout's numbers: the frame with each pocket and opening cut at its heights, and each pane as its own file. The panes are named by cell, `pane_1.step` and so on, and the frame is one file, or two if the request prints a cap apart.

**Build curves as curves.** A circle, an arc or a rounded corner is built with CadQuery's own: `circle`, `threePointArc` or `radiusArc` between two points, `offset2D(d, kind="arc")` to round corners, or a `Sketch`. Each shape that's an offset of a cell in 2D is the cell built again from its numbers, further in: the pocket `leading / 2` in, the pane `leading / 2 + play` in, the opening `leading / 2 + rim` in. A circle `inset` in is `circle(r - inset)`, a ring `circle(r1 - inset).circle(r0 + inset)`, and a bar between cells is cut `2 * inset` wide. One function of the inset makes them all, so they always fit:

```python
import math

import cadquery as cq

R_OUT, R_RING, R_DISC, BARS = 40.0, 36.0, 15.0, 6  # a disc, a ring of cells split by bars
LEADING, PLAY, RIM = 1.0, 0.25, 1.2
FLOOR, PANE, ROOM, HEIGHT = 1.5, 1.0, 0.2, 4.0  # step 3's heights


def cells(inset, z0, z1):
    """Every cell, `inset` in from its edges, from z0 to z1: true circles, cut by straight bars."""
    at = cq.Workplane("XY").workplane(offset=z0)
    ring = at.circle(R_RING - inset).circle(R_DISC + inset).extrude(z1 - z0)
    for k in range(BARS):
        bar = at.transformed(rotate=(0, 0, 360 * k / BARS)).center((R_DISC + R_RING) / 2, 0)
        ring = ring.cut(bar.rect(R_RING - R_DISC + 2, 2 * inset).extrude(z1 - z0))
    return ring.union(at.circle(R_DISC - inset).extrude(z1 - z0))


frame = (
    cq.Workplane("XY").circle(R_OUT).extrude(HEIGHT)
    .cut(cells(LEADING / 2, FLOOR, FLOOR + PANE + ROOM))  # the pockets
    .cut(cells(LEADING / 2 + RIM, 0, HEIGHT))  # the openings, through
)
panes = cells(LEADING / 2 + PLAY, FLOOR, FLOOR + PANE).solids().vals()
assert len(frame.solids().vals()) == 1 and len(panes) == 1 + BARS
assert {f.geomType() for f in frame.val().Faces()} <= {"PLANE", "CYLINDER"}  # no strips
```

- **Check it's the layout you checked:** each solid's volume over its height is its cell's area in Shapely, at `quad_segs=64`, to 0.1%.
- **Straight sides are exact as polygons.** A cell whose sides are all straight can be extruded from its Shapely offset's points with `polyline(...).close()`.
- **Where only a polygon will do,** such as a free curve with no centre or radius, give its curves a `quad_segs` and know the error: a circle of radius R is off by up to R·(1 − cos(45°/quad_segs)). At Shapely's default of 16, an 80 mm ring is 0.048 mm off, a fifth of 0.25 mm of play; at 64 it's 0.003 mm. Or draw it with `spline` through the points, which is a curve.
- **Never extrude a circle or a round join from Shapely with `polyline`.** It's stored as flat strips, a face for each segment: such a ring was 130 faces and 491 kB where circles make 4 faces and 10 kB, and the slicer loses its arcs. `info` reports the flat faces under 1 mm across.

`cadquery-sketch-extrude` has the same step for any part.

### 6. Each bench check

Run each check at the need's own command, the one you'll settle or settled. Then:

1. Read the verdict and the numbers before any picture.
2. If it fails, fix the design: the layout, a lip, a height. Never change the check's limit, or its settings, to pass. A `--min-lip`, `--min-open` or `--max` other than the need's isn't the need, and `done` runs the need's.
3. Run the same check again.
4. Go on to the next check only when this one passes.

Run them in this order, as each depends on the one before:

1. `thin FRAME --one-body`: the frame is one piece.
2. `thin PANE` on **every** pane, one file at a time. A pane that fails `thin` can't be printed, whatever the others do: fix that file and run `thin` on it again before touching the next.
3. `capture`: every pane is held on both faces, and each rim is right. Its reply names each pane to change, and what to do:
   - "set this pane's rim to X mm before play": set that cell's rim to exactly X, nothing else, and run `capture` again.
   - "remove this pane": even the smallest rim hides too much of it. Take its cell out of the layout, joining it to the leading or to a neighbouring cell, and run every check again.
4. `light`: every pane lets the light through.
5. `thickness`: no pane is over the request's limit.
6. `wall` at the hanging hole, and `pause`, if the request asks for them.

A change for one check can break another, as a narrower rim lets more light through and holds less. After a fix, run the earlier checks again.

When a check keeps failing and you can't see why, cut a section at its height (`render FRAME --section Z`) and read its verdict, then its picture. If it still fails after that, show what you have with `ask` and say what's in the way.

### 7. Asking and done

`ask` draws a sheet: give each pane its colour and the frame grey in `looks`, and add a cut through a pane in its pocket (`cuts`: `x=X,y=Y0:Y1`). Say what each picture shows as drawn. `done` names the frame and every pane in `part`, and gives `glass`: each frame with its panes, `pocket_z` (a height inside the pockets, as for `capture`), `clearance` (the play), `pane_thickness`, and `with` any other part of the frame. Every file of `part` is in it. With it the harness runs `light` and `capture` on every pane itself, at `done` and at each `ask`, whatever the needs say, and neither can be set aside: every piece is held and lets the light through. At `ask`, `glass` is optional, and the latest one is used.

<!-- print-shop's additions, after the measured text (mqucifer/print-shop#54) -->

## Print-shop's additions to the steps (mqucifer/print-shop#61)

### Step 2: every cell from pieces

Make each cell, and any figure in the layout, from simple shapes, joined, cut and offset, each
placed by numbers at the top of the script: circles, rectangles, bars and polygons of a few
straight sides. Never trace an outline point by point. A figure is pieces: a body a circle, a
head a smaller one, each leg a bar, joined with `union` and rounded with `buffer`. In one run,
one U-shaped outline traced point by point took seven calls of long reasoning.

```python
import shapely

BODY_R, HEAD_R, LEG_W, LEG_L = 9.0, 5.0, 2.4, 10.0  # a figure, from the layout's numbers
body = shapely.Point(0, 0).buffer(BODY_R, quad_segs=64)
head = shapely.Point(BODY_R + HEAD_R - 2, 6).buffer(HEAD_R, quad_segs=64)
legs = [shapely.box(x - LEG_W / 2, -BODY_R - LEG_L, x + LEG_W / 2, -BODY_R + 2) for x in (-3, 3)]
figure = shapely.unary_union([body, head, *legs]).buffer(0.8).buffer(-0.8)  # joins rounded
assert figure.geom_type == "Polygon"
```

In 3D the same pieces are CadQuery's `circle`, `rect` and `union` (`cadquery`, in your first
message), built from the same numbers.

### Step 2: read the layout with `layout`

Which cell is which, whether the leading is one piece, the narrowest neck of each cell, and what
each offset leaves of it are read by the bench, not worked out: in one run, twelve calls of long
reasoning went on which piece or neck an inset makes. Write the cells and the leading to a file,
then read it with an inset for each offset you'll cut:

```python
import json

from shapely.geometry import mapping

pieces = {"leading": frame_2d, **{f"cell_{k}": c for k, c in enumerate(cells, start=1)}}
with open("layout.json", "w") as fh:
    json.dump({"pieces": {name: mapping(shape) for name, shape in pieces.items()}}, fh)
```

`bench layout layout.json --inset 0.5 --inset 1.7`, with `leading / 2` for the pocket and
`leading / 2 + rim` for the opening, says of each piece whether it's one piece, its least width,
what each inset leaves (how many parts, the narrowest neck, and where it cuts the cell), and draws
each piece labelled. An opening that an inset cuts in two, or that a cell loses whole, is changed
in the layout before any CAD. `--min-width 0.8` fails any piece narrower than two nozzle widths,
at a tip or a neck, and says where: cut the tip off or widen the neck, as above.

### Step 5: what to read, and a look at what you built

Read for step 5: `cadquery`, in your first message, and `building-curves-from-a-layout`, with
`skill`, before building any curve.

After each build of the frame, cut it through its pockets before reasoning about what it holds:
`render frame.step --cut z=Z` at a height inside the pockets, and a cut upright across one pane in
its pocket, `--cut x=X,y=Y0:Y1`. Whether a pocket is blind or runs through, and what stands in an
opening, are on the cut. In one run, six calls of long reasoning went on how its own frame's
pockets were built, which one cut shows.

### Step 5: a panel that meets given parts on its edge (mqucifer/print-shop#201)

A panel that meets given parts on its edge, such as an apron between a table's legs: build the frame and its panes flat, as step 5 builds them, the glass along z, however the piece stands. Every glass check reads them so. Say where it sits once, in an assembly file's part entry, its turns about the origin's axes and then where it's moved, with its panes in `with`:

```json
{"parts": [{"name": "apron", "file": "apron.step", "layers": "z", "turn": [["x", 90]],
            "at": [0, -200, 400], "with": ["pane_1.step", "pane_2.step"]}]}
```

Each `clearance`, `fit-on` and `render` that names a given file beside it then reads it placed there, and says so, and its file stays flat. Never keep a turned copy of it: two copies drift.

### Step 4: the play round a pane's edge, read at its edge (mqucifer/print-shop#72)

The play the request gives is round the pane's outline, at its edge. Its faces may have another
play, yours to choose so the pause works. `clearance FRAME PANE` reads the pair's least gap,
the tightest face, so where the faces' play is smaller it reads that, and the edge's need fails.
In one run the edge play was 0.25 and the faces 0.15: `clearance` read 0.15, a section through
the pocket was refused at `done`, and five rounds went on it. Read the edge's play with a box
round the pane's edge, between its two faces, on the frame and the pane as they are:

| The request asks | `measures` | Its check |
|---|---|---|
| play P round each pane's edge | `fit` | `clearance FRAME PANE --box edge=X0,Y0,Z0,X1,Y1,Z1 --min-gap P --max-gap P`, `number` `pairs.0.places.edge.gap_mm`, `at_least` P, `at_most` P |

- **The box:** across one edge of the pane, from inside its outline to past the pocket's wall,
  and in z from just above the pane's underside to just below its top, so neither face's play
  is in it: for a pane from z=0 to 1.2 with its +x edge at x=10, `edge=9.6,-3,0.1,10.6,3,1.1`.
  A box round a rounded corner reads the same play there.
- **The faces' play** is a box above the pane's top face, under the lip, clear of its edge:
  `face=X0,Y0,Z0,X1,Y1,Z1` from below the pane's top to above the pocket's ceiling.
- **Where the play is the same on the edge and the faces,** the pair's own `pairs.0.gap_mm` is it,
  and no box is needed.
- `capture --clearance P` builds its own pane at P and reads it back, so it never checks the play:
  the play's need is `clearance` on the given pane or the pane's file.
- A figure at its limit passes, to a millionth of a millimetre: 0.25 passes at 0.25, and the
  reply says a figure past its limit with enough places to show it, such as 0.4001 over 0.4.

### Step 7: the pause is `pause`'s reading (mqucifer/print-shop#66)

With `glass`, the harness runs `pause` on each frame too, beside `light` and `capture`, at its
`pocket_z` and `pane_thickness`, and it can't be set aside: it fails where the pane stands above
the last layer before its pocket closes, as the nozzle would meet it. Give the pause in your
closing words as `pause` reads it, the layer and its z, never as the pocket's floor: in two runs
the closing words put the pause at the pocket's floor, neither ran `pause`, and both were wrong. Where it fails, raise the pocket's ceiling to the first
layer line over the pane, or set the pane lower.

### Step 7: what isn't the part goes in `scratch/` (mqucifer/print-shop#315)

A placed or exploded compound to draw, a turned copy to cut, a gauge: write it under `scratch/`
in your working directory. It's drawn when an `ask` names it, and each picture says it shows
scratch files, but nothing reads it as the part: no `thin`, no glass check, no description, no
clean run. `done` refuses a `part` or a `script` there, so write the frame and panes outside it.

## From a picture: the piece map (mqucifer/print-shop#152, mqucifer/print-shop#153)

Where the request gives a stained-glass picture, flat colours between dark lines, its pieces
aren't yours to work out, and no geometry code of yours reads or fixes them: the bench does,
with `pieces`. In one run about 250 calls went on such code before the plan. The picture's
pieces are the layout, so steps 2, 3 and 5 are these five, in this order:

```
- [ ] a. Trace: `pieces trace PICTURE --width MM`
- [ ] b. Check: `pieces check MAP --lip FULL,LEAST --min-visible S`, as you'll build
- [ ] c. Fix each flagged piece or place by its own flag, and keep the rest: one command for one fix, `pieces fix MAP STEPS` for several
- [ ] d. Check again, until no flag is left that the request doesn't keep
- [ ] e. Build: `pieces build MAP --thickness T --pane P --lip FULL,LEAST --play C --min-visible S`
```

`pieces trace` writes a **piece map**: each piece of glass, numbered, with its outline and its
colour, and the lead between them. Its picture comes to you, each piece numbered and each rule
break marked. `pieces check` reads the map against what glass cutting allows, and names each
piece that breaks a rule, with where. Each flag has one way to fix it, the usual one. Any fix
that leaves no flag the request doesn't keep will do:

| Flag | It is | One way to fix it |
|---|---|---|
| `dead-end` | a lead line that ends in mid-glass | `pieces extend MAP --at X,Y` runs it on to the next line or the edge, or `pieces drop-line MAP --at X,Y` takes it out |
| `sliver`, `small` | a piece too narrow or too small to handle | one way: `pieces merge MAP A B` joins it to a neighbour B, and the line between them goes. A moved line that widens it is another |
| `neck` | a thin place with wide glass on both sides of it | one way: `pieces split MAP ID --line x1,y1,x2,y2` cuts the piece there, edge to edge. A moved line that widens the neck is another |
| `no-opening` | with `--lip L`: a piece that lip leaves no one opening in, so `pieces build` would refuse it | as its line says: `pieces split` along the line it gives for a waist; `pieces merge` a piece too small for an opening into a neighbour; or a narrower `--lip` for every piece |
| `no-pane` | a piece `pieces build` refuses whatever the lip: the play leaves no one pane of it, or its outline can't be fitted to curves. `check` reads it by the build's own fit, so a map it passes builds | as its line says: `pieces split` across the narrow place it names, or `pieces merge` a thin piece into a neighbour. Where it's the outline's points, a step or two points on each other, with one pane by its pixels, `pieces retrace MAP --box X0,Y0,X1,Y1` round the place draws it again |
| `notch` | a notch deeper than it's wide | one way: `pieces split` from the notch's end to the piece's far edge. A merge with the neighbour in the notch, or a moved line that takes the notch out, is another |
| `gradient` | a colour that runs across one piece: also two colours a merge joined, read from the picture again | `pieces split MAP ID --line x1,y1,x2,y2` where it changes, or keep it one colour and say so |
| `wide-lead` | a patch of lead, not a line | one way: `pieces fill MAP --at X,Y` turns it into glass, shared among the pieces round it. Where it's a dark place in the picture, a shadow and not a line, `pieces retrace MAP --box X0,Y0,X1,Y1 --dark N` reads the picture again there. Moved lines that close the patch are another |
| `thin-lead` | lead between two pieces under a nozzle's width, 0.4 mm: the frame's wall there wouldn't print, and `thin` would fail on it | `pieces widen MAP A B` widens the line where it's thin and keeps it. `pieces merge` takes the line out: only where the two are one colour and the picture doesn't mean the line |

- **The table's fix is one way, not the only one.** A glass cutter splits a neck or a notch,
  merges a sliver and fills a patch of lead, and so can you, but the rule is the flag, not
  the command: any fix after which `pieces check` flags nothing the request doesn't keep
  will do. In one run a notch was split because "the skill's prescription for a notch is
  SPLIT, not merge", the split left a 0.31 mm sliver, and about 75 calls went on working
  round it, though a merge or a moved line met every rule.
- **A fix that breaks another rule isn't the fix.** A split that leaves a sliver, a fill that
  leaves dead ends, a merge that erases a line the picture means: take another way for that
  place, and check again. The same holds for a way a person suggests with a fault: it's a
  suggestion, the fault is what's held, and you say which way you took.
- **Each fix is one piece's, and you choose it.** A filter over every piece is not a fix: an
  opening, a closing, a buffer in and out or a simplification run over all of them rounds every
  corner and drops what it cuts into the lead. In one run that turned 15 to 22% of one band's
  glass into grey patches up to 19 mm wide.
- **Fix the place that's wrong, and keep the rest.** When most of a map is right, don't trace
  the picture again: a new `--dark` or `--palette` changes every line and every colour. In one
  run a tree's shadow read as a patch of lead; the whole picture was traced again at
  `--dark 18`, 41 of its lines broke into dead ends, and dropping them took away the trees,
  the river's course and a band of hill. Four commands each change one place:
  - `pieces retrace MAP --box X0,Y0,X1,Y1 --dark N` traces the picture again inside the box
    only. Nothing outside it moves, and each line that crosses its edge stays and joins the
    line inside. Its reply says any line that ends at the box's edge: make the box larger.
  - `pieces fill MAP --at X,Y` turns a patch of lead into glass, at the point `pieces check`
    gives for it.
  - A retrace, a fill and a moved line each say every piece they changed: its outline's
    points before and after, and whether it builds. `FAIL` names a piece that built before
    and doesn't now: go on from the map you gave it, not the one it wrote, and fix the place
    another way.
  - `pieces paint MAP ID COLOUR` gives one piece another colour, `NAME=#rrggbb` for a new
    one, and says how far it is from the picture's own colour there.
  - `pieces move-line MAP A B --line x1,y1,x2,y2,...` draws the line between two neighbours
    along new points, from one end of the old line to the other.
- **Trace the whole picture again only when most of it is wrong:** a frame that wasn't found,
  or lines missing all over. `pieces trace` with a `--dark` other than 40 says what it cost:
  its pieces, lines and dead ends against the default's. Read that line before you keep it.
- **A thin line the picture means is widened, not merged.** A sun's rays or a river's inner
  lines lie between two pieces of one colour, and a merge erases them: the composition stays.
  `pieces widen` moves each piece's edge back by half of what the line is short, only where
  it's short, so the line keeps its path.
- **A fix becomes glass, not lead.** Each reply says the glass share and the lead's widest point
  before and after, and the share the trace had. A merge or a dropped line adds glass; a split
  takes one line's worth. A share well under the trace's means glass went into the lead.
- **Each fix writes a new map** and says its name: give that one to the next command. Read the
  piece's line in the reply: it says what the piece breaks now.
- **Several fixes go in one call: `pieces fix MAP STEPS`.** Once `pieces check` has named the
  pieces, write the fixes you've chosen as a file of steps, in the order they're to be made,
  and run it with `bench`: one reply says each step's result, and the glass share and the
  lead's widest point before and after. It stops at the first step that's refused and writes
  the map up to it, so fix that step and give the steps left to that map. Use one command for
  one fix, or to try a fix you aren't sure of. A piece's number is what it is by then: a
  merge keeps B's number, and a split's new pieces take the next ones.

```json
[
 {"fix": "merge", "a": 12, "b": 9},
 {"fix": "drop-line", "at": [41.5, 60]},
 {"fix": "split", "piece": 4, "line": [[40, 15.3], [80, 15.3]]},
 {"fix": "extend", "at": [20, 55]},
 {"fix": "widen", "a": 46, "b": 47},
 {"fix": "retrace", "box": [20, 10, 70, 30], "dark": 20},
 {"fix": "fill", "at": [30.2, 20.1]},
 {"fix": "paint", "piece": 7, "colour": "teal", "rgb": [0, 128, 128]},
 {"fix": "move-line", "a": 3, "b": 4, "line": [[30, 0], [26, 10], [30, 20]]}
]
```

- **A note isn't a `DISAGREE`.** A reply's `note:` lines say what a second reading couldn't
  measure the same way: rays that run a slanted neck's long way, or a notch's end too thin for a
  pixel. The flag and its figure stand. `DISAGREE` is two readings of the same thing on
  opposite sides of a limit: read both figures, and don't pick one.
- **Where the request sizes a rim by the share of a pane that stays visible,** give
  `pieces build` and `pieces check` the request's three figures: `--lip FULL,LEAST
  --min-visible S`. Each piece then takes the rim `capture --full-rim FULL --least-rim LEAST
  --min-visible S` will ask of it: the full one where the pane keeps the share, else the
  widest that keeps it. A piece that can't keep it at the least is refused, with its fix.
- **Without a share, every piece takes the lip you give `pieces build`.** A piece with a waist the lip closes
  over is refused, with the line to split it along: splitting it there, as a glass cutter
  splits a neck, is one way, and a merge or a moved line that leaves no waist is another.
  Don't lower the lip for one piece, and don't leave a bar of frame across the glass.
- **`pieces build` makes `frame.step` and one pane file for each colour,** every curve as a
  curve, and its reply gives the checks to run and `done`'s `glass`: the pocket's height, the
  play, the pane's thickness, and how many panes there are. A pane file holds every pane of its
  colour, so `--panes` is the panes, never the files. A piece it can't build is named, with why:
  fix it in the map and build again. Then run step 6's checks on what it built.
- **Where the request wants the lead and the panes level,** a panel that's a surface, build
  with `pieces build ... --flush`. Each pane is then two files: `pane_COLOUR.step`, where it
  sits in the frame, and `pane_COLOUR-laid.step`, body down and raised face up, which is the
  file that prints. Put both in `part`, and give `done` the build's own `glass` number whole:
  `panes` where they sit, `laid` each pane's laid file, `pane_thickness` the body's and
  `face_thickness` the raised face's. The checks of the pane in its frame read `panes`; the
  print readings read `laid`. A flush pane is the flat pane plus its raised face: the same lips,
  openings and light as the flat build, so going flush changes no lip and no `--min-visible`. Name a side in `on_bed` for each laid file, not the panes.
  Each pane where it sits stays in `part`, and a need that reads it stands; at `ask`, a
  variant's `files` hold both of each pane's files too.
- **Your script is the list of fixes,** so `done`'s clean run makes the part again from the
  picture. It calls the bench's own commands, with the steps file you ran. Each command it
  runs is recorded as a bench call of yours, and a `FAIL` inside it is held as any failing
  check is. Run each command with `bench` first, where its reply and its picture come to you,
  and keep the script for the clean run:

```python
import sys

sys.path.insert(0, "/opt/bench")
from bench.cli import main


def bench(*words):
    assert main([str(w) for w in words]) == 0, words


bench("pieces", "trace", "references/scene.png", "--width", 220, "--to", "map-0.json")
bench("pieces", "fix", "map-0.json", "fixes.json", "--to", "map-1.json")  # each fix, in order
bench("pieces", "build", "map-1.json", "--thickness", 3, "--pane", 1, "--lip", "1.2,0.6", "--play", 0.25, "--min-visible", 60)
```

`references/pieces.md` (the skill `reading-a-piece-map`) says what a map holds and how to read
each reply.

## A dome shade, from rules: bands, then flat slices (mqucifer/print-shop#154)

Where the request is a dome shade, one motif repeated round it in bands, its pieces aren't
traced and aren't yours to compute: `pieces dome` makes them from a bands file, and `pieces
flatten` cuts the dome into slices that print flat. A dome of glass is made of flat pieces, and
its curve comes from slight angles along the lead lines, so each slice is checked and built as
a flat panel. Steps 2, 3 and 5 are these, in this order:

```
- [ ] a. Write the bands file: each band's pattern, height and colours, top to hem
- [ ] b. Make the dome: `pieces dome --diameter D --height H --repeats N --bands FILE`
- [ ] c. Cut it: `pieces flatten MAP --slices N`
- [ ] d. Check each different slice: `pieces check SLICE`, and fix the bands file, not the slice
- [ ] e. Build each different slice: `pieces build SLICE ... --border HALF-THE-LEAD`
- [ ] f. Where the slices are to be joined: build with `--seam`, then `pieces came`, `pieces ring` and `pieces seam`
```

- **The bands file is the design.** A band is a `grid`, a `swag`, `jewels`, a `strip`,
  `triangles` or a `scallop` hem, with its height down the dome and its few figures.
  `references/pieces.md` has each one's figures. The heights add up to the dome's side, which
  `pieces dome` says: leave one band's height out and it takes the rest.
- **Use `dome` and `flatten` only for a dome.** A flat panel from a picture is `pieces trace`,
  and a flat panel of your own layout is step 2.
- **Never check or build the dome's own map:** it's a chart, drawn wider than the dome near its
  top. Its slices are true to size.
- **A flag on a slice is fixed in the bands file,** so every slice gets it: a sliver wants fewer
  columns or a taller band, a neck beside a jewel a smaller jewel or a taller band. Then make
  the dome and cut it again. A fix on one slice leaves the other slices as they were.
- **Look at `dome`'s picture** before going on: the dome from the side and from above, and
  one slice laid flat. A shade is judged by eye, so show it at the layout's stop.
- **`flatten`'s reply** says which slices are the same map (`alike`): check and build one of
  each group. It gives each fold's height and the angle it bends through, how many flat rows
  a slice is, and how far they stand from the curved dome, with what fewer rows would give
  (`--rows`). Bending the slices isn't this step.
- **Build with the border the reply gives,** half the lead: the frame's edge is then the middle
  of the cut line, and two slices meet in one line. Then run step 6's checks on what it built.
- **Use `--seam` where the request has the slices joined into a shade** (mqucifer/print-shop#166):
  `pieces build SLICE ... --seam` bevels each straight length of a slice's two long edges by
  half the angle between the slices there, leaves a gap between two neighbours, and cuts a
  groove in the inner face along each for a came strip's rib. A slice printed on its own, as a
  flat panel, has no seam.
- **A seam that's refused cuts a pocket, a lip or the lead beside an opening.** The reply
  names each place and the lead that would leave room. Widen `lead_mm` in the bands file and
  make the dome again, or give a smaller `--seam-gap`.
- **The slices are held by parts, never by glue, and from the inside:** the Sponsor wants the
  seam hidden from outside (mqucifer/print-shop#190). `pieces came SLICE --thickness T --lip L`
  makes the strips, a bar inside the dome with a rib into each slice's groove, and `pieces
  ring SLICE --thickness T` the rings at the hem and the top. Each reply says how its parts
  are laid to print with no support. `--hold h` is the old strip over the outer face, a
  control only: never offer it.
- **Check one pair of neighbours:** build slice 1 and slice 2 the same way, then `pieces seam
  SLICE-1 SLICE-2 --frames FRAME-1 FRAME-2 --came PLACED --rings RING...`. `OK` is the faces
  the gap apart, every strip holding both slices with nothing over either outer face or a
  pane's opening, and both slices' edges in the rings' grooves. Show its `placed` file with
  `render`.
