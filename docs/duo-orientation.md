# Rejig orientation, with iPhone Duo notes

_Branch `duo` of notasausage/rejig, at `a0b6a97`. Read-only review on 11 Dec 2026. No code changed._

## Summary

- **Rejig is a thin Mac wrapper around another project's engine.** The repo holds a 600-line Swift window (`Sources/main.swift`), an MCP server for AI clients (`rejig_mcp/`), and **8 patch files** applied to [ios-homescreen](https://github.com/YakupEmreYerli/ios-homescreen) (pinned at `97649547`). Reading, writing, the layout model, *and the editor UI you see in the window* all live in ios-homescreen, which runs as a Python process and serves a Preact web page into a WKWebView.
- **The whole stack assumes one 4-column × 6-row grid, a 4-slot dock and a 390 × 844 pt screen.** Those numbers are hardcoded in at least 8 places across Python, JS and the patches. Nothing reads the grid from the phone.
- **The biggest Duo unknown is the data, not the UI.** We don't yet know whether iOS keeps one Home Screen layout for both displays or two, or what `getIconState` returns on an iPhone Duo. Rejig's write path sends exactly `{buttonBar, iconLists, ignored}`. If the Duo keeps a second layout under other keys, a write could disturb it. So **step one is a read-only probe on a real Duo**, before any UI work.
- **Recommendation:** treat Duo support as three stages: (1) probe and guard writes, (2) make the grid dimensions come from the device instead of constants, (3) render the Duo's displays in the editor. Keep the general UI overhaul on its own branch, as you planned. It mostly means changing the *upstream* editor, which matters for how you maintain it (see "Open questions").

---

## 1. What Rejig does (from the README, verified against the code)

It reads the real iPhone Home Screen (pages, dock, folders, existing widgets, App Library-only apps). You can rearrange it by dragging, and it shows a numbered change list before **Apply**. Every write follows the same steps: backup → write → **Readback** → roll back automatically if the readback doesn't match. It works over USB, or over Wi-Fi after a one-time USB pairing. **Demo** mode uses a pretend phone. It writes only to the iPhone the layout came from. It can't create widgets, uninstall apps, or see gaps you made on the phone.

`CONTEXT.md` defines the house vocabulary: **Layout, Change list, Approval, Apply, Readback, Backup**. Use these words in code and docs. For example, it's "Apply", not "push" or "sync".

## 2. Architecture

```
Rejig.app (Swift, Cocoa + WebKit)        ~/Library/Application Support/Rejig/.venv
 ├─ top bar: Wi-Fi / USB / Demo, pairing ──► python -m ios_homescreen editor  (patched)
 ├─ WKWebView ◄── http://127.0.0.1:<port>/?token=…  ── Starlette app + Preact UI
 ├─ writes mcp-bridge.json (port, token, pid)              │
 └─ `Rejig --approve` window (exit 0/1/2)                   ▼
                                                   pymobiledevice3 (GPL, in-process)
python -m rejig_mcp  (MCP server) ──HTTP──► editor       │  lockdown / RemotePairing tunnel
                                                          ▼
                                       iPhone SpringBoard service: getIconState / setIconState
```

| Piece | Where | What it owns |
|---|---|---|
| Mac shell | `Sources/main.swift` | Window (1380×900, min 1050×700), connection picker, Wi-Fi pairing, starting/stopping the engine, the Approve panel, `--self-test`/`--smoke-test` |
| Engine + editor | ios-homescreen, installed into the venv | `device.py` (SpringBoard I/O), `state.py` (icon-state rules, safe payload), `planner.py` (validate layout → plan), `model.py` (JSON view, change list), `workflow.py` (backup/write/readback/rollback), `ui/static/js/*` (the editor) |
| Rejig's engine changes | `patches/*.patch` | Wi-Fi reconnect, device identity, offloaded apps, MCP hooks, gap pins, written pins, widget ids, gaps notice |
| MCP companion | `rejig_mcp/` | `server.py` (tools: read_layout, list_apps, get_app_icons, edit/preview_draft, apply_plan, restore, optimize_draft…), `draft.py`, `optimize.py`, `plans.py` |
| Tests | `tests/` | Unit tests for the patches and the MCP server, run against a real Demo editor |

**One thing to know before working on it:** `scripts/install.sh` force-reinstalls the pristine engine, then runs `patch` on each `.patch` in alphabetical order. **Any change to the editor or the engine has to be written as a patch file**, or contributed upstream. The patches already overlap (`written-pins.patch` alone is 1,257 lines across 14 files), so adding Duo changes this way will be fragile.

## 3. How it talks to the iPhone (verified in code)

- **Transport:** pymobiledevice3 `11.26.0`. USB uses lockdown. Wi-Fi uses a userspace RemotePairing tunnel, with no root and no Developer Mode needed.
- **Read:** SpringBoard `getIconState` with `formatVersion "2"` returns a list: `[0]` is the dock, `[1:]` are the pages. The engine also stores a `formatVersion "3"` read "for reference". Installed apps come from Installation Proxy. Icons come from `getIconPNGData`, and the wallpaper from `getHomeScreenWallpaperPNGData`.
- **Write:** raw `setIconState`, with the payload validated to be *exactly* `{buttonBar, iconLists, ignored}` (`state.validate_write_payload`). pymobiledevice3's own `set_icon_state` is forbidden. Gap pins add `listUniqueIdentifiers` + `listMetadata.fixedLocations` with `fixedLocationsGridColumns: 4, fixedLocationsGridRows: 6`.
- **Device identity:** `ProductType` → marketing name, through a hand-kept table in `device.py` that ends at `iPhone18,4`. **The iPhone Duo is `iPhone19,4`** (verified in [pymobiledevice3's device table](https://github.com/doronz88/pymobiledevice3/blob/master/pymobiledevice3/irecv_devices.py)). ios-homescreen would show it as the raw identifier over Wi-Fi.
- **Unused but promising:** pymobiledevice3 already wraps SpringBoard `getHomeScreenIconMetrics` and `getInterfaceOrientation`. Neither is called today. *Assumption:* the metrics answer includes the icon grid's columns, rows and dock count. That would let the grid come from the device. **Needs checking on a Duo.**

## 4. How the layout is modeled

| Concept | Model | Source |
|---|---|---|
| Page | Ordered list of items, no cell positions. 24 cells (`PAGE_CELLS`), flowed row by row | `state.py`, `layout.js` |
| Grid | 4 cols × 6 rows | `layout.js COLS/ROWS`, `pinned-gaps.patch GRID_COLUMNS/ROWS` |
| Dock | ≤ 4 items, no widgets | `DOCK_SLOTS` in `state.py`, `layout.js` |
| Folder | Pages of 3×3 = 9 | `FOLDER_COLS/ROWS` |
| Widgets | small 2×2, medium 4×2, large 4×4, extraLarge 4×4 (cells 4/8/16/16) | `WIDGET_CELLS`, `WIDGET_SPAN`, `WIDGET_SHAPES` |
| Gaps | Not readable from iOS. Rejig remembers gaps *it* placed (pins: item id → cell 0–23) per iPhone and re-sends them on every write | `pinned-gaps`, `written-pins` patches |
| Screen | 390 × 844 pt, icon 62, pitch 87.5 × 96, dock top 726 | `layout.js` |

## 5. Build, run, test

Needs Apple silicon, macOS 15+, Xcode CLT, and Homebrew `python@3.13`.

```bash
bash scripts/install.sh               # venv + hash-locked deps + patched engine + build + install
open ~/Applications/Rejig.app         # choose Demo to try it without a phone
build/Rejig.app/Contents/MacOS/Rejig --self-test
build/Rejig.app/Contents/MacOS/Rejig --smoke-test     # drives the real window on Demo
"$HOME/Library/Application Support/Rejig/.venv/bin/python3" -m unittest discover -s tests -v
```

`scripts/build.sh` alone rebuilds just the Swift app. The engine and patches only change through `install.sh`.

**What the docs ask of contributors, in effect:** test on Demo first. Every write needs a backup and a readback. Never write to a different phone. The README says which devices were tested (an iPhone 16 Pro on iOS 27.0.1 and an iPhone 15 Pro on iOS 26.7.1) and is honest about what wasn't checked. Keep that standard for the Duo, and add it to "Tested on" only after real-device checks.

---

## 6. iPhone Duo support

### 6.1 What we know about the Duo

| Fact | Status | Source |
|---|---|---|
| Outer display 5.4″ (5.36″), inner 7.6″ (7.58″), both Super Retina XDR | Verified | [Apple Newsroom, 9 Sep 2026](https://www.apple.com/newsroom/2026/09/apple-unveils-iphone-duo/) |
| Open, the Home Screen "shows two Home Screen pages with Today View" on the left | Verified | Apple Newsroom |
| The Dock "appear[s] on the side to maximize vertical space" | Verified | Apple Newsroom |
| The outer display is "wider and shorter than the display on other iPhone devices". Bars, status bar and Dynamic Island move to the side | Verified | [HIG: Designing for iPhone Duo](https://developer.apple.com/design/human-interface-guidelines/designing-for-iphone-duo) |
| Calculator goes from 4 columns × 5 rows to **5 columns × 4 rows** on the outer display | Verified (an app, not the Home Screen) | HIG |
| HIG recommends "an even number of columns" for grids on the inner display, so content splits cleanly at the fold | Verified (app guidance) | HIG |
| Product type `iPhone19,4`, hardware `v68ap` | Verified | pymobiledevice3 device table |
| Home Screen grid size on either display | **Unknown** | No primary source found |
| One shared layout vs separate outer and inner layouts | **Unknown.** Third-party blogs don't say | — |
| How `getIconState` and `setIconState` behave on a Duo | **Unknown** | — |

**Device probe results (11 Dec 2026, iPhone19,4, iOS 27.2.1 build 24B91034, `scripts/duo_probe.py`):**

| Reading | Closed | Open |
|---|---|---|
| `getIconState` v2 | 16 sections: dock of 4 + 15 pages, same list form Rejig already reads | **Byte-identical** to closed |
| `getIconState` v3 | Rows of 4 per page; folders and widgets appear as `false` placeholders (not cell positions) | Byte-identical |
| `getHomeScreenIconMetrics` | columns 4, rows 6, dock max 4, folder 3×3, max 15 pages (folders 15), icon 60×60, home screen 466×678 pt | Identical |
| `getInterfaceOrientation` | PORTRAIT | LANDSCAPE_HOME_TO_LEFT |

What this shows: SpringBoard exposes **one layout** with the same **4×6 grid and 4-slot dock** Rejig already assumes, whichever display is active. What it does *not* prove: that iOS keeps no other per-display arrangement that this service doesn't expose. A write round trip checked on both displays is the remaining test. *Inference:* 466×678 pt is one page's area, and the open inner display shows two such pages side by side; the outer display shows one. That page shape (ratio ≈ 0.69) is much squarer than the 390×844 frame the editor draws.

*Inference from before the probe (now partly answered):* "two pages side by side" when open suggests the inner display shows the **same page list two at a time**, which would point to one shared layout. A wider, shorter outer display could mean the outer grid isn't 4×6, maybe something like 5×4 as Calculator does. Both need checking on a device.

### 6.2 Where the code assumes one screen shape (hardcoded)

| # | Location | Hardcode | Duo impact |
|---|---|---|---|
| 1 | ios-homescreen `state.py` | `PAGE_CELLS = 24`, `DOCK_SLOTS = 4`, `WIDGET_CELLS` | Capacity checks refuse or accept the wrong amount |
| 2 | ios-homescreen `ui/static/js/layout.js` | `COLS 4, ROWS 6`, `SCREEN_W/H 390×844`, pitches, `GRID_TOP`, `DOCK_TOP`, folder geometry, `WIDGET_SPAN` | The editor draws one portrait iPhone with a bottom dock |
| 3 | `layout.js` / `phone.js` | `L.ROWS`, `cellBox({col: i % 4 …})`, "N of 24 cells used" | Same as above |
| 4 | `ops.js`, `actions.js`, `messages.js` | `PAGE_CELLS`, `DOCK_SLOTS`, copy "holds 4 items" | Wrong limits and messages |
| 5 | `patches/pinned-gaps.patch` | `GRID_COLUMNS, GRID_ROWS = 4, 6`; refuses pins not on 4×6; sends `fixedLocationsGridColumns/Rows` 4/6 | **Gap pins would be sent with the wrong grid**. This is a write-correctness risk |
| 6 | `patches/written-pins.patch` | Cell math with `COLS`, `PAGE_CELLS`, "Row r, column c" picker | Same as #5 |
| 7 | `rejig_mcp/draft.py` | `PAGE_CELLS = 24  # 6 rows of 4`, error text "4 to a row" | The AI client is told the wrong grid |
| 8 | `rejig_mcp/optimize.py` | `PAGE_CELLS = 24` | Pages are re-flowed for the wrong capacity |
| 9 | ios-homescreen `device.py` | `IPHONE_NAMES` ends at `iPhone18,4` | Duo shows as "iPhone19,4" |
| 10 | ios-homescreen `ui/demo.py` | One pretend 4×6 phone | No way to test Duo work without hardware |
| 11 | `state.validate_write_payload` | Payload must be *exactly* three keys | Fine if the Duo has one layout. If it has a second one under other keys, Rejig can't write it, and we don't know whether a write leaves it alone |

`model.describe()` already returns `limits: {dock_items, page_cells, widget_cells}` to the UI and MCP. That's the natural seam where per-device grid data could go.

### 6.3 What a dual-screen device would need

These are proposals, ordered so nothing risky happens first.

1. **Probe (read-only, needs a Duo).** A small script using pymobiledevice3 that dumps the answers to `getIconState` v2 and v3, `getHomeScreenIconMetrics`, and `getInterfaceOrientation`. Run it once **closed** and once **open**, and diff the results. This answers shared vs separate layouts and the grid sizes. No writes.
2. **Guard writes on unknown devices.** Until the probe and a backup-and-restore round trip pass on a Duo, refuse Apply and Restore for `iPhone19,4`, or ask for an explicit "experimental" acknowledgement. This matches Rejig's safety stance and is easy to remove later.
3. **A device profile instead of constants.** A single `{cols, rows, dock_slots, widget_shapes}` per display, from `getHomeScreenIconMetrics` if it's reliable, otherwise from a table keyed by product type. Pass it through `describe().limits` to the editor, the MCP drafts and pin validation. This is useful even without a Duo: it removes 8+ duplicated constants.
4. **The editor renders the profile.** The outcome depends on what the probe finds:
   - *Shared layout:* one page list, with a **"Closed / Open" preview toggle**. Open shows pages in pairs plus Today View and a side dock. The data and change list stay the same.
   - *Separate layouts:* two Layouts per phone, each with its own Change list, Backup and Readback. That means much bigger changes to the model, workflow and approval text.
5. **Demo Duo.** A pretend Duo in `ui/demo.py`, so the smoke test and MCP tests cover the new paths.
6. **Docs.** Add a Duo line to README "Tested on" and "Limits", and update `CONTEXT.md` if "Layout" stops meaning one arrangement per phone.

### 6.4 Open questions to check against primary sources or a device

1. Does `getIconState` on `iPhone19,4` return the same `[dock, pages…]` shape? Do any extra sections or keys show up, closed vs open?
2. What does `getHomeScreenIconMetrics` return on the Duo (and on a regular iPhone, as a baseline)? Does the answer change with fold state?
3. Can the outer and inner Home Screens be arranged independently on the phone itself? (Check by hand on the device first. It's cheaper than reading any code.)
4. How many slots does the side dock have, and do they differ by display?
5. Grid columns and rows on each display, and whether widget shapes change (for example, does "large" stay 4×4 on a 5-column outer grid?).
6. Is Today View part of the icon state, and should Rejig show or move it? (Today View is out of scope today on every iPhone.)
7. Do `fixedLocationsGridColumns/Rows` have to match the display's grid? Which display's grid applies if the layout is shared?
8. Does pinned pymobiledevice3 11.26.0 work with the Duo over Wi-Fi? There's an open issue about the inner display returning black screenshots ([#2208](https://github.com/doronz88/pymobiledevice3/issues/2208)). It isn't related to layout, but it shows Duo quirks exist.
9. Apple's developer article "Preparing your app for iPhone Duo" and the Apple Design Resources templates may give exact point sizes. I couldn't render them here, so they're **not checked yet**.

---

## 7. UI improvements (future scope, separate branch)

Not part of `duo`. Noted here so they don't creep into it.

- **Most of the visible UI is upstream's** Preact editor (`ui/static/*`, 2,347-line `app.css`). A redesign done as patches would be painful to maintain. Decide first: contribute upstream, vendor the editor into Rejig, or keep patching.
- The Mac chrome is basic AppKit: a picker, a few buttons, a status label above a web view, and a fixed 1380×900 window. There's room for a real toolbar, sidebar and native menus. The window has only Edit/Backups/About.
- The Approve panel is a monospaced text list. A visual before/after of the change list would be clearer and safer.
- Errors and empty states: the copy in `messages.js` is good, but scattered between upstream and patches.
- The device-profile work in 6.3 (step 3) also helps the redesign: the editor stops assuming one phone shape.

## 8. Recommended next steps

1. ~~Run the read-only probe closed and open.~~ Done 11 Dec: one layout, 4×6, dock 4 (see 6.1).
2. **Patrick:** one write round trip in Rejig on the Duo: a small Apply (swap two icons on the last page), check both displays by hand, then Restore the backup and check again. Also check on the phone whether you can arrange the outer and inner Home Screens separately at all.
3. ~~Write round trip~~ passed 11 Dec. ~~Name `iPhone19,4`, README "Tested on"~~ done.
4. ~~Device profile~~ done 11 Dec as `patches/device-profile.patch` (applied last via the new `patches/series`): reads record `icon_metrics`, `describe().limits.grid` and the MCP `read_layout` show it, and Apply/Restore refuse any grid other than 4×6 / dock 4 / 3×3 folders. The editor's geometry (`layout.js`) still uses its constants; step 5 makes it use `limits.grid`.
5. ~~Editor Duo frame~~ done 11 Dec as `patches/duo-preview.patch`, measured from Patrick's screenshots (3x): closed screen 466×678 pt (so `homeScreenWidth/Height` is the whole outer display), grid left 25.4, top 54.5, pitch 88.2×98.7, icons 60, dock column x 383–454 / y 251–514 with ~48 pt icons; open screen 951×669 pt, grids at x 71.5 and 471, dock column at x 870. Open on page 1 shows Today View left and page 1 right (page dots unchanged).
6. ~~Page pairing when open~~ answered by Patrick: it slides one page at a time. Implemented as a sliding window over [Today View, page 1, page 2, ...] starting at Today View + page 1 (his open screenshot shows Today View left of page 1). Closed and Open are drawn at the same height; the Mac app's picker gained "Demo (iPhone Duo)".
3. Add the write guard for `iPhone19,4` as the first real commit.
4. Then the device profile refactor (constants → one profile through `describe().limits`), tested on Demo, before any Duo-specific rendering.
5. Decide how to handle upstream (patch vs fork/vendor ios-homescreen) before the editor changes get large.

## Decisions, assumptions, open questions

- **Confirmed decisions:** Duo work on `duo`. General UI work on a separate branch. This doc lives in the repo as `docs/duo-orientation.md`. Patrick has an iPhone Duo for testing.
- **Verified:** everything in sections 2–5 and 6.2 (read from code). Duo hardware facts in 6.1 marked "Verified".
- **Verified on device:** one layout exposed for both displays; metrics report 4×6, dock 4, 466×678 pt.
- **Assumptions:** no hidden per-display arrangement (needs the write round trip); 466×678 is one page's area.
- **Open:** see 6.4.
