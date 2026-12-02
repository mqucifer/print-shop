# Runbook: the first deliberate print

**For the Sponsor, at the printer.** mqucifer/print-shop#3. The agent's own start path has never been run on purpose: the prototype's `_confirm_started` has only ever met a start nobody wanted (2026-09-16). This print proves it, and puts the ledger's first real row on record.

**Only you arm the printer, and only for this one command.** No builder arms it. No test arms it: the test suite refuses an armed connection even with the flag set. The flag goes on the command line of the one run that should print, and nowhere else: not exported in a shell, and never in `.env`.

About 35 minutes: 10 to set up, about 11 printing, and the rest watching and answering.

## Once: print-shop's own checkout

Prints run as commands on the Mac, from print-shop's own checkout, `~/Documents/git/print-shop`, on `main`. Never from a builder's folder (`.worktrees/…`), which is removed when its PR merges.

```
test -d ~/Documents/git/print-shop || git clone https://github.com/mqucifer/print-shop.git ~/Documents/git/print-shop
cd ~/Documents/git/print-shop
git switch main && git pull
uv sync
```

Before each print, `cd ~/Documents/git/print-shop && git pull && uv sync`, so it prints with the reviewed profiles on `main`. Every command below runs from there.

**The profiles are print-shop's own,** in `profiles/`, scoped by `profiles/scope.json` to the 0.4 mm machine, its 0.20 mm process, and PLA and PETG:
- `profiles/standard/` holds Orca's standard Elegoo presets, whole;
- `profiles/tuned/` holds your tunings of them, each only the settings you changed.

A print uses your tuning where there is one, and the standard where you haven't tuned. `uv run python scripts/print_job.py --filaments` lists them. Orca's own folders are read only by the import (`profiles/README.md`), never by a print. After tuning something in Orca, `uv run python scripts/import_profiles.py` puts the change on a branch for a PR.

## Before

1. **The settings file.** Create `~/.config/print-shop/.env` with mode 600 (`chmod 600 ~/.config/print-shop/.env`). It holds these keys, the same names as the prototype's `.env`. Copy the values from there; none of them goes in any repository.

   | Key | What it is |
   |---|---|
   | `MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASSWORD` | the broker on the Pi, where both gates live |
   | `MQTT_TOPIC_PREFIX`, `MQTT_DISCOVERY_PREFIX`, `MQTT_NODE_ID` | keep the prototype's values, so the dashboard's entities stay the same |
   | `HA_TOKEN` | Home Assistant's token. Only the live dashboard checks use it |
   | `PRINTER_HOST`, `PRINTER_MAINBOARD_ID` | the Centauri Carbon |
   | `CREW_LLM_API_KEY` | a LiteLLM key for the orientation model, issued by the operator. Not the proxy's master key |

   Optional: `PRINT_SHOP_LEDGER` (default `~/print-shop/ledger.sqlite`), `PRINT_SHOP_LLM_URL` and `PRINT_SHOP_LLM_MODEL` (default LiteLLM at `127.0.0.1:4000`, alias `crew-code`), and `ORCA_BED_TYPE` (default `Textured PEI Plate`; the other value is `Cool Plate`). The `ORCA_MACHINE`, `ORCA_PROCESS`, `ORCA_FILAMENT` and `ORCA_DATADIR` keys are gone: the profiles come from `profiles/`, by what you say is fitted.

2. **What's on hand, once** (mqucifer/print-shop#11). With no AMS to read, you tell print-shop what's fitted and loaded, one line each:

   ```
   uv run python scripts/stock.py printer add cc1 "Elegoo Centauri Carbon"
   uv run python scripts/stock.py fit 0.4
   uv run python scripts/stock.py add "Elegoo PLA" white --grams 1000
   uv run python scripts/stock.py load 1
   ```

   - `stock` alone lists what's on hand, loaded and fitted.
   - `stock empty <id>` marks a spool used up.
   - `stock edit <id> --colour grey` or `stock edit <id> --tuning "…"` corrects a spool, keeping its number and whether it's loaded (mqucifer/print-shop#220). `--tuning none` is the variety's default. Prints already made keep the spool as it was. A job still waiting when you edit records the new colour; if the tuning changed, a Start starts nothing and says so: set it back and Start again, or Reject and run the job again.
   - A variety you've tuned more than once asks which tuning the spool prints with when you add it (`--tuning "…"`).
   - Prints then take the fitted nozzle and the loaded spool by default, and say so.
   - After a print with a swap the stock doesn't know what's loaded, and says so (mqucifer/print-shop#218). print-shop never moves it by itself. `stock load <id>` then asks whether that print is over: `y` says that it is and that this spool is on now. Any other answer, or no terminal to ask in, records the load and doesn't clear it.

3. **Nothing from the prototype is running.** Both use the same topics. The prototype has no daemon command of its own, so one would only be running if someone started it by hand, from `~/Documents/git/3d-print-agent`. If one is, stop it.

4. **The dashboard.** In Home Assistant, replace the 3D Printing dashboard's raw configuration with `ha-configs/lovelace_3dprint.yaml` from this repository. It adds the outcome card ("How did it come out?"), which appears only when a print is waiting for an answer.

5. **The part.** The 20 mm test cube, the same one CI replays:

   ```
   cd ~/Documents/git/print-shop
   uv run python -c "from pathlib import Path; from tests.fixtures import write_stl; d = Path('~/print-shop/parts').expanduser(); d.mkdir(parents=True, exist_ok=True); print(write_stl('cube', d))"
   ```

6. **At the printer:**
   - **The bed is clear and clean.** The agent treats a printer that just finished as ready, so it would print onto a part left on the plate (the prototype's BACKLOG). You are the check.
   - **The standard 0.4 mm nozzle is fitted,** and **Elegoo PLA is loaded.** The inventory says so (step 2), and print-shop never assumes it. The print says "From the inventory: cc1 with a 0.4 mm nozzle; spool #1, Elegoo PLA, white". If what's at the printer differs, change the inventory first (`stock fit`, `stock load`). A nozzle the profiles don't cover (0.6 or 0.8 today) is refused, naming `profiles/scope.json`. It uses your tunings: `Elegoo Centauri Carbon 0.4 nozzle - Copy`, `0.20mm Standard @Elegoo CC 0.4 nozzle - Copy` and `Elegoo PLA @ECC - Copy`, each over Elegoo's standard. The nozzle heats to 220 °C, your tuning's value. If another filament is loaded, name its variety, such as `"Elegoo PETG"`. A variety you've tuned more than once (`"Elegoo Rapid PETG"`) lists your tunings to name one, and a type (`PLA`) lists the varieties.
   - **The plate is the textured PEI plate,** textured side up. The slice is for it: Orca's `Textured PEI Plate`, and your PLA preset heats it to **60 °C** (`M140 S60` in the G-code). An earlier version of this runbook said 45 °C. That came from slicing Orca's system files without their parents, so Orca filled the bed temperature from its own defaults; Elegoo's PLA profile, and your copy of it, say 60. If a different plate is fitted, stop and tell the operator: don't print.
   - You know where Home Assistant's emergency stop is. That is how a print is stopped: not this program, and not Ctrl-C.

7. **A dry run, unarmed.** Run step 1 below without the flag first. It first prints what it was told is fitted and the three profiles it chose: your tuning, or the standard where you haven't tuned. It slices, the approval card appears, and pressing **No, stop** ends it. That proves the settings, the broker and the model without the printer. Let it end before the armed run: one runs at a time (below). At the gate the program prints the orientation and why. If it says "Model endpoint was unavailable", orientation fell back to geometry: fine for this print, but tell the operator.

## The print

**One runs at a time** (mqucifer/print-shop#207). While a job is live, from its start until its outcome is recorded or you stop it, a second `print_job.py` (a part, `--sliced`, `--again` or `--serve`, armed or not) says what's running in one sentence and exits, having published and started nothing:

```
Not started, as only one runs at a time: job 3f2a… (cube.stl) is at the gate, waiting for Approve or Reject, in process 48213.
```

Finish that job, or stop it with Ctrl-C in its terminal (which doesn't stop the printer: step 4), and start again. `--serve` is live too, so stop it before you start a job. A process that's killed, or whose terminal closes, holds nothing: there's no file to delete. `--list`, `--filaments`, the print desk and `stock.py` run beside a job.

1. **Arm and run, in one command:**

   ```
   PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py ~/print-shop/parts/cube.stl --record
   ```

   It opens with one block, THIS JOB (mqucifer/print-shop#266): the part, what the inventory has, the nozzle and filament fitted, each preset with whose tuning it is beneath it, whether it's armed, the part's context, then the job's id and its log. Its `arming` row should say `ARMED`, and its `recording` row that it is recording to `~/print-shop/recordings/sdcp-<time>.jsonl`. If it says `Not armed`, the flag didn't reach it: stop with Ctrl-C and type it again on the same line.

   **A part already laid for printing keeps its pose with `--as-laid`** (mqucifer/print-shop#128): no orientation model is asked, it prints as the file lays it, and the review and the gate say it was kept as laid, by you. Without it, the orientation model chooses among the six square-on poses. Either way, the review names the pose the part's features were read in (its height, and its area on the plate), since the questions and the lessons are keyed to them. Kept as laid, or on the side its context lays it on, the questions don't wait for the other five poses to be measured (mqucifer/print-shop#235): those are measured beside them, and what needs one waits for it, saying so.

   **A part's context goes with it** (mqucifer/print-shop#130): which faces fit another part and with how much play, which are seen, what it's for, the side it's laid on, and how it's held. For an STL inside a design run's folder (`~/print-shop/design-runs/<run>/`), it's read from the run: its needs, its facts and its latest refinement's findings, for the part the file is. A fit's place is derived from the geometry: the need's own `--box`, else where the part's box meets its mate's. The run's side is kept, with no orientation model asked, and the review shows the part on it: a turn of the print loop's off that side is only proposed there. A part you made or edited by hand won't match the run's file, so it gets a **sidecar**: `PART.part.json` beside `PART.stl`, or any file named with `--context`. Everything in it is in the STL's own coordinates, as the file lies:

   ```json
   {
     "fits": [{"name": "skirt over the base", "mate": "the base box", "play": [0.05, 0.15], "z": [5, 10]}],
     "seen": ["walls", "top"],
     "purpose": {"for": "a lid that snaps onto the base box", "loaded": "handled, clipped or lightly loaded"},
     "down": "-z",
     "holds": [{"name": "snaps on", "way": "+z"}]
   }
   ```

   - `fits`: each fit's `play` in mm (one number, or the least and most), and where it is: `z` (from, to) for a band all round, or `box` (two corners, `[[x0, y0, z0], [x1, y1, z1]]`). With neither, the whole wall is held as the fit.
   - `seen`: any of `walls`, `top` and `bottom`, in any combination, or `[]` for none. It's read back at the questions, to confirm or change. An answer that differs comes first.
   - `purpose` (mqucifer/print-shop#236): what the part is for in words (`for`), and how it's loaded (`loaded`), exactly one of `decoration or display`, `handled, clipped or lightly loaded`, `carries a real load` and `a prototype or test fit`. **Whoever sends a file gives it when sending** (mqucifer/print-shop#226), from what they know and never guessed. It's read back with that reading, and is your decision once you confirm it. Words with no `loaded`, or a purpose that can't be read, are shown beside the purpose question, which is still asked. The rest of the sidecar still holds.
   - `about`: free text. It's shown beside the purpose question and never read as a purpose.
   - `down`: the side that lies on the plate, one of `-z` (as the file lies), `+z`, `-x`, `+x`, `-y`, `+y`.
   - `holds`: the way a hold slides on or off, one of the same six.

   Every key is optional, and a sidecar that can't be read is said at the start and the job goes on as before. A part with a fit never gets a random seam, whoever proposes it, and the review's reading says why, naming the fit. A fit at the plate gets elephant foot compensation proposed (0.1 mm, inside its bound), for you to take or not. A hold that slides on along the layers' stacking is said. The review lists what was read under "The part's context", or says there was none.

   **Then a few questions about the part,** once it's oriented. There are at most four. Two need no model and show at once (mqucifer/print-shop#208): what the part is for, and which of its faces will be seen. Each is asked only where the part's notes don't say it (mqucifer/print-shop#236). The model's own come from its measured features, and a simple part may get none. Each option shows what it would set, its impact on strength, surface and risk, and Orca's time and filament for it ("Orca: 11 min, 3.1 g", or "no estimate"). One option is marked recommended, with why. They're laid out to be read (mqucifer/print-shop#266): each option is its number and label on a line, `*` beside the recommended one and its estimate and marks at the right, with what it does and why it's recommended wrapped beneath, at 100 columns or the terminal's width. What every option shares is said once after them, such as "Each keeps your presets and sets nothing itself; the review shows Orca's estimate." Answer with its number, or `o` and your own words. The second, on which faces will be seen, decides what the review says about ironing and the seam. Its options say top and plate as the part lies then (`as it lies now`), and it names the pose it's asked in: `as the file lays it`, `laid front-down, as its notes say`, or `turned 90,0,0`. For the test cube, take the recommended option. To replay answers, pass `--answers file.json`, each answer naming its question by its text or its feature, e.g. `{"answers": [{"question": "purpose", "choice": 1}]}`. A file that doesn't answer exactly the questions asked is refused, and the job ends listing them.

   **An answer in your own words is read back as the decision it makes** (mqucifer/print-shop#213), where the question's options set something. It's read with no model: supports on or off, a named brim, a wall count and an infill percentage, and only a setting that question decides:

   ```
   1> o no support, it bridges fine
     So supports off, and nothing turns them back on? From your words, 'no support, it bridges fine'.
     Enter or y: yes, supports off, your decision. n: your words set nothing.
   yes or no>
   ```

   - **Confirmed, it's your decision,** as a picked option is: the guard and the lessons leave it, and the review shows it under your answers, "you said 'no support', read back as no supports, and confirmed". What was typed before the read-back showed is dropped, so an Enter typed with the words never confirms them.
   - **Words that set nothing say so there,** with why: none of them says what the question decides, they say it two ways, or you said no to the reading. Then the proposal and the guard decide it, as if it weren't answered. Enter keeps your words so, or answer again. Nothing is guessed: a misspelt "no suport" sets nothing.
   - **Words on what the part is for are a purpose,** with no prompt. Where they set nothing they're kept as what it's for, and at the model's closer choices beside the purpose you'd given: "Your words are kept as what it's for, beside 'handled, clipped or lightly loaded'. They set no walls or infill, so the proposal decides those." Words there that do set something, such as "4 walls", are read back as above.
   - **In an `--answers` file** words set nothing unless the answer records what they were confirmed as, `{"question": "overhang", "other": "no support", "sets": {"enable_support": "0"}}`, and they still read so. The desk's answers file for a past print records it.

   **What the notes say is read back, at one prompt** (mqucifer/print-shop#236), and only the rest is asked:

   ```
   From the part's notes (lid.part.json):
     1. For: a lid that snaps onto the base box. Handled, clipped or lightly loaded: the proposal strengthens its thin load paths a little
     2. Seen: the walls and the top, as the file lays it
   Enter if that's right, or 1 or 2 to change it (1 2 for both).
   notes>
   ```

   - **Enter confirms.** What was typed before this showed is dropped, so a spare Enter can't confirm what you didn't see.
   - **A number asks that one alone,** with its options. An answer that differs names both, yours and the notes', before it's taken: At `yours or notes>`, Enter takes yours and `n` keeps theirs. The review then shows the notes' line as set aside, with what you said. The other line isn't asked again.
   - **Where the notes give both, nothing waits for the model's questions.** One that's already there when you confirm is added. Otherwise its call is closed, and the screen and the review say so. The settings still take their own call. As those questions couldn't ask again, "Use these" ticks no past answer.
   - **Where they give one,** that's read back first and the other is asked, as below.
   - **The record says where each came from:** the notes, confirmed, or your answer in their place, with both.

   **Your answer on the faces follows the part when it's turned** (mqucifer/print-shop#248), by the print loop, by `orientation`, or to a past print's pose. It's kept as the part's own sides, with the pose you gave it in. A top turned over is the plate's face, and one turned onto its side is part of the walls. The review notes the faces as they print now and, after a turn, what they were called when you answered:

   ```
     note: Seen as it now prints: the face on the plate. The top wasn't asked about, as it was on the plate when you answered, so ironing isn't judged. You said the top, as the file lays it; it was turned 180,0,0 since
   ```

   The slice's flags, the model's settings call, the print loop and "Use these" read those faces.
   - **Where only part of the walls is seen, no seam change is proposed,** and "Use these" ticks no past seam, but one you typed yourself on the same file, in the same pose, with the same faces seen. Whether the line is on that part can't be told: Orca's back takes a corner, which two walls share, and Orca can turn the part on the plate. The review says where the line is, to look at in the slicer. With the walls seen all round it's as before.
   - **Only the notes and the answer "only the face on the plate" speak of the face on the plate.** The other three answers can't, so turned to be the top or a wall it's never judged hidden by one.
   - **Where they can't be carried,** as with an answer in your own words, none is judged, and the note opens `TURNED SINCE YOU ANSWERED`.
   - **Only the faces seen are carried:** an answer on the part's shape, or a setting an option set, isn't. An answer from before this has no pose, and is read in the pose it printed in.
   - **After a turn, an answer that's for a pose is set aside** (mqucifer/print-shop#258), by the print loop, by `orientation`, or to a past print's pose, as on a plate: a question on the part's shape, and any setting for a pose, such as no supports, whether an option or your confirmed words set it. "No support" said of a part on its side doesn't hold the supports off once it's turned onto an overhang: the guard decides again there, and the settings call isn't told the old answer. The review says which, in its notes:

     ```
       note: TURNED SINCE YOU ANSWERED: 'No support' was for 0,0,0, so at 180,0,0 the guard decides
         supports. These were said of the part as it lay when asked, so they aren't used now: 'Does the
         underside need support?', you said 'No support'. Send it back with orientation, or say what
         you want with a correction
     ```

     Its first sentence is what Look first, again and Moved show. The guard's supports say why too: `the 286 mm2 overhang would print into the air; your 'No support' was for the part at 0,0,0`.

     Turned back, every answer holds again. What the part is for holds in any pose, and the record keeps every answer as you gave it. The print loop is told which answers hold only in the pose you answered in, and a pose it weighs where they don't is read without them: supports the guard would turn on there are a big change it asks about, or says on its proposal.

   **The model reads the part while you answer those two** (mqucifer/print-shop#208). It's given the part's notes too, and asks only what they leave open. Its call has taken 3 to 19 minutes, so you don't have to wait for it:
   - **Its questions are added when they arrive,** after the answers you're giving and numbered on from them. A list never changes while you're typing an answer to it.
   - **Its own question on what the part is for can't replace your answer,** so it's shown as closer choices beside it, each with what it sets and Orca's estimate. Enter keeps your answer. A number, or `o` and your words, replaces it, and the record keeps both.
   - **If you've answered and it's still working,** the command shows how long it has run. Type `go` and Enter to go on without it (Enter alone doesn't). Its call is closed, and nothing it would have said is used or asked later.
   - **A failed call says so when it fails:** cut off, timed out or unavailable, and after how long. If that lands while you're typing, your prompt shows again under it, and what you'd typed is kept. Its time is 800 seconds at the default 16,000-token limit. Its answer is also cut at 2,000 characters of blank space in a row, which is how every cut-off of 2026-11-15 to 22 went wrong, and at 14,000 characters, which is what four questions need.
   - **The review notes a call you went on without, or that failed,** and the ledger keeps which it was. The proposal and the guards are the same either way.
   - **With `--answers` nothing is asked early:** the file is used once the model's questions are in, or once you type `go`. Its answer on what the part is for stands over any closer choices, unless it names one of them by the question's text. What was confirmed from the notes is `{"question": "seen", "notes": "walls, top"}`, or for purpose `{"question": "purpose", "notes": "a lid that snaps onto the base box: handled, clipped or lightly loaded"}`, which is refused if they say otherwise now, the words included. Only that confirms: a `choice` is your answer, even one the notes agree with. An answer in their place is used, saying both. A file that answers just what the notes give waits for no model, and takes none of its questions. An answer on faces can name the pose it was given in (`"pose": "0,0,0"`, as the print desk's file does: for a job from before poses were kept, the pose it printed in), and is carried from there. Without one it's read in the pose it's asked in, saying so.

   **The print loop works on how it prints, beside the review** (mqucifer/print-shop#129, mqucifer/print-shop#242): one short conversation with the setup model (`PRINT_SHOP_SETUP_MODEL`) that chooses a pose and settings together, after the questions, which are asked of the part as the file lays it. It can slice a pose in Orca and read it, look up what a setting does and which setting answers which symptom, and look up earlier prints of parts like this one and the lessons kept from them. The review doesn't wait for it:
   - **The review shows the part as the file lays it,** or on the side its notes lay it, saying so. Only where the file's own pose doesn't fit the plate is another shown: the geometric choice, said as that.
   - **A turn of the loop's is one proposal,** with the settings it chose for that pose under it ("Once turned it would also propose: …"). Take it, and the part is turned and sliced, and those settings are listed on that review, with no second call. Take a turn by itself: anything else waits for the review after it.
   - **It asks nothing while it works.** What's big (a pose other than the file's own, supports, a temperature more than 5 °C or a fan more than 20 points past what a kept lesson or your preset backs, or more than a quarter added to the print's time) is said on that proposal, with the question it would have asked. Code decides what's big, not the model. `no 3 because ...` is your no: your correction, with your reason, and a lesson candidate, as a send-back is.
   - **Every call it makes is kept with the job.** If it runs past 16 calls or 15 minutes, or the model can't be reached, the separate orientation and settings calls run in its place, still beside the review, and the review says so.

   **Then the settings review, here on the command line,** before Home Assistant's gate. It's laid out to be read (mqucifer/print-shop#223): in sections, each with a heading, aligned and wrapped at 100 columns (or the terminal's width where it's narrower), with times as m:ss. Nothing is hidden, and nothing is said twice: a fit and a lesson are said once, where they belong, and named by number elsewhere ("fit 1", "lesson 17"). In order:
   - **LOOK FIRST:** warnings, anything not applied, how the model's work went, each pause with when it comes and what it's for, a part that only fits turned, and what waits to be taken.
   - **PRINT:** Orca's estimate of the time, the plastic and the layers, and the three presets.
   - **SETTINGS, over your presets:** each change grouped by who set it (yours, from the slice, lessons and guards, the model), in columns for the standard, your tuning, this print and who, with the reason beneath; then what was kept at your preset, "Use these" from the most similar past print, and the model's proposals.
   - **WHAT THE SLICE SHOWS:** a row a feature, longest first, with its time, a bar, its area, its layers and its heights. `!` marks a row that matters (the first layer after a pause, a feature the slice flags), with why beneath. Then each layer's time and the shortest, where the seams fall, what's worth a look, and what the slice proposes, numbered, with the reading each rests on: layers too short for the filament to cool (slow-down on), ironing on a face you said is hidden (ironing off, or only the topmost), a seam in a line on walls you said are seen (moved to the back). Nothing from the slice is applied unless you take it.
   - **THE PART:** how the model read it, what's seen as it prints, its context with each fit once, and the design notes.
   - **POSE:** this print's pose and why, and the poses weighed, as a table.
   - **LESSONS:** each once, led by its setting and what it did here, its words beneath.
   - **Just above the prompt,** what a terminal leaves on screen: the Look first lines again, each in a short form, and the answers the prompt takes, on a line or two. The first round also gives examples of a correction.
   - **After a correction, what moved is marked** with `*` in its section, and listed at the top and just above the prompt: the settings, the time and plastic, the slice's features ("Ironing gone, -12:19"), and any warning new or gone.
   - **One number space:** Use these' items are numbered first, then the slice's proposals, then the model's, so that a number on screen is one thing. `use 2` takes a past print's, `take 5` the slice's and `take 7` the model's; a number typed to the wrong one says whose it is.

   **The review doesn't wait for the model's settings** (mqucifer/print-shop#242). It shows as soon as the first slice is done, with the settings a failed call would leave: your answers, the kept lessons and the guards. `crew-code-think` (the `PRINT_SHOP_SETUP_MODEL` setting) works beside it, and usually takes two to three minutes, with 800 seconds as its limit:
   - **While it works, a line above the prompt ticks:** `waiting for the model's settings: 3 min 15 s`, as the questions' wait does. What you type stays where it is. When it arrives or fails, the line is cleared and that's said under it.
   - **What it proposes is added when you press Enter,** once the review says it came: just that block, under what's above it. Until then the list on screen doesn't change, and a number you type is read against it.
   - **Its proposals are numbered on from the slice's (and Use these'), and none is applied by arriving.** `take 2 3` takes them by number. A bare `take` is the slice's alone. `no 3 because two walls are plenty` turns one down: it's kept as your no and a lesson candidate, with what stood, and it sets nothing, so a guard's setting stays the guard's and a turn to another pose leaves it behind. A bare `no` there asks which: `stop` ends the job. One you don't take is nothing: no correction and no score.
   - **One never replaces what you set, used or took, an answer's setting or a lesson's.** It has no number, and says what stands.
   - **`ok` before they're in, or before you've seen them, says so once.** A second `ok` goes on without them and closes the call, and the gate says so. Nothing it would say later is used.
   - **A failure takes the waiting line's place,** saying which and when: cut off (at 16,000 characters, or 2,000 of blank space in a row), timed out, or unavailable. The settings are then the ones already shown, and nothing is retried.
   - **The record keeps** what it proposed, what you took or turned down, and how it ended, "went on" among them.
   - **Turn the part to a pose the loop didn't propose,** and the call for the old pose is closed and made again for the new one. A proposal you took for the old pose is left behind, and the review says which: take it again if it's proposed. A turn you take is your choice of pose, as a send-back is, for "Use these" and the next print.

   Type `ok` to go on to the gate. To take what the slice proposes, type `take`, or `take 5` for one of them, by the number on screen; it slices again. To correct a setting, type it by name, e.g. `layer_height=0.2 because it's a test cube`, and it slices again and shows the review again. **For a pause at a height,** type `pause_at=2.6 for insert` for parts to drop in, or `colour_change=12.4 from #1 to #2 because white walls, a black top` for a swap (what you leave out is asked: "What a pause is for", below; `pause_at=none` takes it away). **A pause height is the top of the last layer printed before the pause** (mqucifer/print-shop#203, [the bench](bench.md)): the print pauses after the layer that tops out at 12.4 mm, through the printer's own pause (`M600`), so everything up to 12.4 is the first colour and everything above it the second. For parts dropped in, it's the z the bench's `pause` says. The review reads the sliced G-code and shows where the pause landed, beside the height asked for ("pause after layer 62, at z=12.4, before layer 63, at z=12.6"), with how far into the print it falls in the slice's reading. If it says `PAUSE MISMATCH`, the pause isn't where you asked: correct the height, or the layer heights, before `ok`. **Don't add a layer:** before mqucifer/print-shop#203 you had to type 2.8 to drop parts into pockets topping out at 2.6, and 2.8 now pauses once the layer over them has printed, too late. Type 2.6, and change any sidecar note that says to add one. The review notes it where the part's context has that fit's height and the slice shows the layer before the pause closing over it; elsewhere it can't tell, and says nothing; the approval gate says it, so you can be at the printer; and at the outcome, say in the note how the swap or the insert went (mqucifer/print-shop#119). Or type `stop`. **The questions, the review and the gates take as long as you take** (mqucifer/print-shop#125, mqucifer/print-shop#209): nothing counts down while they wait for you, and a job can wait ready for days.

   **What a pause is for: a swap or an insert** (mqucifer/print-shop#218). The review, the gate, the print desk and the outcome use that word. A pause from before it was said, or in a file sliced by hand, is only "a pause".
   - **`pause_at=2.6 for insert`** is parts dropped in. `pause_at=2.6` alone asks which it is, `1` an insert or `2` a swap, with this review's, or the past print's, pre-selected for Enter. `back` sets no pause.
   - **`colour_change=12.4 from #1 to #2`** is a swap, by the stock's numbers: it starts on spool #1 and you swap to #2. `colour_change=12.4 to #2` asks for the first, and `colour_change=12.4` for both, from a list by number and colour that marks the one loaded. Type the first's number: for a `colour_change=12.4` that names neither, Enter gives one only where it's the spool the past print you picked started on, and never just the loaded one, as after a swap that would be the print reversed. Where you typed either spool, or `from ?` as the desk's line does, Enter gives none for the other: the print picked needn't be the one that line is of.
   - **A swap printed again never starts on another spool by itself.** Where the first it had can't start this job (it's of another filament than the one now loaded and sliced for, or it's used up), "use these" says `CAN'T USE` with why, and nothing is pre-selected: load that spool and run the job again, or type the swap.
   - **The spool it starts on is of the filament it's sliced with.** Another colour of that is fine. For another filament, load it and run the job again.
   - **The spool swapped to can be any on hand.** The slice has one filament's settings, so another variety is noted at the review: the layers after the swap print with the first's.
   - **Start checks the first is loaded.** Where the stock has another, the review and the gate say `LOAD FIRST`. At `ok` you're asked "Is spool #1 …, on the printer now?": `y` records the load (it's `stock load 1`), and anything else writes nothing. What you typed before the question was shown doesn't count. Later, load it and record it with `uv run python scripts/stock.py load 1` in another terminal. A Start before that starts nothing: the card and the terminal say `Not started`, why and what to load, and the gate waits for a new Start, for as long as you take.
   - **The ledger keeps both spools, in order, each with the layer planned,** and the print desk and a print of it again carry them. The spool it ended with is the one you pick at its outcome, or "not said".

   **After a swap print, print-shop asks you what's loaded** (mqucifer/print-shop#218). It can't see the spool, and the printer's reports don't say whether you swapped, so from the moment such a print is sent it doesn't know, and Start holds. One word of yours that says both halves clears it: that print is over, and this spool is on the printer now. There are four places to say it, and one is enough:
   - **when you start the next job,** where it asks what's on, before anything's prepared (`--sliced` and `--again` too): type the number of the spool that's on, or `y` for the one the stock names. The job is prepared with that spool. Enter is later;
   - **at that job's review,** `y` at `ok` to "Is …'s print over, and is spool #1 …, on the printer now?". To print the same plate again, load its first spool and that `y` is all it takes;
   - **`uv run python scripts/stock.py load 2`** in a terminal, then `y` to whether that print's over. Without a terminal to ask in, as from a script, the load is recorded and Start still holds;
   - **on that print's own outcome card,** from the phone: pick the spool under "It's over, and on the printer now is", then Record. `as recorded` says neither half, so it doesn't clear it.

   What you typed before a question was shown doesn't count, nothing is selected for you, and with no terminal to ask in (input piped in) nothing is asked or recorded. An answer counts only while nothing has changed since it was asked: if a start was seen, or any load (the same spool's included), used-up spool, corrected colour or other answer recorded since, it records nothing and says so, a no at `stock load`'s question included. Where two such prints are waiting on your word (a start never confirmed, and another), each is asked of by itself, and each print's own card takes its pick. Nothing the printer reports clears it or moves the stock: not its end, a layer, an idle or a file's name.

   **A start that was never confirmed may still begin,** so each place that asks says so, and asks whether it's over or cancelled on the printer so it can't begin. print-shop keeps looking for it by its own file, however late, until a later print has started. Seen printing, it makes it not known again, even if you'd said it was over. The phone can't settle such a start (it has no card), or an outcome you've already recorded: those take the terminal.

   **What it can't see:** a swap in a file sliced by hand (the file doesn't say what a pause is for), a spool changed with no pause of print-shop's, and a start you said couldn't begin that began with print-shop not looking. Record what's loaded after those (`stock load <id>`).

   **A job starts on what it was prepared for** (mqucifer/print-shop#218), with or without a pause, hand-sliced and `--again` too. The loaded spool is compared again when you approve:
   - the same spool starts, with a colour you've corrected on it since recorded;
   - another spool of the same variety, colour and tuning starts, and is the one recorded (never the spool a swap is to, as its first);
   - anything else starts nothing: `Not started`, with what to load, and the way out if you've changed your mind ("to print in black, Reject and run the job again"). Start again once it's loaded and recorded. A Start counts on the stock as it was when you gave it: one from before is never kept.

   An answer at the questions is a decision, even one that keeps your preset's value. "Bridge it — no support" over a preset with supports off sets nothing, and the review says `kept enable_support at 0: you chose 'Bridge it — no support' … [your answer: overhang]`; the guard that switches tree supports on for an overhang only does so when nothing decided otherwise (mqucifer/print-shop#124). An option that says no support always carries `enable_support=0`. Your corrections go in the ledger: they are what print-shop learns from. Each one is a candidate lesson, keyed to the part's shape; once a reviewer keeps it, a later part with the same shape gets that setting by itself, and the review says which lesson set it (`docs/print-lessons.md`).

   **Use these: the review offers what decided the past prints most like this part** (mqucifer/print-shop#211). It's under USE THESE, just above the prompt, and it needs no model, so it's there with `--as-laid` too.
   - **Which print:** the one with the same bytes, else the closest by the part's measures (size, height and features as numbers), its context and where it came from. It says why that print, what differs and how it came out. `from 2` shows another of those listed, each with what it would give.
   - **What:** your corrections, the pause, the pose you sent back, what you took from the slice or of the model's proposals, your answers, and the lessons' settings that applied to that print. The print, how it came out, why it's alike and what differs (then, then now) are said once at the top. The items are grouped by whose they were, each with the reason given then, and what several share is said once.
   - **The marks:** `[x]` is selected; `[ ]` may not fit and says why (another filament for a temperature or fan, a feature that's far from that part's, a pause that isn't at the height of one of this part's flat faces, with the height to type where one is a layer away, a failed print whose symptom it bears on, a value you corrected since); What's used, what's set here already and what can't be used are said in words, with why.
   - **A pause brings what it was for:** an insert, or a swap with the spools that print used. One that doesn't say is asked when you use it, and so is a second spool that's used up. A swap whose first spool can't start this job can't be used, and says why.
   - **A past intake answer isn't selected:** you're asked again for each job. On the same file it is, where this job didn't ask.
   - **A lesson of this filament learned on another variety isn't set** (mqucifer/print-shop#219): the same value is another change on a preset that starts elsewhere. It's listed under LESSONS NOT SET FOR THIS VARIETY, unticked, with the variety it was learned on, whichever print is picked, and `use` with its number takes it. Once you've taken it on this variety in a print that didn't fail, it's ticked here, saying so. A past print's own temperature or fan on another variety is unticked too, saying both varieties.
   - **A pause from an older print keeps its layer, not its number:** a height from before mqucifer/print-shop#228 meant the first layer after the pause, so it's offered as the top of the layer before it, saying both heights. One whose G-code doesn't say where it paused can't be used: type it.
   - **To use them:** `use` takes those marked `[x]` and slices again. `use 2 4` takes those numbers, marked or not. `clear 3` clears one, and `clear` all of them. `ok` without `use` carries nothing: with some still ticked, it says so once, and `ok` again goes on without them. What you type in the same answer wins: `use; wall_loops=3 because it's decorative`.
   - **With a model,** it's also asked what the differences put in doubt. It can only unselect, with its reason, and the offer doesn't wait for it: a doubt that comes late is on the next review, and `use` only ever takes what the review in front of you marked.

   - **From a plate of several parts** (mqucifer/print-shop#109): the plate is one print in the list, shown by its part most like this one. Its `print_sequence` is never offered. A pause from it isn't selected, as it may have been another part's, and nor is a setting that a failed part of it bears on.

   What you use is your correction, and the ledger keeps the print it came from (`--list` says `used from`). It isn't a lesson kept: those still go through the reviewer (`docs/print-lessons.md`).

   **The review shows every pose the orientation step weighed** (mqucifer/print-shop#128): what would need support, any round or chamfer rising from the plate that's left out of it (it's carried by the layers under it), the area on the plate and the height, with this print's marked. The step chooses on those, and on fit. It doesn't stand a part up for warping: a pose stood up where a lower one has no more to support and twice as much on the plate is laid back down, saying so, and a part with 5000 mm² or more on the plate gets a `warping risk` note naming the plate's temperature, a brim, the exhaust and the side fan. Elephant foot is `elefant_foot_compensation` (0.1 mm on your profile). A part too big for the plate in every pose, however it's turned on it, is refused before it's sliced. For a kept pose, one of the others may still be being measured when the review is drawn: its line says `still being measured: orientation waits for it` (mqucifer/print-shop#235).

   **A part prints as it was posed, and is turned on the plate only if you take the turn** (mqucifer/print-shop#257). Orca is never left to turn it: the seam's back, and x and y, are the pose's own. Orca keeps margins on the plate, so it can refuse a part just inside the 256 mm (about 254 mm long, less with a skirt, about 242 mm square for the excluded corner). One that Orca has no room for as posed, and takes turned, says so at the review:

   ```
     DOESN'T FIT AS POSED (300.0 x 20.0 mm): Orca has no room for it that way.
       It fits turned 45° anticlockwise, seen from above, with the same side down.
       What's shown here is already sliced that way: the time, x, y and the seam's "back" are the turned part's. Nothing prints that way unless you type turn. For another side down, type orientation.
   ```

   `turn` takes it, and `ok` waits until you have. `orientation` offers only the sides down that fit, as posed or turned. A turn taken is that side down at that angle only: a correction keeps it while the part needs the same one, a pose sent back starts without one; one that needs another offers that, and one that fits it as posed again turns nothing. The gate, the ledger and the print desk show the turn taken. Where no turn fits either, the job ends saying so, with nothing sent. A print from before mqucifer/print-shop#257 doesn't say whether Orca turned it: its x and y stay as they were sliced, and where its seam was at the back (`back` or `aligned_back`), the print desk and Use these say the back may have been another side.

   **To send the orientation back,** type `orientation` (mqucifer/print-shop#128). It's a short conversation:
   - the step says why it turned the part, in its own words;
   - if any of the others is still being measured, it says which it's waiting for, and waits (mqucifer/print-shop#235). One that couldn't be measured is said, with why, and isn't offered;
   - you pick the pose it should print in, from the others it weighed, each with its overhang, its area on the plate and its height;
   - it asks why the turn was wrong. Where its reason was a risk that settings answer, such as warping, it lists those settings, each with Orca's time for it: a brim, a warmer plate, the chamber's exhaust off, the side fan off. Where a kept lesson sets one of them for this part, in the pose you chose and on this filament, it offers the lesson's value instead and names the lesson, such as "the side fan at 20%, as lesson 6 keeps it". Answer in your own words, or take one by its number. A reason is required.

   The part is then turned, proposed for and sliced again, keeping your answers to the questions and any corrections you'd already made. The faces you said are seen turn with it. `orientation=1 because it's laid for printing` does it in one line, and `back` returns to the review. Your reason is recorded as the correction, and drawn as a lesson like any other (`docs/print-lessons.md`). Once a reviewer keeps it, the orientation step is given it, with its poses, for a later part with the same traits, and the review lists it.

   **How a correction grows the skill.** The proposal reasons from the print-settings skill (`skills/print-settings/`): SKILL.md and a reference per setting group, distilled from Orca's wiki. A correction that would apply to other parts too, such as "never above 0.16 mm layers for a visible curve", becomes an edit there by PR:
   - a "Change it when" line in the group's reference (`references/layer-height.md` for that example);
   - or a line in SKILL.md's "The Sponsor's practice".

   The PR quotes the correction and its job id (`--list` shows both). A correction for this part only needs nothing more: the ledger has it. Hard limits (a bound, tree supports) are code, in `src/print_shop/setup/bounds.py`, and change by PR too.

   **A mesh that isn't closed stops at the mesh gate first** (mqucifer/print-shop#200), before any question or slice. The command line, and the job's log, say so:

   ```
   At the mesh gate, before any question or slice. Approve or Reject on the dashboard.
     because     Mesh is not manifold; cannot be trusted to slice.
     is_manifold False
     volume_mm3  None: a mesh that isn't closed has no volume
     bbox_mm     20 x 20 x 20
     Approve     goes on to slice a mesh this gate calls untrustworthy, as the file lays it: the questions and the review follow, then the gate before printing, where today the job fails whatever you answer. Nothing prints.
     Reject      ends the job: nothing is sliced or printed
     It waits until you answer it on the card.
   ```

   The dashboard's card doesn't tell the two gates apart: it asks "Print this?" at the mesh gate too. Read the command line before you press. Reject and mend the file: Orca slices a damaged mesh without complaint and can get it badly wrong, and today a job approved at the mesh gate fails when the approval gate is answered, with nothing sent to the printer (`can only concatenate list`).

2. **Start at the gate, when it's time to print** (mqucifer/print-shop#209). The command line shows the gate and says how to answer it:

   ```
   Ready to print. Start it here or on the card, or reject it on the card.
     time        10 min
     plastic     2.9 cm3
     ...
     Type start here, or Yes on the card. It waits until you start or reject it.
   ```

   Check the numbers first: about 11 minutes (Orca's estimate for your presets is 10 m 54 s; the review shows the estimate with its changes), about 2.9 cm³ of plastic, and a turn that's a multiple of 90° on each axis, save a turn on the plate you took at the review, which is the last number. A cube sits flat on every face.

   **Start is new at the terminal:** type `start`. It asks `I can see the bed is clear [y/N]`, and only `y` starts it; what you typed before the question showed doesn't count. Anything else says `Not started: the bed isn't confirmed clear`, and the gate stays open. `reject` here is the card's **No, stop**. On the dashboard, **Yes, print it** asks the same in a dialog: "I can see the bed is clear. Print the job shown above?". That dialog is the card's courtesy: print-shop can't tell from a press whether it was shown, so the bed is yours to look at either way. The phone's Start ("Starting from your phone", below) is the one print-shop can bind to you.

   **Which run does what** (mqucifer/print-shop#214, the Sponsor's "B", 2026-11-24):

   | Start from | In a run with `PRINT_AGENT_ALLOW_HARDWARE=1` | In a run without it |
   |---|---|---|
   | `start` here, then `y` | starts the print | held: `Not started: this run isn't armed …` |
   | the card's **Yes, print it** | starts the print | held, before anything is read: the card's press is an MQTT message, which anyone on the broker can send |
   | your phone's **Start**, on the home Wi-Fi | starts the print, armed for that one start | starts the print, armed for that one start |

   The job's log says how the bed was confirmed and who armed it: "the bed confirmed clear at the terminal, armed by PRINT_AGENT_ALLOW_HARDWARE=1", "on the card's dialog, armed by …", or "on the phone "…", armed on the phone …", and the ledger keeps who armed it with the print's row. One Start a gate: once it's decided, a `start` or `reject` here is told at once how, such as `Not taken: it was started on the card.`, and a press after a decision starts nothing. A Reject, here or on the card, says `Rejected here: nothing printed, and the job has ended.` (or `on the card`).

   **Nothing here has a deadline.** A job waits ready for as long as you take, days if need be. In place of a clock, Start checks again, at the moment you give it, what could have changed while it waited:
   - the G-code is the one sliced, byte for byte;
   - the part's file is the one it was prepared from;
   - the profiles it sliced with are the store's files as they were;
   - the loaded spool is the one it was prepared for (above);
   - the fitted nozzle is the size it was sliced for (`stock.py fit 0.4`);
   - the printer is free, read once;
   - and the bed, as above.

   Any change is said, on the card and the command line, as `Not started:` with what to do, nothing prints, and the gate waits for a new Start. A changed file or profile can't be mended at the gate: Reject and run the job again to prepare it as things are now. **A person arms each start** (mqucifer/print-shop#214): `PRINT_AGENT_ALLOW_HARDWARE=1` on the command's own line, for `start` here, or a signed-in phone's Start, on the home Wi-Fi, for one start. In a run without the flag, a `start` here or a card press is held (`Not started: this run isn't armed …`), so a ready job is never lost to it: Start it on your phone, or stop, and take it up with the flag and `--resume`. Where nothing reads the terminal (input piped in), the gate says `Ready to print. Start or reject it on the card.`, or, with the phone's Start on, `Start it on your phone or on the card`.

   **A press names its job, and its moment.** print-shop puts the job's id in the two buttons when its gate opens, and a word that's new at each gate, and again after each Start it holds. A gate ignores a press that names another job or none, or a word that's gone (one sent again, or from before a restart), and its command line says `ignored approve for …`. So an automation or script that publishes to the command topic itself has to send what the buttons' `payload_press` holds now.

   **A closed terminal or a restart loses nothing** (mqucifer/print-shop#209). Ctrl-C at the questions, at the review or at the gate, or a restart of the Mac, leaves the job waiting in the jobs folder:

   ```
   Stopped. Any print without an answer stays open in the ledger.
   Job 6f1c… waits where it was: `uv run python scripts/print_job.py --resume 6f1c…` takes it up again.
   ```

   `--resume JOB_ID` takes it up at that step: the questions with what you'd answered (a set at a time: print-shop's two, then the model's), the review with your corrections and the same slice, or ready, with nothing sliced again. `--resume` alone takes the only one; `--list` lists them under "Waiting for you", and a new job lists them as it starts. Arm it on that command's line as for any job. A job is never kept approved: one a restart caught after its Start, before anything reached the printer, comes back ready and asks for a new Start. Reject ends a waiting job for good.

   The machine's own steps are still timed: the slice has an hour to reach the gate from your `ok` at the review, and after a Start the upload and the start have 15 minutes. One that runs out ends the job in one sentence, such as "Timed out waiting for the approval gate after 60 min, so nothing printed.", nothing goes to the printer, no gate opens for it afterwards, and the ledger keeps the job as timed out (`--list` shows it under "Ended without printing"). Submit it again to print it.

3. **What to watch.** Before it uploads, the program checks that the printer is idle and has room. Then it uploads, starts, and watches the printer's own status for up to 5 minutes until the print visibly begins: preheating, then printing.
   - **It says "Started. Watching the printer read-only".** That is the proof #3 is for: the start was seen, not assumed.
   - **It says "never left a ready state within 300s".** Look at the machine. It may or may not be printing. The ledger keeps the start's error; if the printer turns out to be printing this job, the watcher marks it started within 30 minutes. Note how long the preheat actually took: that number replaces the 5-minute guess.
   - **It says the printer refused, or reports another file.** Nothing more happens. Tell the operator what it printed.

4. **To stop the print,** use Home Assistant's emergency stop. A stop is acknowledged at once but takes minutes to settle (the prototype measured it): the machine cycles through preheating and homing first. Ctrl-C only stops the program watching; it does not stop the printer, and the ledger row stays open.

## After

1. **Answer.** When the printer finishes, the dashboard asks "How did it come out?" with the part's name and what the printer says (completed, stopped, error). The printer's word is not the outcome; yours is. Beside it is the printer's camera, read-only: the last frame, and Earlier and Later to page back through one frame for each new layer the shop saw, to find where something started (mqucifer/print-shop#110). They're kept in `~/print-shop/jobs/<job>/frames/`, and a lesson from a print with a symptom names them. A frame is evidence for your answer, never the answer.

   **For now there are no frames, and the card says why** (mqucifer/print-shop#123): "No camera frame was kept for this print: frames are off: they'll come through Home Assistant, and how is still being chosen". print-shop no longer opens the printer's own camera stream, and how frames reach it through Home Assistant is the Sponsor's choice, still open. When a grab fails, the command line has one line saying why and at which layer, and the card says the last reason.

   **The printer's camera slots.** The Centauri Carbon's camera serves only a few connections, and it holds a closed one's slot for a long time afterwards, so each viewer, and each grab that opened a stream, can leave one taken (pycentauri 0.9.1, `mjpeg_broadcast.py`). When they're used up, a viewer gets `200 OK` and then no picture: the Elegoo app, Orca's device tab, Home Assistant's camera, or print-shop's frames. Closing a viewer doesn't free its slot. Restarting the printer's camera service does, and that means power-cycling the printer, between prints, never during one. Keep the viewers on the camera to the ones you use.
   - **Result:** success if the part is usable, or failed.
   - **What went wrong:** the closest of adhesion, warping, stringing, layer_shift, spaghetti, under_extrusion, or other. On a success it's a minor flaw on a usable part, read as `success, with stringing` (mqucifer/print-shop#189), or `none` if there was no flaw. A failure always names one. Other needs a note.
   - **Note:** anything worth knowing, such as "corner lifted at layer 3".
   - **It's over, and on the printer now is,** on the card of a print with a swap, while what's on isn't known since that print (mqucifer/print-shop#218). Each choice says both halves. Pick one and Record loads it in the stock, clears that, and keeps it as the spool the print ended with (unless another print was sent since: then that stays "not said"). `as recorded` leaves it not known and the ending "not said", and once recorded only the terminal can say it. If you loaded or said a spool at the terminal after picking, Record drops the pick, says so, and waits: pick again, or press it without one.
   - Press **Record it**. If it doesn't add up (a failure with `none`, or other without a note), the card says why and nothing is stored. Fix it and press again.

   You can answer later. Until you do, the print stays open, and `uv run python scripts/print_job.py --serve` asks about it again.

2. **Check the row against what happened.** The program prints the row when you answer, or show it any time with `uv run python scripts/print_job.py --list`. Check:
   - [ ] the part is `cube.stl`, and the G-code name carries the job id;
   - [ ] the orientation is what the program printed at the gate, and its source is `model:crew-code` (or `geometric` if the model was unavailable);
   - [ ] the profiles are `Elegoo Centauri Carbon 0.4 nozzle - Copy`, `0.20mm Standard @Elegoo CC 0.4 nozzle - Copy` and `Elegoo PLA @ECC - Copy`, and the plate line reads `Textured PEI Plate, bed 60 C`;
   - [ ] the material line names cc1, the 0.4 mm nozzle and your spool, by number and colour;
   - [ ] for a print with a swap, the spools lines name each in order, with its layer;
   - [ ] the store lines name `profiles/` at the commit you pulled, with no uncommitted changes, and each tuning's file over its standard's;
   - [ ] the intake line is your answers, each changed setting is listed with who changed it, and a `corrected` line lists any setting you corrected at the review;
   - [ ] the printer is the Centauri Carbon with its firmware version;
   - [ ] asked to start, started and ended are in that order, and roughly match the clock;
   - [ ] the printer's end state is what the screen showed;
   - [ ] the outcome is your answer, word for word.

   Anything that doesn't match goes to the operator, and is written on mqucifer/print-shop#3.

3. **Send the operator** the recording's path (it stays on the Mac, and its mainboard, IP and MAC fields are already redacted), plus three facts the code has been waiting for:
   - how long the start took to show as printing;
   - whether the screen named the file while it was printing;
   - whether the printer went back to idle on its own after it completed, or stayed in completed.

   The recording replaces the synthetic frames in `tests/data/sdcp/`.

## Several parts in one job

For small parts you'd print one job each, such as caps at several clearances (mqucifer/print-shop#109): name the files together. Name a file twice for two of it.

```
uv run python scripts/print_job.py cap-tight.stl cap-mid.stl cap-loose.stl --as-laid
PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py cap-tight.stl cap-mid.stl cap-loose.stl --as-laid
```

It's one job: one set of questions, one review, one gate and one print. Arming is the same as for any job.

- **By object, where the head has the room.** The parts are arranged on one plate and each is finished before the next, so none strings to another. The machine profile says the room: 68 mm round the nozzle (the larger of its two radii), 36 mm up to the rod, 90 mm up to the lid. print-shop reads every move of the head from the G-code against those and spaces the parts wider where they fall short, as Orca doesn't count a brim.
- **By layer where it hasn't, saying why.** That's parts too many to space, a part over 36 mm with another beside it, two over 90 mm, or a pause. The review says it at its top, and so does the gate. The dashboard's gate card says it on a **Plate** line once you paste `ha-configs/lovelace_3dprint.yaml` again. The command line says it without that.
- **Refused, with nothing sliced for printing:** parts that don't fit one plate even by layer, and a part whose mesh isn't closed (there's no mesh gate for a job of several: mend it or leave it out).
- **The review** shows where each part is on the plate (x and y from the front left) and when it prints, with a small map of the numbers, the front nearest you. The gate and the end show the map too. `print_sequence` is a change like any: `print_sequence=by layer` prints them all at once. A correction is the whole plate's. One the plate can't be sliced with, or a pose sent back that doesn't fit, is taken back, and the review says why. `orientation` asks which part, then goes on as for one.
- **A pause needs by layer.** Orca writes no pause by object and doesn't say so, so `pause_at` is refused there. `print_sequence=by layer; pause_at=3` pauses every part once the layer topping out at 3 mm is done. The note of a pause typed a layer past a fit isn't given for a plate, as one part's bridge would pass for another's pocket closing: read the pause's line at the review. A part that needs a pause of its own prints by itself.
- **The questions are about the parts together, and wait for no model,** as for one part (mqucifer/print-shop#208): print-shop's two show at once, the model's follow, and `go` goes on without them, which the review notes.
- **The questions say how the parts lie as they're asked:** top and bottom mean that. Which faces you said are seen follows each part when it's turned after, by the pose chosen then or by your send-back, as one part's does (mqucifer/print-shop#248): each is carried from the pose it was asked in, and the review has a line for each part, or one for every part where they're the same. The plate is read as one: a face seen on any part is seen, and where any part's can't be carried, none is judged. The questions on a part's shape, and any option's setting that's for a pose, such as no supports, aren't carried: after a turn they aren't used, and the review says which, under TURNED SINCE YOU ANSWERED. The record keeps every answer as given, with the pose each part was asked in. Send a part back with `orientation`, or say what you want with a correction.
- **Each part's pose** is its own: as laid with `--as-laid`, the side its context gives, or one orientation call each, made after the questions. Where the poses it chooses don't fit one plate together, they're kept as the questions had them and the review says so: send back any you want turned. The print loop reads one part, so it isn't run for a plate and the settings come from the single call. All six poses of each part are measured before the questions, so on detailed parts they can come later than for one part, which measures only the pose it keeps first (mqucifer/print-shop#235).
- **Each part's context is read beside it.** `--context` is for one part only.
- **Use these isn't offered for a plate yet,** as one part's settings would go on every part: the review says so. Type what you want, or to print the same plate again copy its line from the print desk. A plate is offered to a later print of one part.
- **The outcome is asked part by part** when the print ends. The card names each by its file, its number and its place on the plate, such as `cap-mid.stl (part 2 of 3), front centre, x 166 y 85`, so answer before you clear the plate. The frames are the whole print's.
- **At the end, and in `--list`,** what the parts share is said once, then a block for each part: its file, number, place, pose and outcome.
- **In the ledger each object is a row,** with the job's id for the first and the id with `-2`, `-3` for the others. Each has its own pose, features and outcome. The time, plastic and layers in each are the whole plate's. The print desk's "run it again" from any of them is the whole plate.

## Many files: the queue

With several files ready, each needn't wait for the last print and its outcome before its questions begin (mqucifer/print-shop#210). Add them to the queue in one go, parts and hand-sliced files together. After a file, `x3` is how many prints of it, and `spool=2` the spool it's for, by its number in the stock (`stock.py list`); without it, the loaded one.

```
uv run python scripts/print_job.py --queue lid.stl x2 box.stl spool=2 knob.gcode.3mf
PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py --queue
```

- **They're prepared while a print runs.** Two at a time do the slicing and the model's work (`PRINT_SHOP_PREPARE_AT_ONCE` in the settings changes it); one waiting for you gives its place to the next. A spool needn't be loaded to prepare: the job slices with that spool's filament, and its Start holds until it's loaded.
- **At `queue>`** each job shows its step and spool, and "Needs you" says what to type: `answer 2`, `review 3`, in any order. As for a lone job, print-shop's two questions (or the notes' read-back) are asked at once, and the model's own are added as a second set when they come. While the model still reads, the job's line says so with how long, and `go 2` goes on without them. `answer 2 4 5` gives 4 and 5 the same answers where they ask alike, the model's that follow included, and asks them only what's left. After an answer, what that job asks next follows straight away if it comes within a moment.
- **Change the queue:** `first 3`, `place 3 1`, `together 2` (spool #2's jobs first), `hold 3` and `release 3`, `remove 3`, `add FILE …`. `help` lists them.
- **Another spool:** `spool 3 2` moves a waiting job, and its copies still waiting with it, to spool #2. Another spool of the same variety and tuning, only its colour different, moves at once: its slice and review stand, and it names the new spool, which its Start asks to be loaded. Another variety or tuning is prepared again with your answers and changes kept, and comes back to your review. A temperature or fan you set for the variety it left comes back unticked, under "YOURS, SET FOR THE SPOOL IT WAS MOVED FROM", saying which it was set for: `use N` takes it back. Moved back to that variety, it's given back as it was. A file sliced by hand can change colour, not filament.
- **Printing is one at a time, and you start it.** When nothing prints, the first ready job that isn't held is offered at the gate, on the card and at `queue>` ("Offered to print: …, on spool #2 …"). `start` here, then `y` to the bed's question, which names the job and its spool ("Start lid.stl (job 4f51176a) on spool #1, Elegoo PLA, white? I can see the bed is clear [y/N]"), or Yes on the card. What comes of it, started or held and why, is said before the prompt is back. `start 3` puts 3 first and offers it. `reject` ends the offered job. The checks at Start, the arming and the outcome are the same as any job's. An outcome you haven't recorded doesn't keep the next one back: the card still asks it, oldest first.
- **A quantity** is that many prints, each a job with its own ledger row and outcome. The copies are prepared with the first, answered and reviewed once, and print its G-code under their own names.
- **The machine's steps keep their limit:** a job whose slicing runs past the hour, from when it last came back from you, stops, saying so in its line: `retry 3` prepares it again with what you gave it, or `remove 3`.
- **The queue survives:** `quit` or Ctrl-C puts it by, and `--queue` alone takes it up as it was, each job where it waited. `--list` shows them under "Waiting for you".

The queue's jobs prepare beside the prompt, so what they log isn't shown on it. While `queue>` is open, the line above it says what needs you and what just happened, rewritten in place as it changes, and what you're typing is left as it is; the whole of what happened to each (ready, offered, started, held, stopped, ended) is said at the next `queue>`. Each job keeps its own `job.log` in its folder, as a lone job does: what its preparing logged, what the queue said of it, and its screens and what you typed at them.

**The queue keeps a log of its own** (mqucifer/print-shop#386), and says where once it opens: `~/print-shop/jobs/logs/queue-<start time>.log`. Its first lines say when the queue started, the commit its checkout was at (`git rev-parse HEAD`, or "unknown") and the Python version, since a queue left open across a `git pull` can run new code beside old. Then it holds what the terminal showed, prompts and what you typed too, and everything every thread of the queue logged at INFO and up, with the thread's name, which the terminal leaves out. No key, token or password is written to it. If the queue stops on an error, the terminal says so in one line and names this log, which holds the whole traceback; an error in one of its threads is said the same way, and a job's thread's is in that job's `job.log` too. A hard crash in a native library still leaves each thread's stack there. The last 30 queue logs are kept, older ones removed; a job's `job.log` is never removed. A lone job's crash is written into its `job.log` the same way.

### Files sent to the queue

Files can be sent to the queue with one command, by a Claude session in any repository or by you, and picked up when you can (mqucifer/print-shop#226). The queue keeps its own copy of each, with its notes file, its design run's context as it reads then, and for G-code the Orca project it was sliced from, so the originals can move. Sending answers nothing, approves nothing and arms nothing, whatever `PRINT_AGENT_ALLOW_HARDWARE` says.

```
uv run python scripts/send.py --by "you" --note "the box set: lid first" lid.stl x2 for="the box's lid" loaded=handled suggest="wall_loops=4 because it clips on" box.stl spool=2
```

- After each file, besides `x2` and `spool=2`: `for="..."` and `loaded=...` say what a part is for and how it's loaded, which the questions read back for you to confirm (`loaded` is one of the purpose question's four); `seen=top,walls`; `project=P.3mf` for G-code; and `suggest="KEY=VALUE because why"`, a setting the sender suggests.
- **What a sender suggests is only offered.** At the review it's under "SUGGESTED BY" the sender, unticked, with why: `use N` takes it, as your correction marked as taken from their suggestion. Left, it reaches neither the slice, your corrections nor a lesson.
- **The same bytes for the same spool aren't sent twice:** the answer names the job that waits. The same bytes as a past print are queued, saying that print and how it came out.
- **A file sliced by hand that someone sent waits for you to look at it** before it's ready, so it's never offered with the bed's question as its only screen: "needs you: look at what it prints". `look 3` shows what `--sliced` shows (what the file is, Orca's estimate, its settings against your tuning, its objects' overrides, and the slice's reading with its pauses), then `ok` makes it ready and `reject` takes it out unprinted. A sent part is reviewed as any part is. Your own hand-sliced file, added at `queue>`, isn't asked.
- **At `queue>`, "SENT TO YOU"** gives each send in a line: who, when (the Mac's time: "04:43 today", "22:43 yesterday"), the note, and its jobs' numbers, whose steps are on their own lines above. `sent 3` shows what came with job 3: where the file was, its notes, the project, the suggestions, and what wasn't taken. A file sent while the queue is open is taken up within a second; otherwise when `--queue` next opens. `--list` shows sent jobs with who sent them, and when each reached its step, in the Mac's time.

**For Claude sessions on this Mac,** the skill `skills/send-to-queue/` tells any session how to send and that sending is all it does. Install it once, for every session, as a link to the repository's copy, so it stays current with main:

```
mkdir -p ~/.claude/skills
ln -s ~/Documents/git/print-shop/skills/send-to-queue ~/.claude/skills/send-to-queue
```

A session started after that finds it by its description ("send files to the person's print queue"). To take it away, `rm ~/.claude/skills/send-to-queue`.

## A file you sliced by hand

For a print you set up yourself in Orca (mqucifer/print-shop#164): a test with a different setting on each object, a calibration print, or a job you know is good. print-shop sends it **as it is** and keeps it in the ledger. It asks no questions, proposes nothing, applies no lesson and slices nothing again.

1. **Export it from Orca.** Slice the plate, then either:
   - **the plate's sliced file** (`.gcode.3mf`; File, Export, "Export plate sliced file"). **Use this one when objects have their own settings:** it carries each object's overrides, and print-shop keeps them. The G-code inside it is what's sent, byte for byte;
   - **G-code** (`.gcode`). Its settings are kept, but G-code names its objects without their overrides. Add `--project light-test.3mf`, the saved Orca project it was sliced from, and they're read from there, matched to the G-code's objects by name. Without it the ledger says they weren't kept.

   The plate file's overrides were tested on the file Orca 2.4.2's command line exports. **Check the dry run's "per-object overrides" lines against what you set in Orca:** if the file you exported from Orca's window carries none, it says so, and `--project` gives them.

   A file with several sliced plates ("Export all sliced file") needs `--plate N`. An unsliced project is refused.

2. **A dry run, unarmed,** then the print:

   ```
   uv run python scripts/print_job.py --sliced ~/print-shop/parts/light-test.gcode.3mf
   PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py --sliced ~/print-shop/parts/light-test.gcode.3mf
   ```

   Arming is the same as for any job: only `PRINT_AGENT_ALLOW_HARDWARE=1` on the command's own line, typed by you. The bed is clear, as before.

3. **What it shows before the gate,** which is what the ledger keeps:
   - which file it took, and the sha256 of the bytes it will send;
   - Orca's estimate: the time, the filament and the layers;
   - the three profile names Orca wrote, and **each setting that differs from your tuning** for the loaded spool, as `tuning -> file`. A slice made with exactly your tuning lists none. A setting your tuning doesn't state is listed when Orca itself says it was changed from its system preset, with `Orca's default` as the tuning's value;
   - **each object's overrides,** named as the G-code names the object;
   - the slice read layer by layer, as the review reads one: each layer's time, each feature's time and area, the seam, and **any pause written in the file** (the file doesn't say whether it's a swap or an insert). It's a report. Nothing is proposed and nothing is written back.

4. **The loaded filament and the fitted nozzle are checked against the file.** If the file is sliced for another filament type, another variety print-shop knows, or another nozzle than the inventory says is on the printer, it isn't sent, and it says what differs. Orca writes Bambu's PETG as `PET`: with a profile print-shop knows, `PET` and `PETG` are the one type, and the variety still has to match. With a profile it doesn't know they aren't, as Orca also has a true PET (`Generic PET @Elegoo Centauri`). Change the inventory if it's wrong (`stock load`, `stock fit`). To print it anyway with what's loaded, add `--loaded-ok`; the ledger keeps that you did.

5. **Then the approval gate, the watching, the frames and the outcome question,** exactly as above. The file is copied into the job's folder when the job starts, under a name carrying the job id, and that copy is what you approve: it's hashed again just before the upload, and a file that has changed isn't sent. Editing the file in Orca after that changes nothing for this job; send it again for a new one.

6. **In the ledger** (`--list`, and the print desk) the job is marked `sliced by hand`, with the settings by profile, what differed, the overrides, Orca's estimate beside the real time from its start to its end, your outcome, your note and the frames. The printer doesn't report the filament it used, so only Orca's estimate is kept for that. An outcome with a note, a flaw or a failure is a lesson candidate, keyed by the file's own settings (`docs/print-lessons.md`).

**To print one again,** by its job id (the print desk shows the line to copy):

```
PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py --again 3f2a…
```

It sends the file that job printed, kept in its folder, as a new job marked as a reprint of the old one, with the old one's overrides. It's refused if the kept file has changed or is gone (send the file again with `--sliced`), and if what's loaded isn't what the file names, unless you add `--loaded-ok`. A job print-shop sliced prints again the same way, and can be changed too: the next section.

## A finished run, printed again

To repeat a good print, or repeat it with one small change, without the questions, the model and that day's lessons again (mqucifer/print-shop#216).

**Find it:**

```
uv run python scripts/print_job.py --runs
uv run python scripts/print_job.py --runs lid white
```

Every run that ended is listed, failed ones too, newest first: when, the part and the job's id, the outcome with your note, the spool, and what you changed at its review, your corrections and what you took (or that you changed nothing, or that it was a print again of another, and how). A failed run prints again unchanged if you say so: its screen says it failed, at the Enter line. Words find runs by part, colour, filament, note or outcome. It only reads, beside a running job.

**Print it again:**

```
PRINT_AGENT_ALLOW_HARDWARE=1 uv run python scripts/print_job.py --again 3f2a…
```

The run's id, or the start of it. It shows the run, what's kept of it, its settings, and what's suggested, then:

- **Enter prints it as it was:** the G-code that run printed, kept in its folder, goes to the gate as it is. Nothing is asked, proposed or sliced. It's checked against the sha256 the ledger kept of what was sent, and a file that's gone or has changed says so and prints nothing.
- **A change slices it again:** type `layer_height=0.16` (several with `;`, `because …` as at the review). It's sliced from that run's own part, in its pose, with the profiles and the settings it printed with, and your change over them. No question and no model. The new slice is shown against that run's G-code, read from both: Orca's time, plastic and layers then and now, the pause, each setting you changed, and a change that didn't move the slice. Anything else that came out different (a profile edited since, say) is **kept at that run's own value**, read from its G-code, and sliced again, so the change is your change alone: it's said, `KEPT wall_loops at 2, as that run printed it: its profile says 7 now`. "Nothing else differs." when nothing does. A setting that can't be kept so is named, **ALSO DIFFERS**, and Enter asks once before printing it so. Another change slices again from the run; `undo` goes back to it as it was; Enter sends what's shown; `stop` ends it with nothing sent.
- **What's suggested is never applied by itself:** a lesson kept or edited since that run, for its part and filament, whose setting it printed otherwise, and a setting asked at that run that didn't reach its slice (mqucifer/print-shop#206). `take 1` takes one, as a change.
- `--again 3f2a… --change "sparse_infill_density=35%"` does the same without asking: it shows the comparison and goes on to the gate. If something else would differ that can't be kept at the run's value, it's not sent, saying what: run `--again` without `--change` to see it and say.

The new job is a print again of that run in the ledger, with its own outcome. `--list`, `--runs` and the desk say so, with the changes, how it differed and what was suggested. Start, its checks and the arming are any job's: what's loaded must be what the file names (`--loaded-ok` as for a hand-sliced file), and the bed's question is asked.

- **What each job keeps for this:** from its slice, its G-code's sha256 (in the ledger), and in `jobs/<job>/again/` a copy of its part and the three profiles it sliced with. A queued copy has its first's.
- **A run from before kept none of those.** What can't be checked is said: its G-code is checked by its settings, Orca's time and its layers against the ledger, but not its bytes; its part is looked for by its sha256 where its log names it, in its folder and in the parts folder; its profiles are the store's files it names, each checked by its hash, with today's plate setting. An edited profile is said, and the comparison shows what it changes.
- **Its pause** is given at the height that pauses where that run did, and one whose G-code doesn't say where it paused is left out, saying so: type the top of the layer to pause after. A swap's spools aren't tracked through a print again, as for a hand-sliced file: the gate still shows the pause.
- **A plate of several parts, and a file you sliced by hand,** print again as they were. Change a hand-sliced file in Orca. The pose stays the run's: another pose, or another file, is a new job (or "Use these" at its review, mqucifer/print-shop#211).

**From the queue:** `runs` and `runs WORDS` at `queue>`, then `again 3f2a…` (with `spool=2` for another spool of its filament) shows the same screen, and Enter adds it to the queue, ready to print.

## Starting from your phone

A ready job can be armed and started from your phone, on the home Wi-Fi only (mqucifer/print-shop#214). A person arms each start: the phone's confirm arms that one job for that one start, and it disarms straight after.

**Once: set it up.**

1. At the router, reserve the Mac's address on the home Wi-Fi, so it keeps it.
2. In the settings (`~/.config/print-shop/.env`), set `PHONE_HOME` to that address with its network, written `A.B.C.D/24`. Optional: `PHONE_PORT` (8765; not 80), `PHONE_ROUTER` if the run says the router's address can't be read, and `PHONE_HA_HOST` if Home Assistant isn't on the broker's host (`MQTT_HOST`). The page listens on that address only, and refuses a public one. It looks up Home Assistant's host once as it starts, and stays off, saying so, if it can't find it.
3. **Pair your phone, at the Mac's own keyboard:**

   ```
   uv run python scripts/phone.py pair "Your phone"
   ```

   It shows the page's address and a 10-character code. On the phone, on the home Wi-Fi, open the address's `/pair`, tap through, and type the code. It lasts 10 minutes, works once, and dies after 5 wrong tries. `pair` won't run from a script, a session's shell, or a login from elsewhere. That's a speed bump against a slip, not a lock: a process on the Mac that means to can get round it, as it could type the flag. Pairing itself is refused from the Mac's own address, so a second device on the home Wi-Fi has to type the code. The phone is signed in for a year. The Mac keeps only a hash of its sign-in. `phone.py list` shows the paired phones, and `phone.py forget "Your phone"` signs one out at once.

**Each print.**

1. Run the job as before. Without the flag, the phone is how it starts; with it, the terminal and the card start it too (the table above). The run says `Your phone's page: http://…/ , and its Start: http://…/start , on the home Wi-Fi only` (`https://…` once it's on HTTPS, below), and the card links to Start ("Start it on your phone"). It opens in the phone's browser, never inside Home Assistant.
2. At the gate, the phone's Start page shows the job, and what Start checks: time and plastic, the pause, the spool, the nozzle, the file and settings, and the printer. Each row says its result, and what to do where one fails.
3. Look at the bed, tick **I can see the bed is clear**, and press **Start**. The same checks as `start` here run again. If one holds it, the phone says why, nothing is armed, and you Start again once it's mended (reload the page). Started, the phone says `Started by you. Disarmed again.`, once the printer has started it; a start that fails at the printer says `Not started: …`, and why. If sending the file takes longer than the phone waits, it says `Starting: …`, and the Start page says how it went once you reload. The ledger keeps who armed it, from where and when, with the print's row.

**What's refused, in words:**
- a confirm used twice, or more than 10 minutes old, or from another phone, or for a gate that's moved on;
- anything signed out;
- **anything that isn't a phone's own address on the home Wi-Fi:** the Mac itself (a tunnel or a script on it), the router (a port forward), Home Assistant's host (its remote access or an automation), another network, or any request carrying a proxy's headers. The phone shows `You're away from home`, and the job waits.

**What it doesn't claim:**
- **Without HTTPS set up, the page is plain HTTP.** Anyone who can read the home Wi-Fi's traffic, and copies a phone's sign-in, could arm a ready job from the home network. Serving the page over HTTPS ("The page over HTTPS", below) closes that: the sign-in's cookie is then `Secure`, and sent over HTTPS only, and a sign-in made over plain HTTP never signs in over HTTPS.
- **A copied sign-in works from any device on the home Wi-Fi,** for a year or until `phone.py forget`. Binding a phone to its Wi-Fi hardware address was weighed and left out: an iPhone rotates its private Wi-Fi address, and would be refused.
- **A VPN that puts its clients on the home range isn't told from a phone at home:** some routers' WireGuard or IPsec servers, bridged OpenVPN, or a VPN's subnet router on a machine at home. There's no such VPN in the house (the Sponsor, 2026-11-24). **If one is ever added, change this check first,** before using it.
- Another machine on the home network relaying raw traffic looks like that machine. What it carries is still your phone's own page and confirm, pressed by you.

### The page over HTTPS

The page can serve HTTPS itself, with a certificate for its own name (mqucifer/print-shop#312). It's for when print-shop moves to its own host, and is set up there once. Until then, the page is plain HTTP, as above.

**What's needed, in general words:**
- **A name for the page,** such as `print.<your domain>`, and a local DNS record (at the router, or the home network's DNS) pointing it at print-shop's host on the home Wi-Fi: the address in `PHONE_HOME`.
- **A certificate for that name alone,** never a wildcard's and never one that names anything else: a certificate for more names than the page's puts their key on this host. The home network's ACME client issues it: a reverse proxy on the same host, which holds port 443, or any other. print-shop doesn't renew it and doesn't talk to the ACME client.
- **A job that copies it after each renewal** into a folder of print-shop's own, readable by print-shop's user only: the certificate with its chain (PEM) and its key (PEM, not encrypted). The ACME client's own renewal hook, or a timer, does it. Copy the certificate and the key both: print-shop takes a new pair once both are there, and serves the one before until then.
- **The page's own port, `PHONE_PORT`** (8765, not 80, and not 443, which the proxy holds). Allow it in the host's firewall on the home network only.
- **print-shop runs straight on the host, never behind the proxy, a container's port forwarding, or anything else that relays.** The page tells a phone at home by the connection's own address. Behind anything that relays, every phone is refused as `You're away from home`, so nothing is weakened, but nothing works either.

**Set it up.** Beside `PHONE_HOME` and `PHONE_PORT`, set all three of these:

```
PHONE_NAME=print.<your domain>
PHONE_TLS_CERT=/path/to/print-shop/tls/fullchain.pem
PHONE_TLS_KEY=/path/to/print-shop/tls/key.pem
```

With all three set, the page is HTTPS only, at `https://<PHONE_NAME>:<PHONE_PORT>/`. Plain HTTP to that port is closed without an answer, and `Host` and `Origin` must name the page's name, not its address. With one or two set, the page stays off and says which is missing (`PHONE_TLS_KEY isn't set (PHONE_NAME and PHONE_TLS_CERT are)`): it never falls back to plain HTTP. With none set, the page is as before. Every check above stays as it is.

**The first time it serves HTTPS,** the run says `The phone's page is now https://…/: pair your phone again with phone.py pair`. Each phone paired over plain HTTP is signed out, and named. Its sign-in went where a copy could be read, so over HTTPS it never signs in, and each start over HTTPS deletes any left. The phone's browser keeps its cookie for the old address only anyway. Pair each phone again (step 3 above), at the new address. Change the page's address in `ha-configs/print_shop_notices.yaml` to the https one too. The card's links follow the run's own.

**Check that the page sees the phone itself.** Run `phone.py pair` and pair from the phone, on the home Wi-Fi. The run's log says `a phone was paired as "…" from A.B.C.D`. Compare that address with the phone's own (on an iPhone: Settings, Wi-Fi, the network's ⓘ, IP Address). It must be the phone's. If pairing says `You're away from home` with `this came through the Mac itself` or `this came from outside the home network`, the page is seeing something that relays (the proxy, or a container's forwarding), not the phone. Run print-shop on the host itself until it's the phone's own address.

**The certificate is checked as the phone's browser will check it,** apart from who issued it, which the phone checks. The page stays off, saying why at the run's start, if the certificate doesn't name `PHONE_NAME`, is a wildcard's or names more than the page, is out of date or not valid yet, or if the key isn't its own. The files are read again for each connection, so a renewal is served without a restart. A renewal that fails its check is said once in the log, and the certificate before it is served while it lasts.

**Running out.** A run's start says `The phone's certificate runs out on … and hasn't been renewed: check the job that copies it.` once fewer than 14 days are left. An ACME client renews well before that, so the copy isn't running. Once the certificate runs out, the page answers nothing. The phone shows only that it can't connect. The run's log, and the queue's live line, say `The phone's page is off: its certificate ran out on …, and no good renewal is in …`, until a good one is copied in. No restart is needed then either.

The flag still works: in a run armed by it, `start` at the terminal and the card's **Yes, print it** start the print, as before. Without it, nothing in Home Assistant, no MQTT message, no setting and no test can arm a start.

## print-shop on your phone

While a run is on (`--queue`, a job, or a `--resume`) and the phone's Start is set up (above), the phone has all of print-shop's day-to-day, not only Start (mqucifer/print-shop#221). It's the same signed-in page, on the home Wi-Fi only: from anywhere else, or signed out, it shows nothing and does nothing. Nothing on it arms but Start.

**Opening it.** On the phone, on the home Wi-Fi, open the address the run says (`Your phone's page: http://…/`), or tap **The queue, on your phone** on the card. Add it to the Home Screen from Safari's share menu to open it in one tap. It opens in the phone's browser, never inside Home Assistant: the sign-in lives in the browser you paired in.

**What it shows:**
- **Main** (`/`): what's printing now (about how long is left, and a pause ahead, by the slice's own times), what was sent to you or waits on you, what's ready by spool, and what's getting ready. Tap a job for its page: **Hold** / **Let go**, **First**, **Remove** (it asks once), **What the slice shows**, and **Print it in another spool instead?**; a job stopped past the slice's limit has **Retry** too, and one the model is still reading for its questions, with nothing asked, has **Go on without them**. These are the queue's own `hold`, `release`, `first`, `remove`, `spool`, `retry` and `go`, and the phone says them by its buttons, never as commands to type (mqucifer/print-shop#476). What a job needs from you opens from its row's word at the right: **Answer**, **Review**, **Look** or **Approve**.
- **Finished** (`/runs`): every run, newest first, found by part, colour or note. A run waiting for its outcome takes it here, as the card's Record does: the card and the phone can't disagree. After a swap, the spool on now is picked in the same words as the card's, with nothing pre-selected. **Print again** queues it as it was. **Change and print again** turns the nozzle up or down, and slices it again only when you put it in the queue, as `again` does. Neither starts it: Start is still yours.
- **The questions** (Answer): what the part's notes give comes first, with **That's right**, and **Change** on any one asks that one alone. Then each question, with nothing picked, as Enter picks nothing at the Mac. **In your own words** is read back as the terminal reads it ("So supports off?") before it counts, and **Yes** or **No** answers that. Files whose questions are the same get the same answers when **Same answers for …** is ticked, as `answer 2 4 5` gives them. While the model still reads the part, its questions come later, and **Skip the model's questions** goes on without them, as `go` does.
- **The review** (Review): **Use these**, ticked as at the Mac, each with whose it was and why, and why one isn't ticked; what the slice and the model propose, to take or to turn down with a reason; and every section of the terminal's review below. **Change other** finds a setting by plain words and takes its new value and why. **Looks good, make it ready** is `ok`: the job is ready, and waits for Start. Whatever the terminal would ask next (a turn that's waiting, what's ticked and not used, a pause's purpose) is asked on the phone in its words, with a box to answer as at the Mac. Sending the pose back is still at the Mac (`review N`, then `orientation`).
- **Look** and **Approve**: a sent file sliced by hand, all of what `look` shows, then **OK** or **Reject**; and the mesh gate, **Approve** or **Reject**.
- A page that's out of date (answered at the Mac meanwhile, or sliced again) changes nothing, and says so. The Mac and the phone can both be open on a job: whichever answers first stands.
- **Filaments** (`/filaments`): what's loaded, a swap job's spools, and what's on the shelf. **Load** is `stock.py load`'s: where a swap print left what's on unknown, it asks whether that print is over first. Adding a spool is still `stock.py add` at the Mac.
- **What the slice shows**: a bar a layer, with the pause as a gap; tap a bar for that layer.

**Notices.** The run sends three through Home Assistant: a job needs you, a pause is 5 minutes away, and a print ended. Once, add `ha-configs/print_shop_notices.yaml` as an automation, with your phone's notify action and your `MQTT_TOPIC_PREFIX` in it (the file says where). Tap **Open** on a notice to open the page in the browser. If a tap opens it inside the companion app instead, it says "Not signed in": open the link in the browser you paired in.

## The print desk: reading a job, and running it again

A page on the Mac shows what's loaded and every job (mqucifer/print-shop#139), so a job can be read after it's scrolled past, and a past job's settings copied to print it again. From print-shop's checkout:

```
uv run python scripts/print_desk.py
```

Then open <http://127.0.0.1:8719/> in a browser on the Mac. `--port` picks another port. It listens on 127.0.0.1 only, so nothing else on the network reaches it, and Ctrl-C stops it. It can run beside a print.

- **The front page** shows the printer's fitted nozzle and loaded spool, the spools on hand, and each job, newest first: where it is (printing, waiting for your answer, its outcome, or ended without printing), its time and plastic, what it pauses for (a swap with its colours in order, an insert, or a pause that doesn't say), and its frames.
- **A job's page** shows the part, its pose and why, the questions with your answers, each setting proposed with its reason and who it's from (your answer, the model, a guard, a lesson, the slice's reading, or you), your corrections at the review, the slice's reading and what it flagged, the pause and what it's for, a swap's spools with their layers, the outcome with your note and the frames, and the job's log.
- **The job's log** is what the command showed for it, with each answer you typed, kept as `~/print-shop/jobs/<job>/job.log`. No key, token or password is written to it. Jobs from before the log was kept have none.
- **Run it again** gives three things, each with a Copy button:
  - the command line: the same part, nozzle, spool and profiles, and `--answers`. The part is found by its bytes, which the ledger keeps the hash of: at the path the job's log names, else anywhere under `~/print-shop/parts/` (or `PRINT_SHOP_PARTS` in the settings), else in the job's folder. Renamed or moved, it's still found. If no file has the same bytes, the page says it wasn't found, and the command names the part by its file name for you to give its path;
  - the correction line, to paste at the review when it asks, with what a pause was for (`pause_at=2.6 for insert`, or `colour_change=12.4 from #1 to #2` with the spools that print used; one that's used up since is left out, and asked);
  - the answers file: press **Save** and it goes to `~/Downloads`, where the command line looks for it. If the browser names it differently, change the path in the command to match.

  A job you sliced by hand has one line, `--again` and its id, and a "Sliced by hand" section with what was kept of the file. Any finished run also prints again with `--again` and its id, as it was or with a small change (above, "A finished run, printed again").

  What the lines can't carry is said under them: a pose you sent back is sent back again at the review (`orientation`), and a change you took from the slice is taken again (`take`) if it proposes it. If the questions asked are different this time, `--answers` refuses the file and lists the new ones; answer them as they come.

**The desk reads and copies; it never acts.** It opens the ledger read-only and writes nothing: it doesn't start a job, answer a question or arm the printer. The copied command line doesn't arm it either. Arming stays as above: `PRINT_AGENT_ALLOW_HARDWARE=1` on the command's own line, typed by you.

## If something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| `Not started, as only one runs at a time` | another `print_job.py` is live, and the sentence says at what | finish it, or Ctrl-C in its terminal; nothing was started |
| `ignored approve for job …` | a press named another job, or none, so this gate didn't take it | press again on the dashboard, which names the job at its gate |
| `MQTT_USER is not set` or `CREW_LLM_API_KEY is not set` | the settings file is missing a key | add it; nothing was started |
| `say what's fitted: --nozzle (mm) and --filament` | the nozzle or filament wasn't given | add both; nothing was started |
| `The inventory isn't set up` | no printer in the inventory yet | do step 2 of Before, or give `--nozzle` and `--filament` |
| `no nozzle is fitted` / `no spool is loaded` | the inventory doesn't say what's on the printer | `stock fit 0.4` / `stock load <id>` |
| `the fitted nozzle on cc1 is …` / `loaded on cc1 is …` | what you named isn't what the inventory says is fitted or loaded | change the inventory to match the printer, then run again |
| `No profile covers that nozzle` | the fitted nozzle is outside `profiles/scope.json` | fit the 0.4, or add the nozzle to the scope by PR |
| `Several PLA varieties are in the store` | the filament was given by type | name the loaded variety, from the list |
| `You've tuned '…' more than once` | that variety has several tunings | name the tuning you want, from the list |
| `can't print with … by Orca's rule` | the filament isn't marked for this machine or process | don't print; tell the operator, and fix the preset in Orca, then re-import |
| `… holds no G-code: it's a project, not a sliced plate` | `--sliced` was given an unsliced Orca project | slice it in Orca and export the plate's sliced file, or its G-code |
| `Not sent: the file is sliced for …` | the hand-sliced file names another filament or nozzle than the inventory says is loaded | load or fit what it names, fix the inventory, or add `--loaded-ok` |
| `… has changed since it was taken … nothing was uploaded` | the job's copy of a hand-sliced file was changed after the gate opened | send the file again with `--sliced` |
| `LOAD FIRST: it starts on spool #…` | the swap starts on a spool the stock doesn't have loaded | `y` at `ok` if it's on the printer, or load it and `stock load <id>` before you approve |
| `Not started: …` | you gave Start, and what's loaded in the stock isn't what the job was prepared for | do what it says (`stock load <id>`), then Start again; or, to print with what's loaded, Reject and run the job again; nothing was sent |
| `Not started: … was changed after …` | the G-code, the part's file or a profile changed while the job waited | Reject and run the job again; nothing was sent |
| `Not started: this job was sliced for a 0.4 mm nozzle …` | another nozzle is fitted in the stock | fit it and `stock fit 0.4`, then Start again; or Reject and run the job again |
| `Not started: the printer is not free …` / `the printer couldn't be read` | the printer is busy, paused, in error or unreachable | Start again when it's free; nothing was sent |
| `Not started: the bed isn't confirmed clear` | Start at the terminal had no `y` to the bed's question | clear the bed, `start`, then `y` |
| `ignored approve for …: it names a press this gate has spent` | a press sent again, or from before a restart | press again on the card, `start` at the terminal, or Start on your phone |
| `Not started: this run isn't armed …` | a Start here or on the card, in a run without `PRINT_AGENT_ALLOW_HARDWARE=1` (mqucifer/print-shop#214) | Start on your phone, on the home Wi-Fi; or stop, and `--resume` with the flag |
| the phone says `You're away from home` | Start came from somewhere other than a phone's own address on the home Wi-Fi: the line under it says which | start it from the phone on the home Wi-Fi; the job waits |
| `the phone's Start is off: this Mac doesn't have … now` | the Mac isn't on the home Wi-Fi, or its address changed | reserve the Mac's address at the router and set `PHONE_HOME` to it |
| `The phone's page is off: its certificate …` | the page's certificate doesn't name `PHONE_NAME`, names more, is out of date, or its key isn't its own (mqucifer/print-shop#312) | copy in a certificate for the page's name alone, with its key ("The page over HTTPS") |
| `The phone's certificate runs out on … and hasn't been renewed` | fewer than 14 days are left: the job that copies the renewal isn't running | check the ACME client's renewal and the copy job |
| `print-shop doesn't know what's on cc1 since …` | a print with a swap was sent, and you haven't yet said that it's over and which spool is on | answer it where it's asked (before preparing, or `y` at the review), or `stock load <id>` and `y`, or pick on that print's outcome card; then approve |
| `… still doesn't know what's on cc1, as nothing said … is over` | `stock load` recorded the load without a `y` to whether that print's over, or had no terminal to ask in | run `stock load <id>` in a terminal, and `y` once that print is over |
| `… loaded on cc1, so nothing was uploaded or printed` | the stock changed between your Approve and the start | nothing was started; `stock load <id>`, then run the job again |
| `the job is sliced for …, and spool #… is …` | a swap was to start on another filament than the slice's | load that spool and run the job again, or start on one of the sliced filament |
| `spool #…'s tuning was changed from …` | the spool's tuning was edited after the job was prepared | nothing was started; set it back and Start again, or Reject and run the job again |
| `printer preflight failed — printer.ready` | the printer is busy, paused, or in error | clear it at the machine, then run again |
| `printer preflight failed — printer.free_space` | the printer's storage is full | delete old files on the printer |
| The approval card never appears | the broker or the dashboard is wrong | check the broker settings; re-paste the dashboard |
| `without a ledger` | a bug: the program refuses to start a print it can't record | tell the operator |
