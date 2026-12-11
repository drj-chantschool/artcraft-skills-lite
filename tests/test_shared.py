"""The shared core: every skill's scripts/lite.py is a copy of shared/lite.py, and its plan
helpers behave. Headless and fast (no app needed)."""
import re
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "shared"))
import lite  # noqa: E402


# install.sh (bash, ln, Flatpak) and symlinked homes are Linux and macOS; Windows has install.ps1
# (tests/test_windows.py) and needs admin rights for a symlink.
NOT_WINDOWS = unittest.skipIf(sys.platform == "win32", "Linux/macOS only: install.sh, symlinks")


class Shared(unittest.TestCase):
    def test_every_copy_matches_the_core(self):
        core = (ROOT / "shared" / "lite.py").read_bytes()
        copies = sorted(ROOT.glob("*-lite/scripts/lite.py"))
        self.assertTrue(copies)
        for c in copies:
            self.assertEqual(c.read_bytes(), core, f"{c} is out of date: run python3 shared/sync.py")

    def test_settings_peel_off_the_end(self):
        opts, rest = lite.settings(" clip My File.mp4 from=1:05 to=20 title=\"a b\"")
        self.assertEqual(rest.strip(), "clip My File.mp4")
        self.assertEqual(opts, {"from": "1:05", "to": 20, "title": "a b"})
        opts, rest = lite.settings(" decal text=AMMO 42 at=right fade-in=2")
        self.assertEqual((rest.strip(), opts), ("decal", {"text": "AMMO 42", "at": "right", "fade-in": 2}))
        opts, rest = lite.settings(" template lower-third name=Ann Example title=Chief Baker bar_color=#ff8800")
        self.assertEqual((rest.strip(), opts), ("template lower-third",
                         {"name": "Ann Example", "title": "Chief Baker", "bar_color": "#ff8800"}))

    def test_prose_signatures_give_parameter_names(self):
        self.assertEqual(lite.prose_params("{control?: id, value?: number, values?: {id: n}, ids?: [photo]} — x"),
                         {"control", "value", "values", "ids"})
        self.assertEqual(lite.prose_params("{path?: file (.jpg/.png) | dir?, ids?}"), {"path", "dir", "ids"})
        self.assertIsNone(lite.prose_params("{kind, ...shape params}"))
        self.assertIsNone(lite.prose_params("{}"))
        self.assertEqual(lite.prose_params("{text?, name?, position? [x,y], box? (w,h), font?}"),
                         {"text", "name", "position", "box", "font"})
        self.assertEqual(lite.prose_params("{layer?, index?} | {layer?, above?: id|null} → {moved}"),
                         {"layer", "index", "above"})

    def test_problems_are_all_collected_with_did_you_mean(self):
        chk = lite.Problems()
        steps = lite.parse_steps("develop.set valu=1\nnope.cmd\n", chk)
        lite.check_steps(steps, {"develop.set": "{control?, value?}"}, chk)
        self.assertEqual(len(chk.items), 2)
        self.assertIn('did you mean "value"', chk.items[0])

    def test_make_takes_plan_and_out_in_either_order(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            plan = Path(d) / "plan.txt"
            plan.write_text("title Hi\n")
            out = str(Path(d) / "o.docx")
            for first in (True, False):
                want = [str(plan), out] if first else [out, str(plan)]
                self.assertEqual(lite.plan_and_out([str(plan), out], first), want)
                self.assertEqual(lite.plan_and_out([out, str(plan)], first), want)
                lines = "title Hi\np Body"
                want = [lines, out] if first else [out, lines]
                self.assertEqual(lite.plan_and_out([out, lines], first), want)
                self.assertEqual(lite.plan_and_out([lines, out], first), want)
                one = "title Hi there"  # one quoted line, no file
                want = [one, out] if first else [out, one]
                self.assertEqual(lite.plan_and_out([out, one], first), want)
                self.assertEqual(lite.plan_and_out([one, out], first), want)
            # an existing OUT (remade with --replace) opposite a one-line plan stays put
            Path(out).write_text("x")
            self.assertEqual(lite.plan_and_out(["title Hi there", out]), ["title Hi there", out])
            # a folder OUT with no ending is left alone
            self.assertEqual(lite.plan_and_out(["material bricks", "/tmp/x/bricks"]),
                             ["material bricks", "/tmp/x/bricks"])

    def test_every_skill_says_which_upstream_and_app_build_it_came_from(self):
        up = re.compile(r"upstream: midasmatterhorn/artcraft-skills@[0-9a-f]{40} [a-z-]+/$")
        app = re.compile(r"app: [A-Za-z ]+ \d+\.\d+\.\d+ \([0-9a-f]{9}\)$")
        skills = sorted(ROOT.glob("*-lite"))
        self.assertGreaterEqual(len(skills), 17)
        for d in skills:
            front = (d / "SKILL.md").read_text().split("\n---\n", 1)[0]
            meta = [line.strip() for line in front.splitlines() if line.startswith("  ")]
            ups = [m for m in meta if up.match(m)]
            apps = [m for m in meta if app.match(m)]
            self.assertTrue(ups and apps, f"{d.name}/SKILL.md needs metadata upstream: and app: lines")
            self.assertTrue(ups[0].endswith(" " + d.name.removesuffix("-lite") + "/"), d.name)
            files = [*(d / "scripts").glob("[a-z][a-z].py"), *(d / "references").glob("*.md")]
            for f in files:
                head = f.read_text().splitlines()[:4]
                for want in ups + apps:
                    self.assertTrue(any(want in line for line in head), f"{f} lacks: {want}")

    def test_the_readme_table_is_what_the_skills_provenance_lines_say(self):
        # The README's table (Tested with, Based on) is written from each skill's own app: and
        # upstream: lines, so a re-test that updates them must regenerate it (the owner, 2026-12-03:
        # "a hash tracking system kind of like the upstream one").
        import readme_table
        readme = (ROOT / "README.md").read_text()
        self.assertEqual(readme_table.written(readme), readme,
                         "README.md's table is out of date: run python3 shared/readme_table.py")
        table = readme_table.table()
        for d in sorted(ROOT.glob("*-lite")):
            app, version, commit, sha, folder = readme_table.provenance(d.name)
            row = next(r for r in table.splitlines() if f"[`{d.name}`]" in r)
            self.assertIn(f"{version}&nbsp;@&nbsp;`{commit[:7]}`", row)
            self.assertIn(f"/tree/{commit})", row)
            self.assertIn(f"artcraft-skills/tree/{sha}/{folder})", row)

    def test_the_readme_table_names_a_skill_it_has_no_line_for(self):
        import readme_table
        with mock.patch.object(readme_table, "PURPOSE", readme_table.PURPOSE[1:]):
            with self.assertRaisesRegex(readme_table.Problem, "add photocraft-lite to PURPOSE"):
                readme_table.table()

    def test_guard_outputs_checks_every_target_against_every_input(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            pic, part = Path(d) / "pic.png", Path(d) / "out-2.png"
            pic.write_bytes(b"x")
            part.write_bytes(b"y")
            run = lambda targets, *flags: subprocess.run(  # noqa: E731
                [sys.executable, "-c", "import sys, lite; lite.guard_outputs(sys.argv[1].split(','), "
                 f"[{str(pic)!r}])", ",".join(map(str, targets)), *flags],
                cwd=ROOT / "shared", capture_output=True, text=True)
            r = run([Path(d) / "out-1.png", pic], "--replace")  # an input, even with --replace
            self.assertIn("inputs are never overwritten", r.stdout)
            r = run([Path(d) / "out-1.png", part])  # an existing target needs --replace
            self.assertIn("already exists", r.stdout)
            self.assertEqual(run([Path(d) / "out-1.png", part], "--replace").returncode, 0)

    def test_png_round_trip(self):
        px = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (10, 20, 30)]
        self.assertEqual(lite.decode_png(lite.encode_png(2, 2, px)), (2, 2, px))

    def test_16_bit_and_alpha_pngs(self):
        import zlib
        chunk = lambda k, d: len(d).to_bytes(4, "big") + k + d + zlib.crc32(k + d).to_bytes(4, "big")  # noqa: E731
        row = b"\x00" + bytes([0xff, 0x01, 0x80, 0x02, 0x00, 0x00, 0xff, 0xff,   # 16-bit RGBA, 2 pixels
                                0x10, 0x00, 0x20, 0x00, 0x30, 0x00, 0x00, 0x00])
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", (2).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([16, 6, 0, 0, 0]))
               + chunk(b"IDAT", zlib.compress(row)) + chunk(b"IEND", b""))
        self.assertEqual(lite.decode_png(png), (2, 1, [(255, 128, 0), (0, 0, 0)]))
        self.assertEqual(lite.png_alpha(png), 0.5)


# LightCraft 0.22.0's own docs (commands --json), for the write detector.
LC_DOCS = {
    "curve.exportPresets": "{path, names?: [name] (default: every user preset)} — writes a .lccurve JSON file → {path, count}",
    "keyword.export": "{path?} — the keyword list as a file (Lightroom Classic's format, which Capture One, Photo Supreme "
                      "and Bridge read) → {keywords, captureOneRefuses: keywords with ; , < > that Capture One's importer "
                      "refuses, unwritable: keywords left out because the format can't hold them, text when there is no path}",
    "keyword.import": "{path | text} — a keyword list (Lightroom Classic's format, also Capture One's and Photo Supreme's "
                      "Formatted Vocabulary File): adds the keywords the library doesn't have, gives those it has the "
                      "list's synonyms; one undo step → {added, updated}",
    "curve.importPresets": "{path | paths: [file]} — .lccurve JSON files ({format, version, presets: [...]}, an array of "
                           "presets, or one preset); same-named user presets are replaced → {imported: [name], failed: [[file, error]]}",
    "curve.savePreset": "{name} — the active photo's point curves under a name (replaces a user preset of that name; "
                        "built-in names are reserved), saved with the library",
    "print.exportPdf": "{path, ids?: photo ids (default selection)} → {path, pages, photos, bytes}; prints the current "
                       "print.get settings; replaces an existing output, never an original",
    "print.set": "{layout?: {style: singleImage|contactSheet, page: {paper}}, image?: {rotate?}}",
    "develop.set": "{control?, value?}",
    "mask.blend": "{path?, amount?}",
}

# Writers the verifier found the detector missed (real docs; PhotoCraft 0.23.1 unless noted).
WRITERS = {
    "file.export.quickExport": '{"path":str? (required unless Export Preferences › Location is "sameFolder" and the '
                               'document is saved)} → {path, format, bytes, warnings}',
    "layer.quickExportAsPng": '{"layer":id?,"path":text}',
    "file.export.artboardsToPdf": '{"path":str (.pdf),"artboards":[id]?,"quality":0..12=10} → {path, pages} (one raster '
                                  'page per board)',
    "layer.smartObjects.convertToLinked": '{"layer":id?,"path":str} (writes the contents there)',
    "file.saveTemplate": '{"path": string}',                                                   # WordCraft
    "file.saveACopy": '{"path":str (format from the extension),"quality":0..12?}',
    "file.bounce_mix": "{path, format?: wav|aiff|flac, bit_depth?: 16|24|32f, start?, end?}",  # SoundCraft
    "saveas": "{path, version?: 2000|2004|2007|2010|2013|2018, binary?: bool}",               # CadCraft
    "tableexport": '{handle, path? (.csv), separator?: "," | "\\t"} → {csv, rows, cols, path?}',  # CadCraft
    "folder.create": "{parent, name} — create a folder on disk inside `parent` (refused if the name is taken)",  # LightCraft
}
# Editing steps and in-app saves that must pass: (doc, params).
IN_APP_STEPS = {
    "brush.presets.save": ('{"name":string,"brush":{…BrushSettings}?=current brush}', {"name": "Soft"}),
    "document.presets.save": ('{"name":str,"settings":{"width":px,"height":px}}', {"name": "A4"}),
    "file.export.presets.save": ('{"name":str,"settings":{"format":"png|jpg|webp|tif|tga|ico"}}', {"name": "Web"}),
    "print.template.save": ("{name, folder?}: saves the layout, image settings, page and job (not the cells' photos or "
                            'the guides) in `folder` (default "User Templates"); an existing name (any case) is '
                            "replaced and stays in its folder unless `folder` is given → print.template.list",
                            {"name": "Proof", "folder": "User Templates"}),                    # LightCraft
    "track.bounce": ("{tracks?}", {"tracks": [1]}),                                            # SoundCraft
    "prop.set": ("{layer?, path|prop, value, time? (layer s by default)}", {"path": "transform/position", "value": [1, 2]}),
    "prop.addKey": ("{layer?, path|prop, time? (layer s by default), timeBase?: layer|comp, value?}",
                    {"path": "effects/blur/radius"}),                                          # EffectCraft
    "text.onPath": ("{text? (text layer), path? (vector or shape layer; default: the selected text and other layer), "
                    "start? (0..1 along the path), flip?}  the text follows the path", {"path": "Frame 1/Circle"}),
    "keyword.saveSet": ("{name, keywords?: [up to 9]} — the keyword set", {"name": "Trip"}),  # LightCraft
    "automation.write_range": ("{track?, param, start?, end?, value}", {"param": "volume", "value": 1}),
    "layerstate.save": ("{name, mask? (properties restoring sets)}", {"name": "plot"}),        # CadCraft
    "export.add": ("{ids?, setting? {size: 2x|512w|512h, suffix?, format?: png|jpg}}", {"ids": ["1:2"]}),  # FigCraft
    "export.presets": ("{} → [{name}]", {}),
    "pref.autoSave": ("{on?}", {"on": True}),
}

# The verifier's audit of step_files on the apps' real command lists (commands --json of LightCraft 0.22.0,
# GridCraft 0.20.0, DeckCraft 0.20.0, SoundCraft 0.21.0, MaterialCraft 0.4.1, AniCraft 0.3.0, EffectCraft 0.26.0,
# TextureCraft 0.6.1, FigCraft 0.19.0, VectorCraft 0.25.1, WordCraft 0.19.1, DesignCraft 0.22.0, CadCraft 0.21.0):
# (app, id, params, "pass" or "refuse", its doc as the tool hands it to step_files). "{file}" and "{dir}" are an
# existing file and folder (a "pass" step reads them); any other name does not exist. Passing: editing steps that
# read an existing file or folder, and params that only look like files (an in-package or Library folder,
# a cell, a property path, a direction, a handle, SVG path data). Refused: writers the id and doc rules miss,
# found by their params (a bare path=/folder=/dir= name, outputDir=, previewPath=, "(write the PNG here)").
REAL_STEPS = [
    ('gr', 'pageLayout.background', {"path": "{file}"}, 'pass',
     "{path? | clear?: bool} (sheet background picture)"),
    ('tc', 'file.reimportMesh', {"path": "{file}"}, 'pass',
     "Reimport mesh {path?, preserveStrokes?: bool (painted pixels follow the surface when the UVs "
     "changed; default false)} → {preserved?: texels re-projected}"),
    ('tc', 'bake.cage.set', {"path": "{file}"}, 'pass',
     "Load cage mesh {path} — a mesh with the low poly's triangles"),
    ('tc', 'bake.skew.set', {"path": "{file}"}, 'pass',
     "Set Skew Correction {ts?, value?: 0..1 | path: grayscale image}"),
    ('ec', 'file.setProxy', {"path": "{file}"}, 'pass',
     "{path, items?|item?}"),
    ('ec', 'mediaBrowser.go', {"path": "{dir}"}, 'pass',
     "{path?: folder | \"..\", importableOnly?}"),
    ('lc', 'photo.autoTagTracklog', {"path": "{file}"}, 'pass',
     "{path?: GPX file | gpx?: GPX text, ids?, offset?: camera clock's UTC offset for photos whose "
     "capture time has no zone (`+02:00`, or hours; default UTC), maxGap?: seconds (600), replace?: bool "
     "(also photos that already have GPS), dryRun?: bool} → {tagged, interpolated, nearest, skipped: "
     "{noTime, outside, hasGps}, assumedUtc, points, start, end, photos: [{id, gps, match}]} — positions "
     "from the track log by capture time; one undo step"),
    ('kc', 'transition.sound', {"path": "{file}"}, 'pass',
     "{builtin?: chime|click|camera|whoosh|drumRoll|laser | path? | data: base64, name?, none?: true (No "
     "Sound), stopPrevious?: true, loop?: bool (Loop Until Next Sound), index?} — the sound plays as the "
     "slide comes in"),
    ('kc', 'smartArt.picture', {"path": "{file}", "index": 0}, 'pass',
     "{id?, index, data?: base64 | path?: string | reset?: bool} (the node's picture placeholder in "
     "picture layouts)"),
    ('gc', 'branch.archive', {}, 'pass',
     "{id?}  set the branch aside without merging (it stays in the file and can still be opened) and "
     "close its tab"),
    ('gc', 'version.autosave', {}, 'pass',
     "{}  save an automatic checkpoint when the document has unsaved changes since the last version (with "
     "`pref.autoSave` on: changes made since it was opened); the app does this every 30 minutes; keeps "
     "the newest 20 autosaves → {saved, version?}"),
    ('gc', 'style.move', {"styles": ["S:1"], "folder": "Brand/Blog"}, 'pass',
     "{styles [ids], before? (style id; default: the end), folder? (\"Brand/Blog\"; \"\" = no folder: the "
     "styles are renamed into it)}"),
    ('gc', 'collab.forgetFile', {"file": "f81d4fae"}, 'pass',
     "{file, server?} → {forgotten, file, server, onServer}: drops the file from the list on this "
     "computer only. The file stays on its server until it expires, and without its owner token it can't "
     "be managed from here again (`collab.manageFile {action: \"remove\"}` takes it off the server instead)"),
    ('gc', 'vector.create', {"path": "M0 0 L10 10"}, 'pass',
     "{path (SVG path data) | points [[x,y],..], closed?, x?, y? (move the path's own origin: the layer's "
     "left/top is x/y plus the box's unscaled offset), width?, height? (scale the path; one keeps its "
     "proportion), parent?, index?, name?, props?, select? (default true)}"),
    ('cd', 'dimstyle.saveas', {"name": "Mine"}, 'pass',
     "{handle? (default: the first selected dimension), name} → {style, handle} (a new dimension style "
     "with the dimension's settings, overrides included; the dimension takes it and its overrides are "
     "cleared; the current style is unchanged)"),
    ('cd', 'arraypath', {"path": "1A3"}, 'pass',
     "{handles?, path (handle), count? (default 6) | spacing?, align?: bool (default true)}"),
    ('vc', 'object.pattern.saveCopy', {"name": "Tile"}, 'pass',
     "{name? (trimmed; blank: <pattern> copy)} while editing, save the current tile as a new pattern "
     "swatch → {name}"),
    ('mc', 'folder.rename', {"folder": "Textures", "name": "Maps"}, 'pass',
     "{folder, name} renames a folder and updates local graph references"),
    ('mc', 'file.new', {"folder": "Textures"}, 'pass',
     "{name?, folder?, kind? (material|function), template? (see graph.templates), size? (px, power of "
     "two)} adds a new graph to the package and opens it"),
    ('lc', 'print.template.move', {"name": "Proof", "folder": "Mine"}, 'pass',
     "{name, folder}: lists the template in another Template Browser folder (\"User Templates\" or one made "
     "with print.template.folder.create); its name and settings stay → print.template.list + {moved: "
     "false when it was already there}"),
    ('ec', 'prop.set', {"path": "transform/position", "value": [1, 2]}, 'pass',
     "{layer?, path|prop, value, time? (layer s by default), timeBase?: layer|comp, merge?, selected? "
     "(also the other selected layers), offset? (them by the same change), proportional? (with offset: "
     "Proportional Scrubbing, each layer by its share in selection order, the first none, the last all), "
     "dims? (with selected, a typed value: the components edited, e.g. [2] for Z; the other layers keep "
     "the rest of their own value), follow? (with dims: components that move on each other layer by the "
     "change its first typed component takes), factor? (with selected, a typed `*` or `/`: the other "
     "layers take their own value times it, in the dims components of a vector), addend? (the same for a "
     "typed `+`: their own value plus it)}"),
    ('ec', 'project.move', {"folder": "Comps"}, 'pass',
     "{items?: [id|name] (default: selected), folder: id|name|null (root)}"),
    ('wc', 'equation.move', {"dir": "left"}, 'pass',
     "{\"dir\": \"left|right|up|down|home|end|next|prev\"}"),
    ('dc', 'text.move', {"dir": "left"}, 'pass',
     "{dir: left|right|up|down|lineStart|lineEnd|storyStart|storyEnd, extend?, word?}"),
    ('sc', 'track.output', {"output": "main"}, 'pass',
     "{tracks?, output: main|none|bus name}"),
    ('sc', 'track.move_to_folder', {"folder": "Drums"}, 'pass',
     "{tracks?, folder}"),
    ('gr', 'data.textToColumns', {"destination": "B1"}, 'pass',
     "{range?, delimiters?: [\",\", \"\\t\", \" \", \";\"], other?: \"|\", fixedWidths?: [5, 10], treatConsecutive?: "
     "bool, textQualifier?: \"\\\"\", destination?: \"B1\"}"),
    ('lc', 'develop.targeted', {"target": "curve", "x": 0.5, "y": 0.5, "delta": 3}, 'pass',
     "{target: curve|hue|sat|lum, x, y (normalized image coords), delta (slider units; point curves: "
     "output levels 0..255), channel?: parametric|master|red|green|blue (curve)} — adjusts the curve "
     "region / colour-mixer bands under the point; returns the changed controls"),
    ('wc', 'file.options', {"userTemplatesFolder": "{dir}"}, 'pass',
     "{\"pane\": \"general|display|proofing|save|language|accessibility|advanced|agents\", \"author\": string, "
     "\"initials\": string, \"units\": \"inches|centimeters|millimeters|points|picas|auto\" (auto: the "
     "region's), \"region\": string (a locale tag like pl-PL, saved: the paper File › New starts on, the "
     "default units and the decimal separator; auto: the system's), \"typingReplacesSelection\": bool, "
     "\"insertKeyOvertype\": bool, \"overtype\": bool, \"marks\": {\"tabs\": bool, \"spaces\": bool, \"paragraphs\": "
     "bool, \"hidden\": bool}, \"checkSpelling\": bool, \"markGrammar\": bool, \"ignoreUppercase\": bool, "
     "\"ignoreNumbers\": bool, \"ignoreInternet\": bool, \"dictionariesFolder\": string (a folder of Hunspell "
     ".aff/.dic files searched first, saved; auto: clear the configured folder), \"userTemplatesFolder\": "
     "string (the folder File › New lists personal templates from, saved; auto: the app's own Templates "
     "folder; not a network folder), \"addWords\": [string], \"removeWords\": [string]} — with any setting it "
     "changes them and opens nothing; without, it opens File › Options (at `pane`). Returns the settings."),
    ('wc', 'file.listTemplates', {"dir": "{dir}"}, 'pass',
     "{\"dir\": string (the user templates folder; default: the one saved in File › Options)} → {\"dir\", "
     "\"templates\": [{\"label\" (the file name without its extension), \"title\": string|null (dc:title), "
     "\"path\", \"category\" (\"\" at the top level, else the subfolder's name), \"modified\": ISO-8601|null}] "
     "(.dotx and .dotm, at most 500, by category then label), \"truncated\": bool}; a network folder is "
     "refused"),
    ('ac', 'swatch.import', {"path": "{file}"}, 'pass',
     "{path: a swatch file (.json, from swatch.export) or a GIMP palette (.gpl), replace?: bool (default "
     "false: added at the end)} → {imported, count}"),
    ('ac', 'macro.import', {"folder": "{dir}", "path": "{file}"}, 'pass',
     "{folder, path (a saved command's file), name? (default: the file's), confirm? (to replace one of "
     "that name)} → {name, path, steps}: checks it and copies it in, last in the list"),
    ('vc', 'svgInteractivity.addFile', {"file": "{file}"}, 'pass',
     "{file: path or URL (written as given, without surrounding spaces)} link a JavaScript file to the "
     "document, after the others: SVG export writes a <script xlink:href> for each linked file. A file "
     "already linked (the same text) stays where it is; a document links at most 64 files → {files} (as "
     "svgInteractivity.info gives them)"),
    ('sc', 'track.save_preset', {"path": "mypreset"}, 'refuse',
     "{path, track?} — writes the track's type, width, mixer, inserts, sends and instrument as JSON"),
    ('ec', 'anim.savePreset', {"path": "fade"}, 'refuse',
     "{path (.ecpreset), name?} — saves the selected properties/effects; a text animator with a selected "
     "property is saved whole"),
    ('ec', 'anim.savePreset', {"path": "{file}"}, 'refuse',
     "{path (.ecpreset), name?} — saves the selected properties/effects; a text animator with a selected "
     "property is saved whole"),
    ('ec', 'templates.create', {"id": "lower-third", "projectPath": "newproj"}, 'refuse',
     "{id (templates.list) | path (.ectemplate), projectPath? (save the new project there; embedded "
     "footage goes to `<stem> Footage/` next to it), footageDir?} → an untitled copy (embedded footage "
     "extracted: `footage` lists the files)"),
    ('ac', 'macro.save', {"folder": "sub", "name": "m", "history": [0]}, 'refuse',
     "{folder, name, history: [index, ..] (as macro.history lists them) | steps: [{cmd, params?, "
     "label?}], confirm? (to replace a saved command of that name)} → {name, path, steps, rewritten}: "
     "keeps the steps as <folder>/<name>.json, last in the list"),
    ('ac', 'file.autosave', {"dir": "newthing"}, 'refuse',
     "{dir, session? (default headless-<process id>)}"),
    ('ec', 'file.autoSave', {}, 'refuse',
     None),
    ('vc', 'brush.saveLibrary', {"path": "mine"}, 'refuse',
     "{path?, names?: [brush names] (default: all), name?: library name (default: the document's), user?: "
     "false (save into the user library folder, listed under User Defined)} save the document's brushes, "
     "with the resources their art uses, as a brush library: a .vectorcraft document holding only them → "
     "{path, count, library?: id when saved to the user folder}; without path or user → {dataBase64: the "
     "file's bytes, count}"),
    ('vc', 'view.proofSetup.save', {"path": "{file}"}, 'refuse',
     "{path?: file | name?: a setup in the Proof Setups folder next to the preferences (at most 100 "
     "characters and no path characters; exactly one of the two), target?, intent?, simulatePaper?, "
     "preserveNumbers?, simulateBlack? (as view.proofSetup; default: the current proof setup's)} write a "
     "custom proof setup to a VectorCraft proof setup file (.vcproof, JSON) without changing the proof "
     "view. The target must be a device: workingCmyk, cmyk:<profile> or rgb:<profile> → {path, target, "
     "intent, simulatePaper, preserveNumbers, simulateBlack}"),
    ('lc', 'merge.hdr', {"previewPath": "{file}"}, 'refuse',
     "{ids?, align=true, deghost=none|low|medium|high, autoSettings=true, stack=false, preview=false, "
     "showOverlay=false, previewPath?}"),
    ('lc', 'slideshow.preview', {"path": "intro"}, 'refuse',
     "{id?: photo (default: the active one) | title?: \"intro\"|\"ending\", template?: a template id "
     "(slideshow.templates.list): compose with its settings instead of the library's, which don't change "
     "(the Template Browser's hover preview), width?, height?: pixels (16–4096; one given: the other from "
     "the aspect preview; neither: 1280 wide), path?: write the PNG here} — the photo's slide composed "
     "with the slideshow layout and overlays → {id, width, height, cell: [x0,y0,x1,y1], photo: "
     "[x0,y0,x1,y1] (the visible photo, slide pixels), overlays: [{kind: "
     "identityPlate|ratingStars|textN|watermark, box: [x0,y0,x1,y1]}], path | png (base64 PNG)}; with "
     "`title`, that title screen (`slideshow.titles`; drawn even while it is off) → {title, enabled, "
     "width, height, plate: [x0,y0,x1,y1] | null (the plate or text), path | png}"),
    ('ec', 'contentFill.generate', {"outputDir": "fills"}, 'refuse',
     "{layer?, method?: object|surface|edgeBlend, range?: workArea|entire, alphaExpansion? (px), "
     "lightingCorrection?: none|subtle|moderate|strong, referenceLayer?, referenceTime? (s), outputDir?, "
     "wait?: bool}"),
    ('gc', 'component.playground', {"path": "preview"}, 'refuse',
     "{id? (an instance, a component or a component set; default the selection), properties? {name: "
     "value} (variant, boolean, text and instance-swap properties, as instance.setProperties takes them), "
     "language? css|html|react|leptos|vue|swiftui|compose|arkui|flutter|uno (default react), path? (write "
     "the preview there as a PNG), scale? (the PNG's, default 2)} → {component, properties: [{name, type, "
     "options?, value}], language, code, width, height, path?}  the component with those property values, "
     "tried on a copy: its code and its look. Nothing in the document changes"),
    ('gc', 'data.fill', {"id": "1:2", "rows": [], "dir": "{dir}"}, 'refuse',
     "{id (the frame to repeat), rows: [{<layer name>: text | {text?, fill? (#rrggbb), visible?, fit? "
     "(true or text.fit's {maxLines?, minSize?, orphans?}: size the text to its box)}, name? (the copy's "
     "name)}] (every layer with that name in the copy; up to 500 rows), gap? (between copies, placed in a "
     "row to the right; default 100), formats? ([{name?, width, height}]: each row once per size, the "
     "copy resized so its auto layout reflows and named <name>-<format name>; e.g. feed 1080×1350, story "
     "1080×1920, square 1080×1080), dir? (export each copy there as <name>.<format>), format? "
     "(png|jpg|webp|svg|pdf; default png), scale? (default 1)}  one undo step  → {ids (the copies, in row "
     "order), missing (keys no layer is named), files? (paths written, one per copy: same file names get "
     "a numbered suffix), errors? ([{id, path, error}] for exports that failed; the copies stay)}"),
    ('wc', 'mailings.finish', {"path": "merged"}, 'refuse',
     "{\"path\": string (save the merged document), \"records\": \"all|current\" (current: the previewed "
     "record; default all, or from/to), \"from\": n, \"to\": n (record numbers, 1 = the first)}"),
    ('sc', 'file.print_score', {"path": "score"}, 'refuse',
     "{path?, tracks?} — engraves the MIDI tracks as a printable SVG page"),
    ('vc', 'document.compare', {"path": "{file}", "diffPath": "diff"}, 'refuse',
     "{path: an image file (PNG, JPEG, WebP, TIFF or BMP), artboard?: index=0, background?: "
     "\"#rrggbb\"=\"#ffffff\" (the render and the image are both flattened on it), threshold?: 0.08 (0–1), "
     "diffPath?: a PNG to write (each pixel's absolute R, G and B differences)} render the artboard at "
     "the image's size (the image's width in pixels over the artboard's width in points), drawn as "
     "document.export draws a PNG (linked images and placed documents from their files), and compare it "
     "with the image; an image whose height differs by more than a pixel from the artboard's height at "
     "that scale is refused (not in the browser) → {width, height, rmse: the root mean square of the R, G "
     "and B differences, 0–1 (6 decimals), over: the pixels with a channel that differs by more than "
     "threshold, total: the pixels, threshold, diffPath?, warnings?: as a PNG export's (type that doesn't "
     "fit its frame, an image that couldn't be decoded, type in a font or style that isn't available, "
     "previews drawn because a linked file can't be read)}"),
    ('cd', 'layout', {"option": "saveas", "path": "{file}"}, 'refuse',
     "{option: new|copy|delete|rename|saveas|set|list, name?, to?, path? (saveas)} (typed LAYOUT / "
     "-LAYOUT: option prompts)"),
    ('ec', 'renderQueue.setOutput', {"path": "out"}, 'refuse',
     "{item?|index?, module?: n, path: file path or template like [compName].[fileExtension]}"),
    ('dc', 'library.new', {"path": "lib"}, 'refuse',
     "{path?} — an empty Object Library (saved to `path` when given)"),
]


FAKE_MCP = r"""
import json, sys, time
sys.stderr.write(("log line, chatty " * 8 + "\n") * 1100)   # about 150 KB before the first answer
sys.stderr.flush()
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    print("loading plugins...", flush=True)                 # log noise on stdout
    print("42", flush=True)                                  # JSON, but not a reply
    if msg["method"] == "tools/call":
        name = msg["params"]["name"]
        if name == "hang":
            time.sleep(120)
        if name == "die":
            print("fatal: out of cheese", flush=True)
            sys.exit(3)
        res = {"content": [{"type": "text", "text": "pong"}]}
    else:
        res = {"protocolVersion": "2024-11-05"}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}), flush=True)
"""


def old_wav_levels(path, windows=0):
    """lite.wav_levels before it streamed (every sample in one list): the reference numbers."""
    import math
    import wave
    with wave.open(str(path), "rb") as f:
        ch, width, rate, n = f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes()
        raw = f.readframes(n)
    full = float(2 ** (8 * width - 1))
    vals = [int.from_bytes(raw[i:i + width], "little", signed=True) for i in range(0, len(raw) - width + 1, width)]
    db = lambda x: 20 * math.log10(x) if x > 0 else -120.0  # noqa: E731
    rms = lambda v: math.sqrt(sum(x * x for x in v) / len(v)) / full if v else 0.0  # noqa: E731
    out = {"seconds": n / rate, "rate": rate, "channels": ch, "bits": 8 * width,
           "peak_db": db(max((abs(x) for x in vals), default=0) / full), "rms_db": db(rms(vals))}
    if windows:
        step = max(1, len(vals) // windows)
        out["slices_db"] = [db(rms(vals[i:i + step])) for i in range(0, step * windows, step)]
    return out


class Core(unittest.TestCase):
    """Regressions found in review: each failed on the core before its fix."""

    def run_py(self, code, *args, env=None, timeout=60):
        import subprocess
        return subprocess.run([sys.executable, "-c", code, *map(str, args)], cwd=ROOT / "shared", env=env,
                              capture_output=True, text=True, timeout=timeout)

    def test_mcp_drains_stderr_skips_log_lines_and_times_out(self):
        import subprocess
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "fake_mcp.py"
            fake.write_text(FAKE_MCP)
            code = ("import sys, lite\n"
                    "m = lite.Mcp([sys.executable, sys.argv[1]])\n"
                    "print('answer', m.tool('ping', {})['text'], flush=True)\n"
                    "if sys.argv[2] == 'hang': m.tool('hang', {}, timeout=1)\n"
                    "elif sys.argv[2] == 'die': m.tool('die', {})\n")
            try:
                r = self.run_py(code, fake, "ping", timeout=30)
            except subprocess.TimeoutExpired:
                self.fail("Mcp hung: the server's stderr filled its pipe")
            self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "answer pong", ""))
            t0 = time.monotonic()
            r = self.run_py(code, fake, "hang", timeout=30)
            self.assertLess(time.monotonic() - t0, 20)
            self.assertEqual(r.returncode, 1)
            self.assertIn("error: tools/call hang got no answer in 1 s", r.stdout)
            self.assertNotIn("Traceback", r.stderr)
            r = self.run_py(code, fake, "die", timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("the app's MCP server stopped", r.stdout)
            self.assertIn("fatal: out of cheese", r.stdout)
            self.assertNotIn("Traceback", r.stderr)

    def test_step_writes_spots_raw_steps_that_write_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            precious, kw, pic = Path(d) / "precious.json", Path(d) / "words.txt", Path(d) / "pic.jpg"
            for f in (precious, kw, pic):
                f.write_text("keep me")
            new = Path(d) / "new.lccurve"
            sw = lite.step_writes
            # the review's case: keyword.export emptied an unrelated existing file
            self.assertIn("export", sw("keyword.export", {"path": str(precious)}, LC_DOCS["keyword.export"]))
            self.assertIsNotNone(sw("keyword.export", {}, LC_DOCS["keyword.export"]))
            # the doc alone says it writes, whatever the id
            self.assertIn("writes a .lccurve JSON file", sw("curve.presetsOut", {"path": str(new)},
                                                           LC_DOCS["curve.exportPresets"]))
            self.assertIsNotNone(sw("print.exportPdf", {"path": str(Path(d) / "p.pdf")}, LC_DOCS["print.exportPdf"]))
            # in-app saves and settings write no file
            for ident, params in (("curve.savePreset", {"name": "mine"}), ("print.set", {"layout": {}}),
                                  ("develop.set", {"control": "exposure", "value": 1})):
                self.assertIsNone(sw(ident, params, LC_DOCS[ident]), ident)
            # a reading command: an existing file is an input
            got = lite.step_files("keyword.import", {"path": str(kw)}, LC_DOCS["keyword.import"])
            self.assertEqual((got.writes, got.reads), (None, [kw.resolve()]))
            got = lite.step_files("curve.importPresets", {"paths": [str(kw), str(precious)]}, LC_DOCS["curve.importPresets"])
            self.assertEqual((got.writes, got.reads), (None, [kw.resolve(), precious.resolve()]))
            # a missing file a reading command names is left for the app to report (reading it harms nothing)
            self.assertEqual(lite.step_files("keyword.import", {"path": str(Path(d) / "gone.txt")},
                                             LC_DOCS["keyword.import"]), (None, []))
            # a command whose id and doc don't say it writes reads the existing files it names (they are inputs)...
            self.assertEqual(lite.step_files("mask.blend", {"path": str(pic), "amount": 2}, LC_DOCS["mask.blend"],
                                             inputs=[pic]), (None, [pic.resolve()]))
            self.assertEqual(lite.step_files("mask.blend", {"path": str(precious)}, LC_DOCS["mask.blend"]),
                             (None, [precious.resolve()]))
            # ...and would create a missing one
            self.assertIn("doesn't exist", sw("mask.blend", {"path": str(new)}, LC_DOCS["mask.blend"], inputs=[pic]))
            self.assertIsNone(sw("mask.blend", {"path": lite.value("1.50")}, LC_DOCS["mask.blend"]))  # a number
            self.assertIn("not a usable file name", sw("mask.blend", {"path": "a\0b.png"}, None))
            # relative paths are read from base (the plan's folder)
            self.assertEqual(lite.step_files("keyword.import", {"path": "words.txt"}, None, base=Path(d)).reads,
                             [kw.resolve()])
            # an import that mentions what another command writes is still a reading command (FigCraft)
            self.assertIsNone(sw("variable.import", {"variables": str(kw)},
                                 "{variables (the local variables JSON, as variable.export writes it: a path to a "
                                 "regular file; the modes variable.export lists under $extensions, else this file's "
                                 "collection's default mode)}"))
            # check_steps: by default (a doc known) refused with the line, reads added to inputs, the rest checked
            chk, inputs = lite.Problems(), [pic]
            steps = lite.parse_steps(f"keyword.export path={precious}\nkeyword.import path={kw}\n"
                                     "develop.set control=exposure value=1\ncurve.savePreset nam=x\n", chk)
            lite.check_steps(steps, LC_DOCS, chk, inputs=inputs)
            self.assertEqual(len(chk.items), 2, chk.items)
            self.assertTrue(chk.items[0].startswith('line 1: leave out "keyword.export": it writes files'), chk.items)
            self.assertIn("only OUT is saved, and no other file is changed", chk.items[0])
            self.assertIn('did you mean "name"', chk.items[1])
            self.assertEqual(inputs, [pic, kw.resolve()])
            # refuse_writes=False: names only, for a tool that guards step writes as outputs itself
            chk = lite.Problems()
            lite.check_steps(steps[:1], LC_DOCS, chk, refuse_writes=False)
            self.assertEqual(chk.items, [])
            # schemas with no doc (a {name: ...} dict) are judged only with refuse_writes=True (by the id alone)
            chk = lite.Problems()
            lite.check_steps(steps[:1], {"keyword.export": {"path": None}}, chk)
            self.assertEqual(chk.items, [])
            lite.check_steps(steps[:1], {"keyword.export": {"path": None}}, chk, refuse_writes=True)
            self.assertEqual(len(chk.items), 1)

    def test_step_writes_knows_writers_by_any_name_and_passes_in_app_saves(self):
        """The verifier's cases, with the apps' real docs (PhotoCraft 0.23.1, LightCraft, SoundCraft, WordCraft,
        EffectCraft, FigCraft, CadCraft)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            pic = Path(d) / "in.png"
            pic.write_bytes(b"x")
            (Path(d) / "renders").mkdir()
            for ident, doc in WRITERS.items():  # writers whose path names one of the plan's inputs: still refused
                got = lite.step_files(ident, {"path": str(pic)}, doc, inputs=[pic], base=Path(d))
                self.assertIsNotNone(got.writes, ident)
                self.assertIsNotNone(lite.step_writes(ident, {}, doc), ident)  # and without any path
            for ident, (doc, params) in IN_APP_STEPS.items():  # editing steps and in-app saves pass
                self.assertIsNone(lite.step_writes(ident, params, doc, inputs=[pic], base=Path(d)), ident)
            # a/b is a file only when folder a exists; a known file ending always is
            self.assertIn("doesn't exist", lite.step_writes("prop.set", {"path": "renders/x"}, IN_APP_STEPS["prop.set"][0],
                                                            base=Path(d)))
            self.assertIn("doesn't exist", lite.step_writes("prop.set", {"path": "a/b.png"}, IN_APP_STEPS["prop.set"][0],
                                                            base=Path(d)))
            # check_steps by default: a writer is refused (with its line) even when its path is an input
            chk, steps = lite.Problems(), lite.parse_steps(f"layer.quickExportAsPng path={pic}\n"
                                                            "brush.presets.save name=Soft\n", lite.Problems())
            lite.check_steps(steps, {k: WRITERS.get(k) or IN_APP_STEPS[k][0] for k in
                                     ("layer.quickExportAsPng", "brush.presets.save")}, chk, inputs=[pic])
            self.assertEqual(chk.items, ['line 1: leave out "layer.quickExportAsPng": it writes files (its name says '
                                         '"quickExportAsPng"); only OUT is saved, and no other file is changed'])

    def test_wav_levels_stream_and_match_the_old_numbers(self):
        import math
        import struct
        import tempfile
        import wave
        with tempfile.TemporaryDirectory() as d:
            for width, ch in ((2, 2), (3, 1), (4, 2), (2, 1)):
                path = Path(d) / f"t{width}{ch}.wav"
                full = 2 ** (8 * width - 1) - 1
                frames = bytearray()
                for i in range(12345):  # a swelling 440 Hz tone, not a whole number of slices
                    v = int(full * (i / 12345) * math.sin(i * 2 * math.pi * 440 / 8000))
                    frames += v.to_bytes(width, "little", signed=True) * ch
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(ch)
                    w.setsampwidth(width)
                    w.setframerate(8000)
                    w.writeframes(bytes(frames))
                for windows in (0, 7, 40000):
                    self.assertEqual(lite.wav_levels(path, windows), old_wav_levels(path, windows), (width, ch, windows))
                # read in blocks (a 10-minute WAV once took 577 MB as one list); small blocks cross slice edges
                asked, real, want = [], wave.Wave_read.readframes, old_wav_levels(path, 7)
                with mock.patch.object(lite, "WAV_BLOCK", 1000), \
                        mock.patch.object(wave.Wave_read, "readframes", lambda f, n: asked.append(n) or real(f, n)):
                    self.assertEqual(lite.wav_levels(path, 7), want)
                self.assertLessEqual(max(asked), 1000)
            silent = Path(d) / "silent.wav"
            with wave.open(str(silent), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                w.writeframes(struct.pack("<4h", 0, 0, 0, 0))
            self.assertEqual(lite.wav_levels(silent, 3), old_wav_levels(silent, 3))

    def test_plan_and_out_never_reads_an_old_output_as_the_plan(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            old_out, typo = Path(d) / "out.md", Path(d) / "cv-typo.txt"
            old_out.write_text("the last output, remade with --replace")
            # the plan's name is mistyped: leave the order alone so the tool says "no such file"
            self.assertEqual(lite.plan_and_out([str(old_out), str(typo)], plan_first=False), [str(old_out), str(typo)])
            self.assertEqual(lite.plan_and_out([str(typo), str(old_out)], plan_first=True), [str(typo), str(old_out)])
            # a real plan file given second still moves first (an .md OUT opposite a .txt plan)
            plan, new_md = Path(d) / "plan.txt", Path(d) / "new.md"
            plan.write_text("title Hi\n")
            self.assertEqual(lite.plan_and_out([str(plan), str(new_md)], plan_first=False), [str(new_md), str(plan)])
            # a folder OUT (no ending) opposite plan words: either order
            for out in ("~/texout", d):
                self.assertEqual(lite.plan_and_out([out, "mesh cube size=2"], True), ["mesh cube size=2", out])
                self.assertEqual(lite.plan_and_out(["mesh cube size=2", out], True), ["mesh cube size=2", out])
                self.assertEqual(lite.plan_and_out(["mesh cube size=2", out], False), [out, "mesh cube size=2"])
                self.assertEqual(lite.plan_and_out([out, "a\nb"], True), ["a\nb", out])

    @NOT_WINDOWS

    def test_home_through_a_symlink_is_still_home(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            real, link = Path(d) / "real-home", Path(d) / "home-link"
            real.mkdir()
            link.symlink_to(real)
            (real / "pic.png").write_bytes(b"x")
            code = ("import sys, lite\nfrom pathlib import Path\n"
                    "tmp = {Path('/tmp'), Path('/tmp').resolve()}\n"
                    "lite.ROOTS = tuple(r for r in lite.ROOTS if r not in tmp)  # as if home were not under /tmp\n"
                    "print(lite.resolve(sys.argv[1], Path.cwd(), 'picture'))\n"
                    "print(lite.out_path(sys.argv[2], []))\n")
            r = self.run_py(code, link / "pic.png", link / "out.png", env={**os.environ, "HOME": str(link)})
            self.assertEqual(r.stdout.split(), [str(real / "pic.png"), str(real / "out.png")], r.stdout + r.stderr)

    def test_number_like_text_keeps_its_spelling(self):
        import json
        opts, rest = lite.settings(" protect password=1.50 pin=007 big=1e3 zero=-0 n=NaN inf=Infinity size=2.5 on=true")
        self.assertEqual(rest.strip(), "protect")
        # still numbers (a raw app step sends 2.5, a tool's isinstance check passes), spelt as written
        self.assertEqual(opts, {"password": 1.5, "pin": "007", "big": 1000.0, "zero": 0, "n": "NaN",
                                "inf": "Infinity", "size": 2.5, "on": True})
        for k in ("password", "big", "zero", "size"):
            self.assertIsInstance(opts[k], (int, float), k)
        self.assertEqual([str(opts[k]) for k in ("password", "big", "zero", "size")], ["1.50", "1e3", "-0", "2.5"])
        self.assertEqual(f"{opts['password']} / {opts['password']:.1f}", "1.50 / 1.5")
        self.assertEqual(json.dumps({"radius": opts["password"], "z": opts["zero"]}), '{"radius": 1.5, "z": 0}')
        self.assertIs(type(opts["password"] + 1), float)
        opts, _ = lite.settings(" caption text=true price=9.90 none=null")
        self.assertEqual([lite.raw_value(opts, k) for k in ("text", "price", "none", "missing")],
                         ["true", "9.90", "null", None])
        self.assertEqual((opts["text"], opts["none"]), (True, None))  # flags still read as JSON
        self.assertEqual(lite.raw_value(dict(opts), "price"), "9.90")  # a plain copy keeps a number's spelling
        self.assertEqual(lite.raw_value({"a": True, "b": 2.5, "c": "x"}, "a"), "true")
        chk = lite.Problems()
        self.assertEqual(chk.number(opts, "price", "line 1"), 9.9)
        self.assertEqual(chk.number({"n": "007"}, "n", "line 1"), 7)
        self.assertEqual(chk.number({"n": "1e3"}, "n", "line 1"), 1000.0)
        self.assertEqual(chk.number(lite.settings(" x r=2.50")[0], "r", "line 1", low=0.1, high=1000), 2.5)
        self.assertEqual(chk.items, [])
        for bad in ("NaN", "Infinity", "-Infinity", "1e999", float("nan"), float("inf"), "abc"):
            chk = lite.Problems()
            self.assertEqual(chk.number({"n": bad}, "n", "line 1", default=3), 3, bad)
            self.assertEqual(len(chk.items), 1, bad)
        self.assertEqual(lite.settings(" x n=NaN big=1e999")[0], {"n": "NaN", "big": "1e999"})

    @NOT_WINDOWS

    def test_install_never_replaces_a_command_it_did_not_make(self):
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            cmd = Path(home) / ".local" / "bin" / "photocraft-lite"
            cmd.parent.mkdir(parents=True)
            cmd.write_text("#!/bin/sh\necho the user's own tool\n")
            env = {**os.environ, "HOME": home}
            run = lambda *a: subprocess.run(["bash", str(ROOT / "install.sh"), "--skip-app", "--claude", *a,  # noqa: E731
                                             "photocraft-lite"], env=env, capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"skip {cmd}: something else is there", r.stderr)
            self.assertFalse(cmd.is_symlink())
            self.assertIn("the user's own tool", cmd.read_text())
            ours = ROOT / "photocraft-lite" / "scripts" / "pc.py"
            r = run("--force")
            self.assertEqual(Path(os.readlink(cmd)), ours)
            r = run()  # our own link is refreshed quietly
            self.assertNotIn("skip", r.stderr)
            self.assertEqual(Path(os.readlink(cmd)), ours)
            cmd.unlink()
            cmd.symlink_to("/old/clone/photocraft-lite/scripts/pc.py")  # a link from an older clone is ours too
            run()
            self.assertEqual(Path(os.readlink(cmd)), ours)

    def test_mcp_times_out_while_the_app_keeps_logging(self):
        """The deadline is checked on every pass: a hung app whose log lines are always waiting in the queue
        (so queue.get never times out) still has its call stopped after `timeout` seconds."""
        import subprocess
        import time
        code = ("import collections, queue, lite\n"
                "class Busy(queue.Queue):  # a log line is always there\n"
                "    def get(self, block=True, timeout=None):\n"
                "        return 'still loading...'\n"
                "class Proc:\n"
                "    def kill(self): print('killed')\n"
                "m = lite.Mcp.__new__(lite.Mcp)\n"
                "m.app, m.timeout, m.n, m.eof, m.proc, m.lines = None, 1, 0, False, Proc(), Busy()\n"
                "m.noise, m.send = collections.deque(maxlen=50), lambda msg: None\n"
                "m.tool('flood', {})\n")
        t0 = time.monotonic()
        try:
            r = self.run_py(code, timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("Mcp.rpc never timed out while the app kept writing log lines")
        self.assertLess(time.monotonic() - t0, 15)
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]), (1, "killed"), r.stdout + r.stderr)
        self.assertIn("error: tools/call flood got no answer in 1 s", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_spelt_numbers_copy_and_pickle_and_huge_ones_are_shown_as_written(self):
        import copy
        import pickle
        n, i = lite.value("2.50"), lite.value("-0")
        for x, kind, spelt in ((n, lite.Num, "2.50"), (i, lite.Int, "-0")):
            for got in (copy.copy(x), copy.deepcopy(x), *(pickle.loads(pickle.dumps(x, proto)) for proto in range(6))):
                self.assertIs(type(got), kind)
                self.assertEqual((str(got), got), (spelt, x))
        self.assertEqual(copy.deepcopy(lite.settings(" x r=2.50")[0])["r"].raw, "2.50")
        chk = lite.Problems()
        for bad in ("1e400", "-1e400"):
            self.assertIsNone(chk.number({"n": bad}, "n", "line 1"))
        self.assertEqual(chk.items, ['line 1: n must be a number, not "1e400"',
                                     'line 1: n must be a number, not "-1e400"'])

    def test_step_files_on_the_apps_real_command_lists(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f, folder = Path(d) / "logo.png", Path(d) / "Videos"
            f.write_bytes(b"x")
            folder.mkdir()
            fill = {"{file}": str(f), "{dir}": str(folder)}
            for app, ident, params, expect, doc in REAL_STEPS:
                p = {k: fill.get(v, v) if isinstance(v, str) else v for k, v in params.items()}
                got = lite.step_files(ident, p, doc, base=Path(d))
                if expect == "refuse":
                    self.assertIsNotNone(got.writes, f"{app} {ident} {params}")
                else:
                    self.assertIsNone(got.writes, f"{app} {ident} {params}")
                    named = [Path(fill[v]).resolve() for k, v in sorted(params.items())
                             if isinstance(v, str) and v in fill]
                    self.assertEqual(got.reads, named, f"{app} {ident} {params}")
            # a bare name: what the step would make, called a folder when it is one
            self.assertEqual(lite.step_writes("tool.store", {"dir": "newthing"}, "{dir}", base=Path(d)),
                             "dir=newthing names a folder the step writes into")
            self.assertEqual(lite.step_writes("tool.store", {"path": "mypreset"}, "{path}", base=Path(d)),
                             "path=mypreset names a file that doesn't exist yet, so the step would write it")
            # where a step saves or puts its results, existing or not
            self.assertEqual(lite.step_writes("track.save_preset", {"path": "mypreset"}, None, base=Path(d)),
                             "path=mypreset names a file that doesn't exist yet, so the step would write it")
            self.assertEqual(lite.step_writes("anim.savePreset", {"path": str(f)}, "{path (.ecpreset), name?}"),
                             f"path={f} names a file the step writes over")
            self.assertEqual(lite.step_writes("merge.hdr", {"previewPath": str(f)}, "{ids?, previewPath?}"),
                             f"previewPath={f} names a file the step writes over")
            self.assertEqual(lite.step_writes("contentFill.generate", {"outputDir": "fill"}, "{layer?, outputDir?}",
                                              base=Path(d)), "outputDir=fill names a folder the step writes into")
            # a writer by its name that writes into an existing folder names it
            self.assertEqual(lite.step_writes("file.autosave", {"dir": str(folder)}, "{dir, session?}"),
                             f'dir={folder} names a folder the step writes into (its name says "autosave")')
            # lowercase compounds read as their camelCase
            for ident in ("file.autosave", "file.autoSave", "file.saveas", "file.savecopy"):
                self.assertIsNotNone(lite.step_writes(ident, {}, "{path?}"), ident)
            self.assertEqual(lite._words("autosave"), ["auto", "save"])
            self.assertIsNone(lite.step_writes("pref.autosave", {"on": True}, "{on?}"))

    @NOT_WINDOWS

    def test_every_tool_compares_paths_with_a_symlinked_home(self):
        """lite.in_sandbox (which fc.py uses too) knows home in its real place; no tool compares a resolved path
        with the unresolved Path.home() any more."""
        import os
        import tempfile
        bad = re.compile(r'\(Path\.home\(\), Path\("/tmp"\)\)|is_relative_to\((?:HOME|Path\.home\(\))\)|'
                         r'(?:HOME|Path\.home\(\)) in \w|ROOTS = \((?:HOME|Path\.home\(\)), Path\("/tmp"\)\)')
        for tool in sorted(ROOT.glob("*-lite/scripts/*.py")):
            if tool.name != "lite.py":
                for n, line in enumerate(tool.read_text().splitlines(), 1):
                    self.assertIsNone(bad.search(line), f"{tool.relative_to(ROOT)}:{n}: {line.strip()}")
        with tempfile.TemporaryDirectory() as d:
            real, link = Path(d) / "real-home", Path(d) / "home-link"
            real.mkdir()
            link.symlink_to(real)
            (real / "pic.png").write_bytes(b"x")
            not_tmp = ("from pathlib import Path\n"
                       "tmp = {Path('/tmp'), Path('/tmp').resolve()}\n")
            code = ("import sys, lite\n" + not_tmp +
                    "lite.ROOTS = tuple(r for r in lite.ROOTS if r not in tmp)  # as if home were not under /tmp\n"
                    "print(lite.in_sandbox(sys.argv[1]), lite.in_sandbox(sys.argv[1], home_only=True),\n"
                    "      lite.in_sandbox('/tmp/x', home_only=True), lite.in_sandbox('/etc/passwd'))\n")
            r = self.run_py(code, link / "pic.png", env={**os.environ, "HOME": str(link)})
            self.assertEqual(r.stdout.split(), ["True", "True", "False", "False"], r.stdout + r.stderr)
            fc = ("import sys; sys.path.insert(0, sys.argv[2])\nimport fc\n" + not_tmp +
                  "fc.lite.ROOTS = tuple(r for r in fc.lite.ROOTS if r not in tmp)\n"
                  "print(fc.resolve(sys.argv[1], Path.cwd(), 'clip'))\n")
            r = self.run_py(fc, link / "pic.png", ROOT / "filmcraft-lite" / "scripts",  # the Flatpak's limit
                            env={**os.environ, "HOME": str(link), "FILMCRAFT_LITE_INSTALL": "flatpak"})
            self.assertEqual(r.stdout.split(), [str(real / "pic.png")], r.stdout + r.stderr)

    @NOT_WINDOWS

    def test_install_never_links_inside_a_folder_and_leaves_the_clone_clean(self):
        import os
        import subprocess
        import tempfile
        tools = [ROOT / name / "scripts" / script for name, _, script in
                 (ln.split(":") for ln in re.search(r'all_skills="([^"]+)"', (ROOT / "install.sh").read_text())
                  .group(1).splitlines())]
        for t in tools:  # executable in the clone, so git records 100755 and install's chmod changes nothing
            self.assertTrue(os.access(t, os.X_OK), f"{t.relative_to(ROOT)} is not executable: chmod 755 it")
        modes = {t: t.stat().st_mode for t in tools}
        with tempfile.TemporaryDirectory() as home:
            cmd = Path(home) / ".local" / "bin" / "photocraft-lite"
            (cmd / "notes").mkdir(parents=True)  # a folder of the user's where the command goes
            env = {**os.environ, "HOME": home}
            run = lambda *a: subprocess.run(["bash", str(ROOT / "install.sh"), "--skip-app", "--claude", *a,  # noqa: E731
                                             "photocraft-lite"], env=env, capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"skip {cmd}: something else is there", r.stderr)
            self.assertNotIn("command:", r.stdout)
            self.assertTrue(cmd.is_dir() and not cmd.is_symlink() and (cmd / "notes").is_dir())
            r = run("--force")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"command: {cmd}", r.stdout)
            self.assertTrue(cmd.is_symlink())
            self.assertEqual(Path(os.readlink(cmd)), ROOT / "photocraft-lite" / "scripts" / "pc.py")
        self.assertEqual({t: t.stat().st_mode for t in tools}, modes)


    @NOT_WINDOWS


    def test_install_runs_with_the_bash_and_ln_macos_ships(self):
        """macOS's /bin/bash 3.2 has no mapfile and BSD ln no -T: install.sh stopped at the first and
        linked no command with the second (the 2026-12-03 review)."""
        import os
        import subprocess
        import tempfile
        code = [ln for ln in (ROOT / "install.sh").read_text().splitlines() if not ln.lstrip().startswith("#")]
        self.assertFalse([ln for ln in code if "mapfile" in ln or "readarray" in ln])
        with tempfile.TemporaryDirectory() as home:
            fake = Path(home) / "fakebin"
            fake.mkdir()
            (fake / "ln").write_text(f"#!{sys.executable}\nimport os, sys\n"  # BSD ln: no -T, no --long options
                                     "bad = [a for a in sys.argv[1:] if a.startswith('--') or a.startswith('-') and 'T' in a]\n"
                                     "sys.exit(f'ln: illegal option {bad}') if bad else os.execv('/usr/bin/ln', sys.argv)\n")
            (fake / "ln").chmod(0o755)
            env = {**os.environ, "HOME": home, "PATH": f"{fake}:{os.environ['PATH']}"}
            r = subprocess.run(["bash", str(ROOT / "install.sh"), "--skip-app", "--claude"], env=env,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("could not link", r.stderr)
            names = re.findall(r"^([\w-]+):", re.search(r'all_skills="([^"]+)"', (ROOT / "install.sh").read_text())
                               .group(1), re.M)
            self.assertEqual(len(names), 17)
            for name in names:  # every skill when none is named, each command linked
                self.assertTrue((Path(home) / ".local" / "bin" / name).is_symlink(), name)

    @NOT_WINDOWS

    def test_install_adds_the_flatpak_only_for_a_missing_app(self):
        """An app found any way with its CLI is left alone; one found without its CLI, or a wrong
        PHOTOCRAFT_LITE_CLI, is said and skipped: never counted as installed (the tools then failed and
        sent the user back to install.sh) nor quietly installed again (the 2026-12-03 review)."""
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            home = Path(home)
            fake, calls = home / "fakebin", home / "flatpak.calls"
            fake.mkdir()
            (fake / "flatpak").write_text(f"#!{sys.executable}\nimport sys\n"
                                          f"open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                                          "sys.exit(1 if sys.argv[1:2] == ['info'] else 0)\n")
            (fake / "flatpak").chmod(0o755)
            env = {k: v for k, v in os.environ.items() if not k.endswith("_LITE_INSTALL") and "_LITE_" not in k}
            env.update(HOME=str(home), PATH=f"{fake}:/usr/bin:/bin")

            def run(**extra):
                calls.write_text("")
                r = subprocess.run(["bash", str(ROOT / "install.sh"), "--claude", "photocraft-lite"],
                                   env={**env, **extra}, capture_output=True, text=True)
                return r, [c for c in calls.read_text().splitlines() if c.startswith(("install", "remote-add"))]

            def program(path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("#!/bin/sh\necho photocraft-cli 0.23.1\n")
                path.chmod(0o755)
                return path

            img = program(home / "Applications" / "PhotoCraft.AppImage")  # renamed: no version, any case
            r, added = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"photocraft is installed ({img}); not adding the Flatpak", r.stdout)
            self.assertEqual(added, [])
            img.unlink()
            gui = program(home / "x" / "photocraft")  # the window only: no photocraft-cli beside it
            r, added = run(PHOTOCRAFT_LITE_GUI=str(gui))
            self.assertEqual((r.returncode, added), (0, []), r.stderr)
            self.assertIn("skip photocraft: found PhotoCraft at", r.stderr)
            self.assertIn("PHOTOCRAFT_LITE_INSTALL=flatpak ./install.sh photocraft-lite", r.stderr)
            self.assertNotIn("is installed", r.stdout)
            r, added = run(PHOTOCRAFT_LITE_CLI="/typo")
            self.assertEqual((r.returncode, added), (0, []), r.stderr)
            self.assertIn("skip photocraft: PHOTOCRAFT_LITE_CLI=/typo: no such program", r.stderr)
            r, added = run()  # nothing: the Flatpak
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([c.split()[0] for c in added], ["remote-add", "install"])
            r, added = run(PHOTOCRAFT_LITE_INSTALL="flatpak", PHOTOCRAFT_LITE_GUI=str(gui))  # the way no_cli names
            self.assertEqual([c.split()[0] for c in added], ["remote-add", "install"])
            import shutil
            bare = home / "bare"  # no flatpak (macOS): said, and the rest of the install goes on
            bare.mkdir()
            for tool in ("bash", "dirname", "grep", "sed", "cut", "tr", "awk", "readlink", "rm", "mkdir", "ln",
                         "tar", "chmod", "cat"):
                (bare / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
            (bare / "python3").symlink_to(sys.executable)
            env["PATH"] = str(bare)
            r, added = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("skip photocraft: it isn't installed, and flatpak isn't here", r.stderr)
            self.assertTrue((home / ".local" / "bin" / "photocraft-lite").is_symlink())

if __name__ == "__main__":
    unittest.main()
