"""
UI contract checks for prototypes/musicathon_mvp_ui.html (Issues 1, 3, 4, 5, 7).

The repo has no JS test runtime / E2E harness (see AGENTS.md, tests/test_phase3_endpoints.py).
The established pattern for verifying prototype JS without a browser is literal
code-contract assertions on the prototype source text (see
test_ui_adapter_file_path_and_native_drop_contracts in
tests/test_phase3_endpoints.py:410-433). These are wiring/contract checks only —
the lowest faithful automated layer available given no JS runtime exists in this
repo. True behavioral verification (does Space actually pause audio, does the
sidebar actually scroll, etc.) is via manual desktop smoke testing, per repo
convention (docs/progress/verify-fix-loop.md).

Each assertion below is written to be specific enough that the PRE-FIX code
would FAIL it (not just generically present in the post-fix file).

Run:  .venv/bin/python tests/test_ui_contracts.py
"""

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI_PATH = REPO / "prototypes" / "musicathon_mvp_ui.html"

passed = 0
failed = 0


def report(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def extract_function(src, name):
    """Grab a `function name(...){...}` body via brace counting (best-effort)."""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    start = m.end() - 1
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[m.start():i + 1]
    return ""


def test_issue3_space_togglePlay_enter_loadPlayer():
    ui = UI_PATH.read_text(encoding="utf-8")
    keydown_m = re.search(r'document\.addEventListener\("keydown",e=>\{.*?\n\}\);', ui, re.S)
    report("global keydown listener found", bool(keydown_m))
    body = keydown_m.group(0) if keydown_m else ""
    # Reversed-from-original: Space must call togglePlay (no row/loadPlayer guard).
    space_m = re.search(r'e\.key===" "[^{]*\{([^}]*)\}', body)
    report("Space branch present", bool(space_m))
    if space_m:
        report("Space branch calls togglePlay (not loadPlayer)",
               "togglePlay()" in space_m.group(1) and "loadPlayer" not in space_m.group(1),
               space_m.group(1))
    # Enter must now do the select-row + loadPlayer behavior, guarded as before.
    enter_m = re.search(r'e\.key==="Enter"[^{]*\{([^}]*)\}', body)
    report("Enter branch present", bool(enter_m))
    if enter_m:
        cond_m = re.search(r'e\.key==="Enter"([^{]*)\{', body)
        cond = cond_m.group(1) if cond_m else ""
        report("Enter branch keeps tag!==\"BUTTON\" and curIdx>=0 guards",
               'tag!=="BUTTON"' in cond and "curIdx>=0" in cond, cond)
        report("Enter branch calls loadPlayer (not togglePlay)",
               "loadPlayer" in enter_m.group(1) and "togglePlay()" not in enter_m.group(1),
               enter_m.group(1))
    # The Space branch must come before the Enter branch (mirrors arrow-nav ordering).
    if space_m and enter_m:
        report("Space branch precedes Enter branch in listener",
               body.index('e.key===" "') < body.index('e.key==="Enter"'))


def test_issue4_queue_reorders_analysis_status_after_play():
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "getVisibleCols")
    report("getVisibleCols function found", bool(fn))
    report("getVisibleCols gates reorder on activeView===\"queue\"",
           'state.activeView==="queue"' in fn and "if(isQueue){" in fn, fn[:200])
    report("getVisibleCols locates the play column index",
           'c.id==="play"' in fn, fn[:200])
    report("getVisibleCols locates the analysisStatus column index",
           'c.id==="analysisStatus"' in fn, fn[:200])
    report("getVisibleCols splices analysisStatus to immediately after play",
           "cols.splice(" in fn and 'cols.findIndex(c=>c.id==="play")+1' in fn, fn[:400])


def test_issue5_shift_arrow_sidebar_nav():
    ui = UI_PATH.read_text(encoding="utf-8")
    keydown_m = re.search(r'document\.addEventListener\("keydown",e=>\{.*?\n\}\);', ui, re.S)
    body = keydown_m.group(0) if keydown_m else ""
    shift_m = re.search(r'e\.shiftKey&&\(e\.key==="ArrowUp"\|\|e\.key==="ArrowDown"\)', body)
    report("Shift+Arrow branch exists in keydown listener", bool(shift_m))
    report("Shift+Arrow branch dispatches setChart in Discover header tab",
           "setChart(" in body and 'state.headerTab==="discover"' in body)
    report("Shift+Arrow branch dispatches setView otherwise",
           "setView(" in body and "#sidebarNav .nav-item[data-view]" in body)
    report("Shift+Arrow branch queries chart nav items",
           '#sidebarNav [data-chart]' in body)
    # Must be positioned before the plain (non-shift) row-navigation arrow branch.
    if shift_m:
        plain_arrow_idx = body.find('if(e.key==="ArrowDown"){e.preventDefault();const n=Math.min(curIdx')
        report("Shift+Arrow branch precedes the plain row-navigation arrow branch",
               plain_arrow_idx != -1 and shift_m.start() < plain_arrow_idx)
    help_m = re.search(r'function renderHelpModal\(\)\{.*?\n\}', ui, re.S)
    help_body = help_m.group(0) if help_m else ""
    report("Help modal documents Shift + ↑ / ↓ sidebar navigation",
           "Shift + ↑ / ↓" in help_body and "Navigate sidebar items" in help_body,
           help_body[-400:] if help_body else "renderHelpModal not found")


def test_issue7_remove_from_analysis_queue_menu_item():
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "openBatchMenu")
    report("openBatchMenu function found", bool(fn))
    report("openBatchMenu gates the queue-removal button on activeView===\"queue\"",
           'state.activeView==="queue"' in fn, fn[:200])
    report("openBatchMenu's queue-removal button wired to setTrackQueue(id,false)",
           "Remove from analysis queue" in fn and "setTrackQueue('${id}',false)" in fn,
           fn[:400])


def test_queue_is_session_only_not_localstorage():
    """AMB-QUEUE resolved: Analysis Queue is a current-session working set for
    tracks just added/queued for analysis. It must not persist across app restart;
    un-analyzed tracks are discoverable by Analysis Status instead."""
    ui = UI_PATH.read_text(encoding="utf-8")
    report("queue no longer uses the legacy localStorage key",
           "lyricvibe_queue" not in ui and "QUEUE_KEY" not in ui,
           "persistent queue key still present")
    report("sessionQueueKeys in-memory set exists",
           "let sessionQueueKeys=new Set()" in ui, "missing sessionQueueKeys")
    read_fn = extract_function(ui, "readQueueList")
    save_fn = extract_function(ui, "saveQueueList")
    report("readQueueList reads in-memory sessionQueueKeys",
           bool(read_fn) and "sessionQueueKeys" in read_fn and "localStorage" not in read_fn,
           read_fn[:200] if read_fn else "missing")
    report("saveQueueList writes in-memory sessionQueueKeys",
           bool(save_fn) and "sessionQueueKeys=new Set" in save_fn and "localStorage" not in save_fn,
           save_fn[:200] if save_fn else "missing")


def test_issue1_dateAdded_maps_from_added_at():
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "derivedRowToTrack")
    report("derivedRowToTrack function found", bool(fn))
    report("derivedRowToTrack maps dateAdded from r.added_at",
           "dateAdded:fmtDate(r.added_at)" in fn, fn[:200])
    # Preserve pre-existing mappings (must not have been clobbered by this change).
    report("derivedRowToTrack still preserves file_path/filePath mapping",
           "file_path:fp,filePath:fp" in fn)
    report("fmtDate helper is defined",
           "function fmtDate(iso)" in ui)


def test_gap1_grouping_label_mapped():
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "derivedRowToTrack")
    report("derivedRowToTrack function found (gap1)", bool(fn))
    report("derivedRowToTrack maps grouping from r.grouping",
           re.search(r'grouping:r\.grouping\|\|""', fn) is not None, fn[:400])
    report("derivedRowToTrack maps label from r.label",
           re.search(r'label:r\.label\|\|""', fn) is not None, fn[:400])
    # Guard against accidentally matching unrelated identifiers like lv_block/labelSomething.
    report("grouping/label mappings are not the bare ALL_COLUMNS label-only definitions",
           "grouping:r.grouping" in fn and "label:r.label" in fn)


def test_gap2_analysis_missing_is_distinct_from_no_match():
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "derivedRowToTrack")
    report("derivedRowToTrack function found (gap2)", bool(fn))
    report("derivedRowToTrack checks reasons for the \"analysis_missing\" token",
           'reasons.includes("analysis_missing")' in fn, fn[:600])
    status_m = re.search(r'const status=([^\n]+);', fn)
    report("status expression found", bool(status_m))
    status_expr = status_m.group(1) if status_m else ""
    report("status expression branches on the analysis_missing check (not just exp/vibes)",
           bool(status_m) and re.search(r'needsReview|analysis_missing', status_expr) is not None,
           status_expr)
    report("status expression yields a distinct \"Needs Review\" value (not \"No Match Found\")",
           bool(status_m) and "Needs Review" in status_expr, status_expr)
    # A genuine no_match (no analysis_missing reason) must still fall through to "No Match Found".
    report("status expression still falls back to \"No Match Found\" for genuine no-match",
           bool(status_m) and "No Match Found" in status_expr, status_expr)
    # There must be a non-error badge CSS class backing the new status value, following the
    # existing .status-<Value-With-Dashes> convention (status-Analyzed/-Queued/-Error/...).
    report("a distinct .status-Needs-Review badge CSS class exists",
           re.search(r'\.status-Needs-Review\s*\{[^}]*\}', ui) is not None)
    needs_review_css = re.search(r'\.status-Needs-Review\s*\{([^}]*)\}', ui)
    report("the Needs-Review badge class is not the error/danger styling",
           bool(needs_review_css) and "--danger" not in needs_review_css.group(1),
           needs_review_css.group(1) if needs_review_css else "")

    # Issues 8 (HIGH-RISK #7) — wiring guard for the EXECUTABLE behavior proven in
    # tests/test_ui_explicit_analysis_status.js (which eval()s the real
    # derivedRowToTrack). The explicit-level BADGE for a matched-no-analysis track
    # must read "Unavailable", not "No Match Found". This contract originally only
    # checked the status field and missed the explicitLevel field entirely; these
    # guards ensure the decision is delegated to a dedicated helper so a revert
    # that re-bakes the old "Not Analyzed"->"No Match Found" mapping is caught.
    report("explicitLevelDisplay helper is defined",
           bool(extract_function(ui, "explicitLevelDisplay")), "no explicitLevelDisplay helper")
    report("derivedRowToTrack delegates the explicit level to explicitLevelDisplay",
           "explicitLevelDisplay(exp,needsReview)" in fn, fn[:200])
    report("EXPLICIT_LEVELS exposes the new \"Unavailable\" level",
           re.search(r'EXPLICIT_LEVELS=\[[^\]]*"Unavailable"', ui) is not None, "no Unavailable in EXPLICIT_LEVELS")
    report("an .explicit-Unavailable badge CSS class exists",
           re.search(r'\.explicit-Unavailable\s*\{[^}]*\}', ui) is not None)


def test_gap3_keyboard_shortcuts_settings_and_tabs():
    """TG-UI-1 (I3-02): Cmd/Ctrl+, opens Settings; Cmd+1 / Cmd+2 switch Library↔
    Discover. The shortcuts are wired in the global keydown listener and
    documented in the How-to Guide. Assert the wiring (not just string presence)
    so a regression that drops a branch or re-points it fails."""
    ui = UI_PATH.read_text(encoding="utf-8")
    keydown_m = re.search(r'document\.addEventListener\("keydown",e=>\{.*?\n\}\);', ui, re.S)
    body = keydown_m.group(0) if keydown_m else ""
    report("global keydown listener found (gap3)", bool(keydown_m))

    # Cmd/Ctrl+, → openModal('settings'). Must accept BOTH meta and ctrl so it
    # works on macOS (Cmd) and Windows/Linux (Ctrl).
    comma_m = re.search(r'if\(\(e\.metaKey\|\|e\.ctrlKey\)&&e\.key===","\)\{([^}]*)\}', body)
    report("Cmd/Ctrl+, branch present", bool(comma_m), body[:200])
    report("Cmd/Ctrl+, accepts both metaKey and ctrlKey",
           bool(comma_m) and "e.metaKey||e.ctrlKey" in comma_m.group(0))
    report("Cmd/Ctrl+, opens the Settings modal",
           bool(comma_m) and "openModal('settings')" in comma_m.group(1),
           comma_m.group(1) if comma_m else "")

    # Cmd+1 → Library, Cmd+2 → Discover. These are Cmd-only (no Ctrl fallback)
    # and suppressed while a modal is open via the !state.openModal guard.
    one_m = re.search(r'if\(e\.metaKey&&!state\.openModal&&e\.key==="1"\)\{([^}]*)\}', body)
    two_m = re.search(r'if\(e\.metaKey&&!state\.openModal&&e\.key==="2"\)\{([^}]*)\}', body)
    report("Cmd+1 branch present", bool(one_m), body[:300])
    report("Cmd+1 branch is suppressed while a modal is open",
           bool(one_m) and "!state.openModal" in one_m.group(0))
    report("Cmd+1 switches to Library",
           bool(one_m) and "switchTab('library')" in one_m.group(1),
           one_m.group(1) if one_m else "")
    report("Cmd+2 branch present", bool(two_m), body[:300])
    report("Cmd+2 branch is suppressed while a modal is open",
           bool(two_m) and "!state.openModal" in two_m.group(0))
    report("Cmd+2 switches to Discover",
           bool(two_m) and "switchTab('discover')" in two_m.group(1),
           two_m.group(1) if two_m else "")

    # Ordering: settings/tab shortcuts must sit ABOVE the row-navigation /
    # space/enter branches so they win even when a row is selected. The plain
    # row-nav arrow branch is a stable anchor near the bottom of the listener.
    arrow_anchor = body.find('if(e.key==="ArrowDown"){e.preventDefault();const n=Math.min(curIdx')
    shortcut_anchors = ('e.key===","', 'e.key==="1"', 'e.key==="2"')
    report("shortcut branches precede the row-navigation arrow branch",
           arrow_anchor != -1
           and all(body.find(p) != -1 and body.find(p) < arrow_anchor for p in shortcut_anchors),
           "")

    # The How-to Guide documents all three shortcuts (discoverable contract).
    report("How-to documents Cmd/Ctrl+, → Open Settings",
           "Cmd/Ctrl + ," in ui and "Open Settings" in ui)
    report("How-to documents Cmd+1 → Switch to Library",
           "Cmd + 1" in ui and "Switch to Library" in ui)
    report("How-to documents Cmd+2 → Switch to Discover",
           "Cmd + 2" in ui and "Switch to Discover" in ui)


def test_gap4_derivedrow_maps_dj_metadata():
    """TG-UI-2 (I2-13/23): derivedRowToTrack must surface the file's own
    bpm/key/year (read locally by the backend) onto the UI track shape, so DJ
    metadata carried on the DB row is not silently dropped at the adapter."""
    ui = UI_PATH.read_text(encoding="utf-8")
    fn = extract_function(ui, "derivedRowToTrack")
    report("derivedRowToTrack function found (gap4)", bool(fn))

    # Each mapping reads the DB row field and falls back to "" when absent (the
    # backend leaves bpm/key as None → UI renders "—").
    report("derivedRowToTrack maps bpm from r.bpm",
           re.search(r'bpm:r\.bpm\|\|""', fn) is not None, fn[:600])
    report("derivedRowToTrack maps key from r.key",
           re.search(r'key:r\.key\|\|""', fn) is not None, fn[:600])
    report("derivedRowToTrack maps year from r.year",
           re.search(r'year:r\.year\|\|""', fn) is not None, fn[:600])

    # Guard: the RETURNED track literal (passed to applyVibeOverride) actually
    # carries these three keys — not just references in a comment/unrelated expr.
    ret_m = re.search(r'return\s+applyVibeOverride\(\{([\s\S]*?)\n\s*\}\);', fn)
    report("derivedRowToTrack returns an applyVibeOverride({...}) literal",
           bool(ret_m))
    ret = ret_m.group(1) if ret_m else fn
    report("bpm/key/year keys present in the returned track literal",
           re.search(r'\bbpm:r\.bpm', ret) is not None
           and re.search(r'\bkey:r\.key', ret) is not None
           and re.search(r'\byear:r\.year', ret) is not None, ret[:600])


def test_amb_player_global_not_per_tab():
    """AMB-PLAYER (resolved 2026-06-18): player state is GLOBAL across Library↔
    Discover — a track loaded in the player keeps playing when the user switches
    tabs. Per-tab stashing covers only selection/view/sort state, NEVER the
    player keys (playerTrackId/isPlaying/playProgress/waveformData). Protects
    the resolved decision against an accidental per-tab regression."""
    ui = UI_PATH.read_text(encoding="utf-8")
    m = re.search(r'const\s+PER_TAB_KEYS\s*=\s*\[([^\]]*)\]', ui)
    report("PER_TAB_KEYS array literal found", bool(m))
    keys = m.group(1) if m else ""
    for pk in ("playerTrackId", "isPlaying", "playProgress", "waveformData"):
        # Match the key as a whole quoted token in the array, not as a substring
        # of another identifier (e.g. selectedTrackId vs playerTrackId).
        report(f"PER_TAB_KEYS excludes player key {pk}",
               re.search(r'"' + re.escape(pk) + r'"', keys) is None, keys)

    # snapshotTab/restoreTab iterate ONLY PER_TAB_KEYS — so anything outside that
    # array (the player) is never stashed or restored on a tab switch.
    snap = extract_function(ui, "snapshotTab")
    rest = extract_function(ui, "restoreTab")
    report("snapshotTab/restoreTab iterate PER_TAB_KEYS only",
           bool(snap) and bool(rest)
           and "PER_TAB_KEYS.forEach" in snap and "PER_TAB_KEYS.forEach" in rest,
           (snap or "")[:160])

    # The global-player intent is documented at the definition (regression
    # sentinel: dropping the comment would signal the contract was abandoned).
    report("global-player intent documented near PER_TAB_KEYS",
           "PLAYER is global" in ui)

    # switchTab restores the per-tab view stash WITHOUT clobbering the player.
    # The per-tab anti-pattern would null playerTrackId/isPlaying inside
    # switchTab; the global contract forbids that.
    sw = extract_function(ui, "switchTab")
    report("switchTab function found", bool(sw))
    if sw:
        report("switchTab restores the stashed view without touching the player",
               "restoreTab(" in sw
               and "state.playerTrackId=null" not in sw
               and "state.isPlaying=false" not in sw, sw[:300])


def test_a2_custom_vibes_persist_via_api():
    ui = UI_PATH.read_text(encoding="utf-8")
    load_fn = extract_function(ui, "loadCustomVibes")
    save_fn = extract_function(ui, "saveCustomVibes")
    report("loadCustomVibes found", bool(load_fn))
    report("saveCustomVibes found", bool(save_fn))
    # (a) persistence flows through /api/vibes via fetch — no longer localStorage-only
    report("loadCustomVibes fetches /api/vibes",
           "fetch" in load_fn and "/api/vibes" in load_fn, load_fn[:200])
    report("saveCustomVibes fetches /api/vibes",
           "fetch" in save_fn and "/api/vibes" in save_fn, save_fn[:200])
    # (b) the silent-wipe catch(e){customVibes=[] ...} is GONE
    report("silent wipe catch(e){customVibes=[] removed",
           'catch(e){customVibes=[]' not in ui, "silent wipe still present")
    # (c) localStorage stays a read-through cache (CUSTOM_VIBES_KEY still referenced)
    report("CUSTOM_VIBES_KEY still referenced as cache",
           "CUSTOM_VIBES_KEY" in ui, "cache key dropped")
    # create POSTs to /api/vibes and reconciles the DB id (id round-trips)
    create_fn = extract_function(ui, "createCustomVibe")
    report("createCustomVibe found", bool(create_fn))
    report("createCustomVibe POSTs to /api/vibes",
           '"POST"' in create_fn and "/api/vibes" in create_fn, create_fn[:200])
    # delete DELETEs by id
    del_fn = extract_function(ui, "confirmDeleteVibe")
    report("confirmDeleteVibe found", bool(del_fn))
    report("confirmDeleteVibe DELETEs /api/vibes by id",
           '"DELETE"' in del_fn and "/api/vibes" in del_fn, del_fn[:200])
    report("custom vibe migration has a one-time guard key",
           "CUSTOM_VIBES_MIGRATED_KEY" in ui and "lyricvibe_custom_vibes_migrated" in ui,
           "no one-time migration guard")
    report("loadCustomVibes checks migrationDone before POSTing cache rows",
           "migrationDone" in load_fn and "!migrationDone&&!dbVibes.length&&cached.length" in load_fn,
           load_fn[:600])
    report("loadCustomVibes sets the migration guard after migration/reconcile",
           "CUSTOM_VIBES_MIGRATED_KEY" in load_fn and "setItem(CUSTOM_VIBES_MIGRATED_KEY" in load_fn,
           load_fn[:600])


def test_c2_drop_overlay_fixed_and_native_hide():
    """C2: drop overlay must be fixed to the viewport (not scroll with the table)
    AND the native pywebview file-drop path must hide it."""
    ui = UI_PATH.read_text(encoding="utf-8")
    # CSS: .drop-overlay rule must declare position:fixed (was position:absolute).
    import re
    rule = re.search(r"\.drop-overlay\{[^}]*\}", ui)
    report(".drop-overlay CSS rule exists", rule is not None, "no .drop-overlay rule")
    report(".drop-overlay is position:fixed (not absolute)",
           bool(rule) and "position:fixed" in rule.group(0),
           rule.group(0) if rule else "")
    # local_app native file-drop path must hide #dropOverlay. The drop is handled
    # by the lean NATIVE_DROP_JS listener — NOT a document-level DOMEventHandler,
    # whose per-event whole-DOM serialization (currentTarget === document) froze
    # in-app drags — and that listener clears the overlay on drop.
    la = (REPO / "src" / "local_app.py").read_text(encoding="utf-8")
    start = la.find("NATIVE_DROP_JS = ")
    native_js = la[start:start + 1500] if start != -1 else ""
    report("native file-drop path hides drop overlay",
           "dropOverlay" in native_js and "visible" in native_js,
           "no #dropOverlay hide in NATIVE_DROP_JS")


def test_c3_troubleshoot_modal_and_logs():
    """C3 (Pass 6 §Logging + Troubleshoot): the How-to Guide gains a
    Troubleshoot section pointing at ~/.lyricvibe/logs/lyricvibe.log, plus a
    Troubleshoot modal that fetches the LOCAL-APP-ONLY /api/logs sanitized tail
    and offers 'Copy recent logs' + 'Open log folder' actions."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # How-to Guide gains a Troubleshoot section naming the rolling log path.
    help_fn = extract_function(ui, "renderHelpModal")
    report("renderHelpModal found", bool(help_fn))
    report("How-to has a Troubleshoot section", "Troubleshoot" in help_fn, help_fn[-400:])
    report("How-to documents the rolling log path ~/.lyricvibe/logs/lyricvibe.log",
           "~/.lyricvibe/logs/lyricvibe.log" in help_fn, help_fn[-400:])
    report("How-to Troubleshoot section opens the Troubleshoot modal",
           "openModal('troubleshoot')" in help_fn, help_fn[-400:])

    # A dedicated Troubleshoot modal element + renderer exist.
    report("modalTroubleshoot element exists",
           re.search(r'id="modalTroubleshoot"', ui) is not None)
    report("openModal maps troubleshoot → modalTroubleshoot",
           'troubleshoot:"modalTroubleshoot"' in ui)
    report("closeModal maps troubleshoot → modalTroubleshoot",
           ui.count('troubleshoot:"modalTroubleshoot"') >= 2)
    ts_fn = extract_function(ui, "renderTroubleshootModal")
    report("renderTroubleshootModal found", bool(ts_fn))

    # The modal fetches the LOCAL-APP-ONLY /api/logs sanitized tail.
    report("Troubleshoot modal fetches /api/logs",
           "fetch(" in ts_fn and "/api/logs" in ts_fn, ts_fn[:260])

    # 'Copy recent logs' uses the async clipboard write.
    report("'Copy recent logs' action present", "Copy recent logs" in ts_fn, ts_fn[:260])
    report("'Copy recent logs' uses navigator.clipboard.writeText",
           "navigator.clipboard.writeText" in ts_fn, ts_fn[:300])

    # 'Open log folder' uses a dedicated local server-side endpoint; the UI never receives the raw log path.
    report("'Open log folder' action present", "Open log folder" in ts_fn, ts_fn[:300])
    report("'Open log folder' calls /api/reveal-log-folder",
           "/api/reveal-log-folder" in ts_fn, ts_fn[:300])
    report("Troubleshoot modal does not POST raw log path to /api/reveal",
           "/api/reveal\"" not in ts_fn and "troubleshootLogPath" not in ts_fn,
           ts_fn[:500])

    # Sanitized tail is shown in a scrollable <pre> (greyscale, 12px min — repo conventions).
    report("log tail rendered in a <pre>", "<pre" in ts_fn, ts_fn[:300])


def test_d1_centralized_placemenu():
    """D1 (Pass 6 §Centralized dropdown positioning): every menu routes through
    ONE shared placeMenu(el, anchorRect) helper backed by a pure computeMenuPos
    (DOM-free math, also unit-tested in tests/test_ui_place_menu.js). No menu
    computes its own position."""
    ui = UI_PATH.read_text(encoding="utf-8")
    report("computeMenuPos pure helper defined", bool(extract_function(ui, "computeMenuPos")),
           "no computeMenuPos function")
    report("placeMenu helper defined", bool(extract_function(ui, "placeMenu")),
           "no placeMenu function")
    # The pure math must be DOM-free (no document/window/offestWidth inside it).
    cmp_fn = extract_function(ui, "computeMenuPos")
    report("computeMenuPos is DOM-free (no document/window refs)",
           "document" not in cmp_fn and "window" not in cmp_fn and "offsetWidth" not in cmp_fn,
           cmp_fn[:200])
    # placeMenu measures offsetWidth/offsetHeight after making the menu visible.
    pm_fn = extract_function(ui, "placeMenu")
    report("placeMenu measures offsetWidth/offsetHeight",
           "offsetWidth" in pm_fn and "offsetHeight" in pm_fn, pm_fn[:200])
    report("placeMenu computes via computeMenuPos", "computeMenuPos(" in pm_fn, pm_fn[:200])
    # EVERY menu opener must route through placeMenu (no bespoke positioning).
    for opener in ("toggleFilterMenu", "openBatchMenu", "toggleColMenu"):
        fn = extract_function(ui, opener)
        report(f"{opener} routes through placeMenu",
               bool(fn) and "placeMenu(" in fn, (fn[:160] if fn else f"no {opener}"))
    # The old left-clamp-only bespoke logic must be gone from the openers.
    tff = extract_function(ui, "toggleFilterMenu")
    obm = extract_function(ui, "openBatchMenu")
    report("toggleFilterMenu no longer hand-rolls left clamp",
           "Math.min(rect.left,window.innerWidth-160)" not in tff, tff[:200])
    report("openBatchMenu no longer hand-rolls left clamp",
           "Math.min(x,window.innerWidth-220)" not in obm, obm[:200])


def test_d2_arrow_nav_scroll_into_view():
    """D2: keyboard arrow navigation (navRow + the global arrow handler) must
    scroll the focused row into view after focus/select. The behavior itself is
    verified by manual desktop smoke; this is the wiring/source contract."""
    ui = UI_PATH.read_text(encoding="utf-8")
    nav = extract_function(ui, "navRow")
    report("navRow found", bool(nav), "no navRow function")
    # #17: navRow now scrolls the LIVE re-queried row via the helper (selection is
    # class-only, so rows aren't detached). No renderTable in the path; no "Nearest".
    report("navRow scrolls the LIVE row via scrollSelectedIntoView (no renderTable, #17)",
           "scrollSelectedIntoView(" in nav and "renderTable(" not in nav and '{block:"Nearest"}' not in nav, nav)
    # The global keydown listener's plain-arrow branch must also scroll.
    keydown_m = re.search(r'document\.addEventListener\("keydown",e=>\{.*?\n\}\);', ui, re.S)
    body = keydown_m.group(0) if keydown_m else ""
    # The row-navigation arrow branch does rows[n].focus();selectTrack(...) — it
    # must now also scrollIntoView so the focused row is visible.
    # #17: the arrow branch focuses + selects, then scrolls the LIVE row
    # (scrollSelectedIntoView re-queries the still-connected <tr>).
    report("global keydown arrow branch focuses + selects the row",
           'rows[n].focus();selectTrack(nid)' in body, body[-300:])
    report("global keydown arrow branch scrolls the LIVE row (#17, lowercase nearest)",
           'selectTrack(nid);scrollSelectedIntoView(nid)' in body and '{block:"Nearest"}' not in body,
           body[-300:])


def test_d3_reactive_register_relayouts_on_toggle():
    """D3: sidebar/right-pane toggles must re-layout reactive elements via a global
    register (registerReactive/relayoutAll). Both overflow checkers register
    themselves; both toggles call relayoutAll. The relayout *behavior* is manual
    smoke; this is the wiring contract."""
    ui = UI_PATH.read_text(encoding="utf-8")
    report("reactiveEls register exists", re.search(r"const reactiveEls=\[\];", ui) is not None,
           "no reactiveEls register")
    report("registerReactive pushes onto reactiveEls",
           re.search(r"function registerReactive\([^)]*\)\{reactiveEls\.push", ui) is not None)
    report("relayoutAll iterates reactiveEls",
           re.search(r"function relayoutAll\(\)\{for\(const fn of reactiveEls\)", ui) is not None,
           "no relayoutAll loop")
    # Both overflow checkers must register themselves.
    report("checkPlayerVibeOverflow registers itself",
           re.search(r"registerReactive\(checkPlayerVibeOverflow\)", ui) is not None,
           "checkPlayerVibeOverflow not registered")
    report("checkFilterOverflow registers itself",
           re.search(r"registerReactive\(checkFilterOverflow\)", ui) is not None,
           "checkFilterOverflow not registered")
    # Both pane toggles must call relayoutAll (in addition to the waveform resize).
    for tog in ("toggleSidebar", "toggleRightPane"):
        fn = extract_function(ui, tog)
        report(f"{tog} calls relayoutAll", bool(fn) and "relayoutAll(" in fn, (fn[:200] if fn else f"no {tog}"))


def test_d4_autoplay_decision_respected():
    """D4: loadPlayer must derive isPlaying from a pure autoPlayDecision helper
    that reads state.settings.autoPlayOnLoad (no longer hard-coded false). The
    table ▶ button (togglePlayTrack) always plays regardless."""
    ui = UI_PATH.read_text(encoding="utf-8")
    apd = extract_function(ui, "autoPlayDecision")
    report("autoPlayDecision pure helper defined", bool(apd), "no autoPlayDecision function")
    report("autoPlayDecision is DOM-free", "document" not in apd and "window" not in apd, apd)
    lp = extract_function(ui, "loadPlayer")
    report("loadPlayer reads state.settings.autoPlayOnLoad",
           "state.settings.autoPlayOnLoad" in lp, lp[:300])
    report("loadPlayer decides via autoPlayDecision",
           "autoPlayDecision(state.settings.autoPlayOnLoad)" in lp, lp[:300])
    # The hard-coded isPlaying=false on the MAIN load path must be gone. (The
    # non-playable early-return branch legitimately keeps isPlaying=false, but
    # its statement order differs: "isPlaying=false;playProgress=0" vs the main
    # path's former "playProgress=0;isPlaying=false".)
    report("loadPlayer main path no longer hard-codes isPlaying=false",
           "state.playProgress=0;state.isPlaying=false" not in lp, lp[:300])


def test_d5_search_clear_button():
    """D5: a right-aligned, icon-only (greyscale) clear button inside the search
    wrapper — tooltip 'Clear', visible only when the input has text, and wired to
    clear text + return focus to the input + refresh the view."""
    ui = UI_PATH.read_text(encoding="utf-8")
    # The clear button element exists inside the search wrapper with a Clear tooltip.
    report("search clear button element present",
           re.search(r'id="searchClear"', ui) is not None and re.search(r'class="search-clear"', ui) is not None,
           "no #searchClear / .search-clear")
    report("search clear button has Clear tooltip/title",
           re.search(r'title="Clear"', ui) is not None or re.search(r'aria-label="Clear search"', ui) is not None)
    report("search clear button uses a greyscale glyph (✕, not an emoji)",
           bool(re.search(r'class="search-clear"[^>]*>\s*✕', ui)) or 
           bool(re.search(r'class="search-clear"[^>]*>\s*<svg', ui)),
           "clear button glyph not greyscale ✕/svg")
    # Visibility is text-gated (CSS class toggled on the wrapper).
    report("clear button shown only when input has text (has-text gating)",
           re.search(r'\.search-wrap\.has-text\s+\.search-clear', ui) is not None,
           "no .has-text visibility rule")
    # Wiring: clearSearch clears value, refocuses input, and refreshes the view.
    cs = extract_function(ui, "clearSearch")
    report("clearSearch defined", bool(cs), "no clearSearch function")
    if cs:
        report("clearSearch clears the input value", 'inp.value=""' in cs, cs)
        report("clearSearch refocuses the input", "focus()" in cs, cs)
        # Async snappiness: the heavy render is deferred to the debounced scheduler
        # (NOT called inline) so clearing a large library feels instant.
        report("clearSearch defers the view refresh to the debounced scheduler",
               "_scheduleSearchRender()" in cs
               and "renderTable()" not in cs and "renderToolbar()" not in cs, cs)
    report("onSearch toggles the clear visibility (updateSearchClear)",
           re.search(r'function onSearch\([^)]*\)\{[^}]*updateSearchClear', ui) is not None)
    # Async search contract: onSearch keeps SYNC work minimal (state + clear class)
    # and schedules the expensive renderToolbar()+renderTable() OFF the keystroke
    # critical path (debounced) so typing stays snappy on 1500+ track libraries.
    os_fn = extract_function(ui, "onSearch")
    report("onSearch defers heavy render to the debounced scheduler (minimal sync work)",
           bool(os_fn) and "_scheduleSearchRender()" in os_fn
           and "renderTable()" not in os_fn and "renderToolbar()" not in os_fn, os_fn)
    sr = extract_function(ui, "_scheduleSearchRender")
    report("_scheduleSearchRender debounces the render via setTimeout/clearTimeout",
           bool(sr) and "setTimeout(" in sr and "clearTimeout(" in sr
           and "_runSearchRender" in sr, sr)
    # Debounce must exceed typing cadence so it coalesces keystrokes into ONE
    # render (firing on pause, not between letters — the mid-word stutter fix).
    report("search render debounce is >=180ms (coalesces typing, not per-keystroke)",
           re.search(r'SEARCH_RENDER_DEBOUNCE_MS\s*=\s*(\d+)', ui) is not None
           and int(re.search(r'SEARCH_RENDER_DEBOUNCE_MS\s*=\s*(\d+)', ui).group(1)) >= 180, ui[:0])
    # Lean search render: refresh ONLY the table body + count, NOT the toolbar
    # chrome (filter/column dropdowns are search-independent) — avoids ~3x work
    # and a redundant full filter pass per render.
    rsr = extract_function(ui, "_runSearchRender")
    report("_runSearchRender refreshes the table+count but skips toolbar chrome rebuild",
           bool(rsr) and "renderTable()" in rsr and "viewCount" in rsr
           and "renderToolbar()" not in rsr and "renderFilterGroup(" not in rsr, rsr)
    # renderTable stashes its displayed row count so the lean search path can
    # update the toolbar count without a second getDisplayTrackCount pass.
    rt = extract_function(ui, "renderTable")
    report("renderTable stashes _lastTableCount (single-pass count for search render)",
           bool(rt) and "_lastTableCount=" in rt, rt[:200] if rt else "missing renderTable")
    # Incremental render: large result sets stream in across animation frames so
    # no single renderTable() is a long blocking task (the mid-typing freeze on a
    # short, high-match search prefix). A generation guard cancels a stale fill.
    report("renderTable streams rows incrementally via requestAnimationFrame + generation guard",
           bool(rt) and "requestAnimationFrame(" in rt and "_renderGen" in rt
           and "insertAdjacentHTML(" in rt, rt[:200] if rt else "missing renderTable")


def test_d6_copy_lyrics_button():
    """D6: a top-right, icon-only Copy lyrics button in the Lyrics modal, wired to
    navigator.clipboard.writeText with the loaded lyrics text."""
    ui = UI_PATH.read_text(encoding="utf-8")
    report("copy-lyrics button present in the lyrics renderer",
           re.search(r'class="lyrics-copy-btn"', ui) is not None, "no .lyrics-copy-btn")
    report("copy-lyrics button has 'Copy lyrics' tooltip/title",
           re.search(r'title="Copy lyrics"', ui) is not None, "no Copy lyrics title")
    report("copy-lyrics button is greyscale (inline svg, not an emoji)",
           bool(re.search(r'class="lyrics-copy-btn"[^>]*>\s*<svg', ui)),
           "copy button not an svg icon")
    report("copy-lyrics button wired to copyLyrics()",
           re.search(r'onclick="copyLyrics\(\)"', ui) is not None)
    cl = extract_function(ui, "copyLyrics")
    report("copyLyrics defined", bool(cl), "no copyLyrics function")
    if cl:
        report("copyLyrics writes via navigator.clipboard.writeText",
               "navigator.clipboard.writeText" in cl, cl)
        report("copyLyrics writes the loaded lyrics text (currentLyricsText)",
               "currentLyricsText" in cl, cl)
    # The lyrics renderer must capture the loaded text so the button has something to copy.
    rlc = extract_function(ui, "renderLyricsContent")
    report("renderLyricsContent captures loaded lyrics into currentLyricsText",
           'currentLyricsText=opts.lyrics' in rlc or 'currentLyricsText=opts.lyrics||""' in rlc, rlc[:300])


def test_d7_track_match_attempted_name():
    """D7: the Track Match section renders the attempted (normalized) name on a
    genuine no-match, sourced from match.attempted (echoed by the cloud)."""
    ui = UI_PATH.read_text(encoding="utf-8")
    md = extract_function(ui, "matchedDisplay")
    report("matchedDisplay helper defined", bool(md), "no matchedDisplay function")
    if md:
        report("matchedDisplay prefers matched_title/matched_artist",
               "matched_title" in md and "matched_artist" in md, md[:200])
        report("matchedDisplay renders the attempted name on no-match",
               "m.attempted" in md, md)
        report("matchedDisplay reads normalized_title + normalized_artist",
               "normalized_title" in md and "normalized_artist" in md, md)
        report("matchedDisplay falls back for legacy no_match rows without attempted/status",
               'm.status==="no_match"' in md and 't&&t.analysisStatus==="No Match Found"' in md
               and "t&&t.artist" in md and "t&&t.title" in md,
               md)
    row_match = extract_function(ui, "rowMatchForDisplay")
    derived = extract_function(ui, "derivedRowToTrack")
    report("rowMatchForDisplay helper defined", bool(row_match), "missing rowMatchForDisplay")
    report("derivedRowToTrack uses rowMatchForDisplay instead of fabricating a matched identity",
           bool(derived) and "match:rowMatchForDisplay(r,status)" in derived
               and "match:r.match||{matched_artist:r.artist,matched_title:r.title" not in derived,
           derived[:700] if derived else "missing derivedRowToTrack")
    report("rowMatchForDisplay makes missing-match no-match rows show attempted row identity",
           bool(row_match) and 'status==="No Match Found"' in row_match
               and 'status:"no_match"' in row_match
               and "attempted:{artist:r.artist,title:r.title}" in row_match,
           row_match)
    report("Track Match 'Matched' row renders via matchedDisplay(t)",
           re.search(r'<span class="label">Matched</span><span class="value">\$\{matchedDisplay\(t\)\}', ui) is not None,
           "Matched row not using matchedDisplay")


def test_i8_variant_field_is_informative_only():
    """Issues 8 #19: the sidebar must not show a meaningless Variant=Canonical row.
    Variant/recovery is only displayed when it communicates something actionable."""
    ui = UI_PATH.read_text(encoding="utf-8")
    vd = extract_function(ui, "variantDisplay")
    vr = extract_function(ui, "variantRowHtml")
    pane = extract_function(ui, "renderRightPane")
    report("variantDisplay helper defined", bool(vd), "missing variantDisplay")
    report("variantDisplay does not return Canonical",
           bool(vd) and "Canonical" not in vd, vd)
    report("variantDisplay keeps recovered/clean informative cases",
           bool(vd) and "variant_recovered" in vd and "Recovered via search" in vd
               and "clean" in vd and "Clean edit override" in vd,
           vd)
    report("variantRowHtml suppresses blank canonical/original rows",
           bool(vr) and 'return v?' in vr and ':""' in vr, vr)
    report("right pane renders variant via optional variantRowHtml",
           bool(pane) and "${variantRowHtml(t)}" in pane
               and 'label">Variant</span><span class="value">${(t.match&&t.match.variant_recovered)?"Recovered via search":"Canonical"}' not in pane,
           pane[:900] if pane else "missing renderRightPane")


def test_d8_reveal_in_finder_and_single_track_first_ordering():
    """D8: the row/context menu gains a desktop-only 'Reveal in Finder' item
    wired to /api/reveal (no success toast), and ALL single-track-only actions
    render ABOVE the actions usable on both single and multiple tracks."""
    ui = UI_PATH.read_text(encoding="utf-8")
    obm = extract_function(ui, "openBatchMenu")
    report("openBatchMenu found", bool(obm))
    # Reveal in Finder item present + wired to revealTrack.
    report("'Reveal in Finder' menu item present", "Reveal in Finder" in obm, obm[:400])
    report("'Reveal in Finder' wired to revealTrack",
           re.search(r"onclick=\"revealTrack\\('\$\{id\}'\\)", obm) is not None
           or "revealTrack('${id}')" in obm, obm[:400])
    # revealTrack is desktop/local-only, hits /api/reveal, and has NO success toast.
    rt = extract_function(ui, "revealTrack")
    report("revealTrack defined", bool(rt), "no revealTrack function")
    if rt:
        report("revealTrack posts to /api/reveal", "/api/reveal" in rt, rt)
        report("revealTrack gates on a real audio file (hasRealAudioFile)",
               "hasRealAudioFile" in rt, rt)
        # No toast on the success path: strip the guard + catch, the rest must be toast-free.
        guardless = re.sub(r'if\(!hasRealAudioFile.*?return\}', '', rt, flags=re.S)
        catchless = re.sub(r'catch\(e\)\{toast\([^}]*\)\}', '', guardless, flags=re.S)
        report("revealTrack has no success toast", 'toast(' not in catchless, rt)
    # Ordering: single-track-only actions precede the multi-track batch actions.
    def idx(sub):
        return obm.find(sub)
    report("single-track 'Edit Vibes' precedes batch 'Remove Vibes from Song'",
           idx("Edit Vibes") != -1 and idx("Edit Vibes") < idx("Remove Vibes from Song"), obm)
    report("single-track 'View Lyrics' precedes batch 'Re-tag Song'",
           idx("View Lyrics") != -1 and idx("View Lyrics") < idx("Re-tag Song"), obm)
    report("single-track 'Reveal in Finder' precedes batch 'Remove from Library'",
           idx("Reveal in Finder") != -1 and idx("Reveal in Finder") < idx("Remove from Library"), obm)


def test_b2_inline_rating_widget_three_zones():
    """B2 (Pass 6 §Rating — inline set/unset): a SHARED rating widget renders
    identically in all three zones (track-list Rating column, Song Info sidebar,
    player). No-rating shows empty stars (NOT '—'), click sets N★, clicking the
    current star unsets (→0), the change flows through update_track_metadata →
    POST /api/metadata {file_path,fields:{rating}}, and there is NO toast on the
    rating path. Wiring/source contract — behavior verified by manual smoke."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Shared renderer + single click handler + writeback helper all exist.
    report("ratingWidgetHtml shared renderer defined",
           bool(extract_function(ui, "ratingWidgetHtml")), "no ratingWidgetHtml function")
    report("setRating single click handler defined",
           bool(extract_function(ui, "setRating")), "no setRating function")
    report("update_track_metadata writeback helper defined",
           bool(extract_function(ui, "update_track_metadata")), "no update_track_metadata function")

    # Zone 1 — track-list Rating column renders the shared widget (and no longer
    # shows the em-dash span for the no-rating state).
    report("track-list Rating column renders ratingWidgetHtml",
           re.search(r'if\(col==="rating"\)\s*return\s*ratingWidgetHtml\(t\)', ui) is not None,
           "rating cell does not delegate to ratingWidgetHtml")
    report("rating cell no longer shows the em-dash span for no-rating",
           'if(r==null)return\'<span style="color:var(--text-dim)">—</span>\'' not in ui,
           "old em-dash no-rating return still present")

    # Zone 2 — Song Info sidebar renders the same widget.
    rrp = extract_function(ui, "renderRightPane")
    report("info sidebar renders ratingWidgetHtml",
           bool(rrp) and "ratingWidgetHtml(t)" in rrp, "renderRightPane missing ratingWidgetHtml")

    # Zone 3 — player renders the same widget into a #playerRating element.
    rp = extract_function(ui, "renderPlayer")
    report("player renders ratingWidgetHtml into #playerRating",
           bool(rp) and "ratingWidgetHtml(t)" in rp and 'getElementById("playerRating")' in rp,
           "renderPlayer missing ratingWidgetHtml/#playerRating")
    report("playerRating element exists in markup",
           re.search(r'id="playerRating"', ui) is not None, "no #playerRating element")

    # The widget renders 5 stars (so no-rating still shows empty stars) and
    # wires each star to setRating.
    rwh = extract_function(ui, "ratingWidgetHtml")
    report("ratingWidgetHtml renders 5 stars ([1,2,3,4,5])",
           bool(rwh) and "[1,2,3,4,5]" in rwh, rwh[:200] if rwh else "")
    report("ratingWidgetHtml wires stars to setRating",
           bool(rwh) and "setRating(" in rwh and "rating-star" in rwh, rwh[:200] if rwh else "")
    report("ratingWidgetHtml reuses the star color tokens (var(--warning)/var(--border))",
           "var(--warning)" in ui and "var(--border)" in ui)

    # setRating: clicking the CURRENT star unsets to 0, updates optimistically,
    # and flows through update_track_metadata.
    sr = extract_function(ui, "setRating")
    report("setRating defined", bool(sr))
    if sr:
        report("setRating unsets on current-star click (?0:n ternary)",
               "0:n" in sr and "===" in sr, sr[:200])
        report("setRating updates rating optimistically (t.rating=)",
               "t.rating=" in sr, sr[:200])
        report("setRating updates rating surgically (scoped row + guarded panes)",
               "_scopedRowUpdate(" in sr and "renderRightPane()" in sr and "renderPlayer()" in sr, sr[:200])
        report("setRating flows through update_track_metadata",
               "update_track_metadata(" in sr, sr[:200])

    # update_track_metadata: POSTs /api/metadata with {file_path, fields:{rating}}.
    utm = extract_function(ui, "update_track_metadata")
    report("update_track_metadata defined", bool(utm))
    if utm:
        report("update_track_metadata POSTs /api/metadata",
               '"POST"' in utm and "/api/metadata" in utm, utm[:200])
        report("update_track_metadata sends file_path + fields body",
               "file_path" in utm and "fields" in utm, utm[:200])

    # NO toast anywhere on the rating path (negative assertions).
    for fn in ("ratingWidgetHtml", "setRating", "update_track_metadata"):
        body = extract_function(ui, fn)
        report(f"{fn} does not call toast()", bool(body) and "toast(" not in body, body[:160] if body else "")


def test_b3_rating_multi_select_filter():
    """B3 (Pass 6 §Rating filter): a Rating multi-select filter (No rating,
    1★…5★) cloned into FILTER_DEFS with a custom match backed by a pure
    ratingFilterMatch(rating, selected). A track passes iff its rating is in the
    selection, OR (rating null/0 AND 'No rating' selected). Wiring/source
    contract — the match MATH is unit-tested in tests/test_ui_rating_filter.js."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Rating filter present in FILTER_DEFS (has options:, distinguishing it from the
    # pre-existing {id:"rating"} *column* def in ALL_COLUMNS).
    report("rating filter present in FILTER_DEFS",
           re.search(r'\{id:"rating",label:"Rating"[^}]*options:', ui) is not None,
           "no rating filter def with options:")
    # The match delegates to the pure ratingFilterMatch helper.
    report("rating filter match delegates to ratingFilterMatch(t.rating, vals)",
           "ratingFilterMatch(t.rating,vals)" in ui,
           "rating filter not using ratingFilterMatch")
    report("ratingFilterMatch pure function defined",
           bool(extract_function(ui, "ratingFilterMatch")), "no ratingFilterMatch function")

    # Options: 'No rating' + 1–5★. Keys are none/1..5; labels via optionLabel.
    report("rating filter renders the 'No rating' label",
           '"No rating"' in ui, "no 'No rating' label")
    report("rating filter uses an optionLabel hook (display vs key split)",
           re.search(r'id:"rating"[^}]*optionLabel:', ui, re.S) is not None,
           "rating def has no optionLabel")
    report("rating filter option keys include none + 1..5",
           re.search(r'options:\(\)=>\["none","1","2","3","4","5"\]', ui) is not None,
           "rating options not [none,1..5]")

    # state.filters carries the rating key so toggle/reset/snapshot all see it.
    report("state.filters has a rating key",
           re.search(r'filters:\{[^}]*\brating:\[\]', ui, re.S) is not None,
           "no rating:[] in state.filters")


# ── E1: per-profile column layouts + persistence (Pass 6 §3.x) ──────────────
def test_e1_columns_per_profile():
    """E1: column visibility/order is keyed by coarse layout profile
    (library_all / analysis_queue / vibe_views / chart_views), persisted via
    /api/columns. A pure view→profile mapper exists; load + save hit /api/columns;
    toggleColumn + onColDrop trigger a save; setView loads the active profile;
    visibleColumns/columnOrder are no longer per-tab in-memory (removed from
    PER_TAB_KEYS — now DB-backed per profile)."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Pure view→profile mapper (DOM-free, unit-testable like autoPlayDecision).
    pfv = extract_function(ui, "profileForView")
    report("profileForView pure helper defined", bool(pfv), "no profileForView")
    if pfv:
        report("profileForView maps discover → chart_views", '"chart_views"' in pfv, pfv)
        report("profileForView maps library/all → library_all", '"library_all"' in pfv, pfv)
        report("profileForView maps library/queue → analysis_queue", '"analysis_queue"' in pfv, pfv)
        report("profileForView maps vibe views → vibe_views", '"vibe_views"' in pfv, pfv)
        report("profileForView is DOM-free", "document" not in pfv and "window" not in pfv, pfv)
    report("activeProfile helper defined", bool(extract_function(ui, "activeProfile")), "no activeProfile")

    # Per-profile keyed store is the source of truth (not a single global pair).
    report("state.columnLayouts keyed store present",
           re.search(r"columnLayouts:\{\}", ui) is not None, "no columnLayouts:{} in state")

    # load + save flow through /api/columns.
    load = extract_function(ui, "loadColumnLayout")
    report("loadColumnLayout found", bool(load), "no loadColumnLayout")
    report("loadColumnLayout fetches /api/columns?profile=",
           bool(load) and "/api/columns" in load and "profile=" in load, (load or "")[:240])
    save = extract_function(ui, "saveColumnLayout")
    apply_layout = extract_function(ui, "applyColumnLayout")
    report("saveColumnLayout found", bool(save), "no saveColumnLayout")
    report("applyColumnLayout restores per-profile visible order and widths",
           bool(apply_layout) and "state.columnOrder=lay.order.slice()" in apply_layout
               and "Object.assign(colWidths,COL_DEFAULTS,lay.widths||{})" in apply_layout,
           (apply_layout or "")[:300])
    # Persistence is coalesced + debounced — saveColumnLayout enqueues to
    # /api/columns; flushDragPersist performs the actual POST.
    report("saveColumnLayout targets /api/columns via coalesced enqueue",
           bool(save) and "/api/columns" in save and "enqueueDragPersistence" in save, (save or "")[:240])
    report("saveColumnLayout persists visible + order + widths for active profile",
           bool(save) and "visible:state.visibleColumns.slice()" in save
               and "order:state.columnOrder.slice()" in save
               and "widths:Object.assign({},colWidths)" in save,
           (save or "")[:300])
    flush = extract_function(ui, "flushDragPersist")
    report("flushDragPersist POSTs the coalesced queue (fire-and-forget)",
           bool(flush) and '"POST"' in flush and "fetch(" in flush, (flush or "")[:240])

    # Mutations trigger a per-profile save.
    tc = extract_function(ui, "toggleColumn")
    report("toggleColumn calls saveColumnLayout(activeProfile())",
           bool(tc) and "saveColumnLayout(activeProfile())" in tc, tc)
    # setView loads the active profile's layout (replaces a bare renderTable()).
    sv = extract_function(ui, "setView")
    report("setView loads the active profile layout",
           bool(sv) and "loadColumnLayout(activeProfile())" in sv, sv)
    report("loadColumnLayout restores saved order/widths from /api/columns response",
           bool(load) and "visible:r.visible" in load and "order:r.order" in load and "widths:r.widths||{}" in load,
           (load or "")[:500])
    report("loadColumnLayout runs initial auto-fit only when no saved widths exist",
           bool(load) and "const shouldInitialAutoFit=!hasSavedColumnWidths(state.columnLayouts[profile])" in load
               and "autoFitAllVisible(400)" in load,
           (load or "")[:700])
    report("initial auto-fit persists immediately + hides the table during resolution (no default→content flash)",
           bool(load) and "flushDragPersist()" in load and "lv-cols-pending" in load and "finally" in load,
           (load or "")[:700])
    report("persisted-width path is marked and therefore does not re-auto-fit",
           bool(load) and "const savedWidths=layoutHasWidths(r)" in load
               and "__hasPersistedWidths" in ui
               and "if(cached&&cached.__loaded)return" in load,
           (load or "")[:700])

    # Columns are no longer stashed per-tab in-memory (PER_TAB_KEYS) — they are
    # DB-backed per profile now.
    ptk = re.search(r'PER_TAB_KEYS=\[([^\]]*)\]', ui)
    report("PER_TAB_KEYS array literal found", ptk is not None, "no PER_TAB_KEYS literal")
    if ptk:
        report("visibleColumns removed from PER_TAB_KEYS", "visibleColumns" not in ptk.group(1), ptk.group(0))
        report("columnOrder removed from PER_TAB_KEYS", "columnOrder" not in ptk.group(1), ptk.group(0))


# ── E2: column drag/drop reorder persists (covered by E1 save) ────────────────
def test_e2_drag_reorder_persists():
    """E2: the generic header drag/drop handler reorders state.columnOrder AND
    triggers a per-profile save (POST /api/columns) so the new order survives a
    reload. Behavior/feel is manual smoke; this is the wiring contract."""
    ui = UI_PATH.read_text(encoding="utf-8")
    drop = extract_function(ui, "onColDrop")
    report("onColDrop found", bool(drop), "no onColDrop")
    # Milestone B: onColDrop delegates the reorder to moveInArray(state.columnOrder, …)
    # (no more inline splice) and persists per-profile.
    report("onColDrop routes reorder through moveInArray(state.columnOrder, …)",
           bool(drop) and "moveInArray(state.columnOrder" in drop and "splice" not in drop, drop)
    report("onColDrop triggers saveColumnLayout",
           bool(drop) and "saveColumnLayout(" in drop, drop)


# ── E3: Mood & Theme columns + tag rendering + filters (Pass 6 §Mood & Theme) ──
def test_e3_mood_theme_columns_tags_filters():
    """E3: Mood & Theme are columns rendered as atomic-style tags, each with a
    multi-select array-match filter cloned from the vibes filter. Labels are
    DB-only (moods_json/themes_json); raw analysis stays session-only."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Columns present in ALL_COLUMNS.
    report("moods column def in ALL_COLUMNS",
           re.search(r'\{id:"moods",label:"Mood"', ui) is not None, "no moods column def")
    report("themes column def in ALL_COLUMNS",
           re.search(r'\{id:"themes",label:"Theme"', ui) is not None, "no themes column def")

    # renderCell renders them as tags via a shared tag helper (mirrors vibe-chip).
    report("renderCell has a moods branch",
           re.search(r'if\(col==="moods"\)', ui) is not None, "no moods cell branch")
    report("renderCell has a themes branch",
           re.search(r'if\(col==="themes"\)', ui) is not None, "no themes cell branch")
    report("tagChipHtml shared tag renderer defined",
           bool(extract_function(ui, "tagChipHtml")), "no tagChipHtml helper")
    tch = extract_function(ui, "tagChipHtml")
    report("tagChipHtml emits a .tag-chip span", bool(tch) and "tag-chip" in tch, tch)
    report(".tag-chip CSS rule exists (mirrors vibe-chip styling)",
           re.search(r'\.tag-chip\{[^}]*\}', ui) is not None, "no .tag-chip CSS rule")

    # Issues 7 S1/S2: options + match derive from atomic tag IDs with mood_/theme_
    # prefixes, not from persisted label arrays only.
    for fn in ("atomicTagsByPrefix", "moodTagsForTrack", "themeTagsForTrack", "atomicPrefixFilterMatch"):
        report(f"Issues 7 helper {fn} defined", bool(extract_function(ui, fn)), f"missing {fn}")
    report("moods filter in FILTER_DEFS with a match fn",
           re.search(r'\{id:"moods",label:"Mood"[^}]*match:', ui, re.S) is not None, "no moods filter def")
    report("themes filter in FILTER_DEFS with a match fn",
           re.search(r'\{id:"themes",label:"Theme"[^}]*match:', ui, re.S) is not None, "no themes filter def")
    mdef = re.search(r'\{id:"moods",label:"Mood",options:.*?\},', ui, re.S)
    report("moods filter options use moodTagsForTrack atomic helper",
           bool(mdef) and "moodTagsForTrack" in mdef.group(0), (mdef.group(0) if mdef else ""))
    report("moods filter match uses atomicPrefixFilterMatch mood_",
           bool(mdef) and "atomicPrefixFilterMatch(t,\"mood_\",vals)" in mdef.group(0), (mdef.group(0) if mdef else ""))
    tdef = re.search(r'\{id:"themes",label:"Theme",options:.*?\},', ui, re.S)
    report("themes filter options use themeTagsForTrack atomic helper",
           bool(tdef) and "themeTagsForTrack" in tdef.group(0), (tdef.group(0) if tdef else ""))
    report("themes filter match uses atomicPrefixFilterMatch theme_",
           bool(tdef) and "atomicPrefixFilterMatch(t,\"theme_\",vals)" in tdef.group(0), (tdef.group(0) if tdef else ""))

    # state.filters carries the new keys so toggle/reset/snapshot all see them.
    report("state.filters has moods key",
           re.search(r'filters:\{[^}]*\bmoods:\[\]', ui, re.S) is not None, "no moods:[] in state.filters")
    report("state.filters has themes key",
           re.search(r'filters:\{[^}]*\bthemes:\[\]', ui, re.S) is not None, "no themes:[] in state.filters")

    # derivedRowToTrack maps the DB row's moods/themes onto the track shape.
    drt = extract_function(ui, "derivedRowToTrack")
    report("derivedRowToTrack maps moods from r.moods",
           bool(drt) and re.search(r'moods:r\.moods\|\|', drt) is not None, (drt or "")[:400])
    report("derivedRowToTrack maps themes from r.themes",
           bool(drt) and re.search(r'themes:r\.themes\|\|', drt) is not None, (drt or "")[:400])


# ── Issues 7 S7: column resize persists widths per profile ──────────────────
def test_i7_column_resize_width_persistence():
    ui = UI_PATH.read_text(encoding="utf-8")
    apply_layout = extract_function(ui, "applyColumnLayout")
    save_layout = extract_function(ui, "saveColumnLayout")
    stop_resize = extract_function(ui, "stopResize")
    report("applyColumnLayout restores saved widths into colWidths",
           bool(apply_layout) and "lay.widths" in apply_layout and "Object.assign(colWidths" in apply_layout,
           apply_layout)
    report("saveColumnLayout stores colWidths in profile cache",
           bool(save_layout) and "widths:Object.assign({},colWidths)" in save_layout,
           save_layout)
    # Persistence is coalesced + debounced through enqueueDragPersistence (no
    # inline fetch in saveColumnLayout); the POST lives in flushDragPersist.
    report("saveColumnLayout enqueues a coalesced POST via enqueueDragPersistence",
           bool(save_layout) and "widths:Object.assign({},colWidths)" in save_layout and "enqueueDragPersistence(_dragPersistQueue" in save_layout,
           save_layout)
    report("stopResize persists active profile after resize",
           bool(stop_resize) and "saveColumnLayout(activeProfile())" in stop_resize,
           stop_resize)


# ── Issues 8 Milestone A: isolation-proven column resize (#2/#4/#6) ─────
def test_i8_column_resize_mouse_events():
    ui = UI_PATH.read_text(encoding="utf-8")

    # table-layout:fixed makes declared <col> widths authoritative only when the
    # table itself has an explicit width equal to the visible-column sum.
    report("table-layout:fixed present on the table",
           "table-layout:fixed" in ui, "missing table-layout:fixed")
    report("colgroup with per-column data-col-id present",
           '<colgroup id="tableColgroup"' in ui and 'data-col-id="' in ui,
           "missing colgroup/col data-col-id")
    report("content-visibility:auto on track rows (paint skip for off-screen rows)",
           "content-visibility:auto" in ui and "contain-intrinsic-size" in ui,
           "missing content-visibility on rows")

    render = extract_function(ui, "renderTable")
    apply_width = extract_function(ui, "applyTableWidth")
    start = extract_function(ui, "startResize")
    stop = extract_function(ui, "stopResize")
    onresize = extract_function(ui, "onResize")
    applyframe = extract_function(ui, "_applyResizeFrame")
    oncoldrag = extract_function(ui, "onColDragStart")
    measurefit = extract_function(ui, "measureAutoFitColumnWidth")
    autofitall = extract_function(ui, "autoFitAllVisible")
    autofit = extract_function(ui, "autoFitColumn")

    report("applyTableWidth helper exists",
           bool(apply_width), "missing applyTableWidth")
    report("applyTableWidth sets .table-wrap table width to px sum",
           bool(apply_width) and 'document.querySelector(".table-wrap table")' in apply_width
               and "table.style.width=sum+\"px\"" in apply_width,
           apply_width[:360] if apply_width else "missing applyTableWidth")
    report("applyTableWidth sums rendered/visible column ids using colWidths fallback",
           bool(apply_width) and "state.visibleColumns" in apply_width and "colWidths[id]||120" in apply_width,
           apply_width[:360] if apply_width else "missing applyTableWidth")
    report("renderTable calls applyTableWidth after building the table",
           bool(render) and "applyTableWidth()" in render, render[:400] if render else "missing renderTable")
    report("_applyResizeFrame calls applyTableWidth after applying the <col> width",
           bool(applyframe) and "col.style.width=w+\"px\"" in applyframe and "applyTableWidth()" in applyframe,
           applyframe[:300] if applyframe else "missing _applyResizeFrame")
    report("measureAutoFitColumnWidth calls applyTableWidth for shrink-to-measure and restore",
           bool(measurefit) and measurefit.count("applyTableWidth()") >= 2,
           measurefit[:400] if measurefit else "missing measureAutoFitColumnWidth")

    # Overlay/capture-hot-zone path is gone; resize is owned by the handle.
    report("colResizeOverlay fully removed",
           "colResizeOverlay" not in ui, "overlay remnants still present")
    for removed in ("isColumnResizeHotZone", "beginColumnResize", "onHeaderResizeMouseDownCapture",
                    "_disarmHeaderDraggablesForResize", "_restoreHeaderDraggablesAfterResize",
                    "_bindResizeMoveListeners", "_unbindResizeMoveListeners",
                    "onResizeHandleEnter", "onResizeHandleLeave", "_disarmThDraggable", "_rearmThDraggable"):
        report(f"obsolete resize helper removed: {removed}", removed not in ui, f"{removed} still present")

    # Mouse-only path (not pointer capture), with slim handle and visible active bar.
    report("startResize does NOT call setPointerCapture (broken in WKWebView)",
           bool(start) and "setPointerCapture" not in start and "setPointerCapture(" not in ui,
           "pointer-capture still used")
    report("no pointermove/pointerup listeners anywhere (mouse-only path)",
           'addEventListener("pointermove"' not in ui and 'addEventListener("pointerup"' not in ui,
           "pointer-event listeners still present")
    report("handle wires onmousedown (not onpointerdown) for resize",
           'onmousedown="startResize' in ui and 'onpointerdown="startResize' not in ui,
           "resize handle not on mousedown")
    report("resize handle is slim and native drag disabled",
           re.search(r'\.col-resize-handle\{[^}]*width:8px[^}]*-webkit-user-drag:none', ui, re.S) is not None,
           "handle not slim 8px or native drag still enabled")
    report("resize handle hover/active shows green bar (green-cohesive accent)",
           ".col-resize-handle:hover::after,.col-resize-handle.active::after{background:var(--accent)}" in ui,
           "missing hover/active green bar")

    # The <th>, not the label button, is the native drag source/drop target.
    report("draggable=true and reorder handlers are on the <th>; handle/dblclick gated on resizable",
           bool(render) and 'const dragAttr=c.draggable?` draggable="true" ondragstart="onColDragStart' in render
               and '<th data-col-id="${c.id}"' in render
               and '${dragAttr}${c.resizable!==false?' in render,
           render[:700] if render else "missing renderTable")
    report("sort button remains click-to-sort and is not draggable",
           bool(render) and 'onclick="event.stopPropagation();doSort' in render
               and '${dragSrc}' not in render and 'const dragSrc=' not in render,
           render[:700] if render else "missing renderTable")

    # startResize follows the isolation pattern: prevent/stop, disarm owning th,
    # mark central state.drag as col-resize, bind document mousemove/mouseup.
    report("startResize prevents default and stops propagation",
           bool(start) and "preventDefault()" in start and "stopPropagation()" in start,
           start[:300] if start else "missing startResize")
    report("startResize disarms owning th.draggable for the gesture",
           bool(start) and "closest(\"th[data-col-id]\")" in start and "th.draggable=false" in start
               and "wasDraggable" in start,
           start[:400] if start else "missing startResize")
    report("startResize stores central state.drag col-resize data",
           bool(start) and 'state.drag={kind:"col-resize"' in start and "initialWidth" in start,
           start[:400] if start else "missing startResize")
    report("startResize binds document mousemove/mouseup",
           bool(start) and 'document.addEventListener("mousemove",onResize)' in start
               and 'document.addEventListener("mouseup",stopResize)' in start,
           start[:400] if start else "missing startResize")

    # stopResize flushes, persists, restores th.draggable, unbinds, no render.
    report("stopResize flushes pending rAF frame",
           bool(stop) and "cancelAnimationFrame(_resizeRAF)" in stop and "_applyResizeFrame()" in stop,
           stop[:360] if stop else "missing stopResize")
    report("stopResize persists active profile after resize",
           bool(stop) and "saveColumnLayout(activeProfile())" in stop,
           stop[:360] if stop else "missing stopResize")
    report("stopResize restores the owning th.draggable",
           bool(stop) and "d.th.draggable=!!d.wasDraggable" in stop,
           stop[:360] if stop else "missing stopResize")
    report("stopResize unbinds document mousemove/mouseup",
           bool(stop) and 'document.removeEventListener("mousemove",onResize)' in stop
               and 'document.removeEventListener("mouseup",stopResize)' in stop,
           stop[:400] if stop else "missing stopResize")
    report("no renderTable() anywhere in the resize path (start/onResize/stop/applyframe)",
           "renderTable(" not in (start or "") and "renderTable(" not in (onresize or "")
               and "renderTable(" not in (stop or "") and "renderTable(" not in (applyframe or ""),
           "renderTable leaked into resize path")

    # #6 defense-in-depth: column drag is still gated to bail while resize is active.
    report("onColDragStart bails while a col-resize is active (#6)",
           bool(oncoldrag) and "col-resize" in oncoldrag and "preventDefault" in oncoldrag,
           oncoldrag[:240] if oncoldrag else "missing onColDragStart")

    # #4 double-click auto-fit wiring + shrink-to-1px measurement + pure helper.
    report("th wires ondblclick auto-fit (#4)",
           bool(render) and 'ondblclick="autoFitColumn' in render, "missing dblclick auto-fit wiring")
    ccsw = extract_function(ui, "_cellContentScrollWidth")
    report("measureAutoFitColumnWidth shrink-to-1px before measuring",
           bool(measurefit) and "applyColumnWidth(colWidths,colId,1)" in measurefit
               and 'col.style.width="1px"' in measurefit,
           measurefit[:500] if measurefit else "missing measureAutoFitColumnWidth")
    report("measurement reads content via _cellContentScrollWidth (chip-aware: max of cell + children scrollWidth, fixes vibes/moods/themes)",
           bool(measurefit) and "_cellContentScrollWidth" in measurefit
               and bool(ccsw) and "scrollWidth" in ccsw and "children" in ccsw,
           ("measurefit="+measurefit[:200]+" | ccsw="+(ccsw or "")[:200]))
    report("autoFitColumn delegates to shared measurement and persists",
           bool(autofit) and "measureAutoFitColumnWidth(colId,COL_MAX_WIDTH)" in autofit
               and "saveColumnLayout(activeProfile())" in autofit,
           autofit[:400] if autofit else "missing autoFitColumn")
    report("autoFitAllVisible exists and caps initial measured widths via clampInitialWidth",
           bool(autofitall) and "measureAutoFitColumnWidth(colId,COL_MAX_WIDTH)" in autofitall
               and "clampInitialWidth(Math.max(measured,colAutoFitFloor(colId)),cap,COL_MIN_WIDTH)" in autofitall
               and "saveColumnLayout(activeProfile())" in autofitall,
           autofitall[:500] if autofitall else "missing autoFitAllVisible")

    # rAF throttle: _applyResizeFrame applies width to ONE <col> at most once per
    # frame — O(1), never a renderTable in the resize path.
    report("onResize is rAF-throttled via _applyResizeFrame",
           "requestAnimationFrame(_applyResizeFrame)" in ui and "renderTable(" not in (onresize or ""),
           "resize move loop not rAF-throttled")
    report("_applyResizeFrame applies width to a single <col> (O(1))",
           bool(applyframe) and "col[data-col-id=" in applyframe and "renderTable(" not in applyframe,
           applyframe[:240] if applyframe else "missing _applyResizeFrame")
    report("COL_MIN_WIDTH is 20",
           "const COL_MIN_WIDTH=20" in ui, "COL_MIN_WIDTH not 20")


# ── Issues 8: sort arrow / column-width architecture contracts ──────────────
def test_i8_sort_arrow_direction_alignment():
    """Issues 8 #3: sorted data direction and header icon direction use the same
    state.sortDirection convention: ascending values increase down-column and show ▲;
    descending values decrease and show ▼."""
    ui = UI_PATH.read_text(encoding="utf-8")
    sort = extract_function(ui, "applySort")
    render = extract_function(ui, "renderTable")
    report("applySort maps asc to positive comparator direction",
           bool(sort) and 'const dir=state.sortDirection==="asc"?1:-1' in sort,
           sort[:300] if sort else "missing applySort")
    report("applySort uses comparator * dir for text and numeric sorts",
           bool(sort) and "return(va-vb)*dir" in sort and 'localeCompare(vb||"")*dir' in sort,
           sort[:700] if sort else "missing applySort")
    report("renderTable maps asc to ▲ and desc to ▼",
           bool(render) and 'const arrow=sorted?(state.sortDirection==="asc"?"▲":"▼"):""' in render,
           render[:700] if render else "missing renderTable")


def test_i8_column_width_invariants():
    """Issues 8 defensive column-width contracts: sorting must never reset
    user widths; the first-load auto-fit is gated to loadColumnLayout only; and
    every width mutation keeps the fixed-layout table width authoritative."""
    ui = UI_PATH.read_text(encoding="utf-8")

    def call_count(name):
        count = 0
        for m in re.finditer(r'\b' + re.escape(name) + r'\s*\(', ui):
            prefix = ui[max(0, m.start() - 40):m.start()]
            if re.search(r'function\s+$', prefix):
                continue
            count += 1
        return count

    sort = extract_function(ui, "doSort")
    load = extract_function(ui, "loadColumnLayout")
    render = extract_function(ui, "renderTable")
    applyframe = extract_function(ui, "_applyResizeFrame")
    autofit = extract_function(ui, "autoFitColumn")
    measurefit = extract_function(ui, "measureAutoFitColumnWidth")
    ccsw = extract_function(ui, "_cellContentScrollWidth")
    start = extract_function(ui, "startResize")
    stop = extract_function(ui, "stopResize")

    # Sort changes only sort state + repaint; it must not reload layouts or run
    # content-width auto-fit, or user-resized widths appear to "randomly" reset.
    report("I8 width invariant: doSort found", bool(sort), "missing doSort")
    report("I8 width invariant: doSort renders without resetting widths",
           bool(sort) and "renderTable()" in sort
               and "autoFitAllVisible" not in sort
               and "loadColumnLayout" not in sort,
           sort[:300] if sort else "missing doSort")

    # The no-saved-layout initializer is allowed exactly once: inside
    # loadColumnLayout, after saved-width detection. renderTable/doSort must not
    # trigger it.
    auto_fit_calls = call_count("autoFitAllVisible")
    report("I8 width invariant: autoFitAllVisible has exactly one call site",
           auto_fit_calls == 1, f"found {auto_fit_calls} call sites")
    report("I8 width invariant: loadColumnLayout gates the one-time initial auto-fit",
           bool(load) and "shouldInitialAutoFit" in load and "autoFitAllVisible(400)" in load,
           load[:700] if load else "missing loadColumnLayout")
    report("I8 width invariant: renderTable never calls autoFitAllVisible",
           bool(render) and "autoFitAllVisible" not in render, render[:300] if render else "missing renderTable")

    # table-layout:fixed only honors <col> widths while the table's own width is
    # kept equal to the visible-column sum. Lock every mutation path that must
    # refresh that explicit table width.
    for fn_name, body in (("renderTable", render), ("_applyResizeFrame", applyframe), ("autoFitColumn", autofit)):
        report(f"I8 width invariant: {fn_name} calls applyTableWidth()",
               bool(body) and "applyTableWidth()" in body,
               body[:300] if body else f"missing {fn_name}")

    # Auto-fit must measure chip columns by child scrollWidth, not only td.scrollWidth.
    report("I8 width invariant: measureAutoFitColumnWidth uses _cellContentScrollWidth",
           bool(measurefit) and "_cellContentScrollWidth" in measurefit,
           measurefit[:300] if measurefit else "missing measureAutoFitColumnWidth")
    report("I8 width invariant: _cellContentScrollWidth reads scrollWidth over children",
           bool(ccsw) and "scrollWidth" in ccsw and "children" in ccsw,
           ccsw[:240] if ccsw else "missing _cellContentScrollWidth")

    # Resize starts from a draggable <th>, so the handle gesture must disarm it
    # until mouseup; otherwise native DnD can steal the drag.
    report("I8 width invariant: startResize disarms th.draggable=false",
           bool(start) and ".draggable=false" in start,
           start[:360] if start else "missing startResize")
    report("I8 width invariant: stopResize restores th.draggable",
           bool(stop) and ".draggable=!!" in stop,
           stop[:360] if stop else "missing stopResize")

    report("I8 width invariant: COL_MIN_WIDTH is 20",
           "const COL_MIN_WIDTH=20" in ui, "COL_MIN_WIDTH not 20")


# ── Issues 8 Milestone B: central state.drag + all reorders (#1/#8) ────────
def test_i8_central_drag_state_reorders():
    ui = UI_PATH.read_text(encoding="utf-8")

    # The three scattered drag fields are gone; state.drag is the single source.
    report("state.dragColumnId field removed",
           "state.dragColumnId" not in ui, "state.dragColumnId still referenced")
    report("state.sidebarDrag field removed",
           "state.sidebarDrag" not in ui, "state.sidebarDrag still referenced")
    report("state.chartConfigDrag field removed",
           "state.chartConfigDrag" not in ui, "state.chartConfigDrag still referenced")
    report("central state.drag field present",
           "drag:null" in ui, "no drag:null in state")

    # col-reorder drop routes through moveInArray (no inline splice) and applies
    # the reorder IN-PLACE via reorderColumnsDOM — NO full renderTable (the 1511-row
    # innerHTML rebuild was the #1 drop-time hitch).
    drop = extract_function(ui, "onColDrop")
    report("onColDrop routes reorder through moveInArray(state.columnOrder, …)",
           bool(drop) and "moveInArray(state.columnOrder" in drop, (drop or "")[:240])
    report("onColDrop no longer does an inline splice",
           bool(drop) and "splice" not in drop, (drop or "")[:240])
    report("onColDrop applies the reorder in-place via reorderColumnsDOM",
           bool(drop) and "reorderColumnsDOM(" in drop, (drop or "")[:240])
    report("onColDrop does NOT call renderTable (in-place reorder, perf #1)",
           bool(drop) and "renderTable(" not in drop, (drop or "")[:240])

    # reorderColumnsDOM physically MOVES existing <col>/<th>/<td> nodes (no innerHTML
    # rebuild, no string parse) — the perf fix for the #1 freeze.
    rcd = extract_function(ui, "reorderColumnsDOM")
    report("reorderColumnsDOM defined (in-place column mover)",
           bool(rcd), "missing reorderColumnsDOM")
    report("reorderColumnsDOM moves existing nodes (appendChild), no innerHTML rebuild",
           bool(rcd) and "appendChild" in rcd and "innerHTML" not in rcd, (rcd or "")[:240])

    # Sidebar drops do NOT rebuild the 1500-row table (#8 freeze fix): each does
    # one model mutation + one SCOPED rAF render (renderSidebar only).
    for fn, scoped in (("onSidebarChartDrop", "renderSidebar"),
                       ("onSidebarVibeDrop", "renderSidebar")):
        body = extract_function(ui, fn)
        report(fn + " no longer calls renderTable()",
               bool(body) and "renderTable(" not in body, (body or "")[:200])
        report(fn + " renders only its scoped surface (" + scoped + ") via rAF",
               bool(body) and ("requestAnimationFrame(" + scoped + ")") in body and "shouldRenderDuringDrag(" in body,
               (body or "")[:200])
    # #E: chart-config reorder also live-updates the sidebar (the shared
    # CHART_CATEGORIES order model) — renderSidebar is cheap; still NO renderTable.
    ccdrop = extract_function(ui, "onChartConfigDrop")
    report("onChartConfigDrop no longer calls renderTable()",
           bool(ccdrop) and "renderTable(" not in ccdrop, (ccdrop or "")[:200])
    report("onChartConfigDrop re-renders the settings list via rAF (#8)",
            bool(ccdrop) and "renderSettingsModal" in ccdrop and "requestAnimationFrame(" in ccdrop and "shouldRenderDuringDrag(" in ccdrop,
            (ccdrop or "")[:200])
    report("onChartConfigDrop live-updates the sidebar via renderSidebar (#E)",
           bool(ccdrop) and "requestAnimationFrame(renderSidebar)" in ccdrop, (ccdrop or "")[:200])

    # Section-scoping preserved for sidebar-chart and chart-config drops.
    for fn in ("onSidebarChartDrop", "onChartConfigDrop"):
        body = extract_function(ui, fn)
        report(fn + " keeps section-scoping (sectionId guard)",
               bool(body) and "sectionId" in body, (body or "")[:200])

    # dataTransfer MIME keys are set per kind (Phase 3d) so Milestone C's
    # dispatcher can self-describe payloads.
    for mime in ("application/x-lv-col", "application/x-lv-chart",
                 "application/x-lv-vibe", "application/x-lv-chartcfg"):
        report("MIME key " + mime + " is set on dragstart", mime in ui, "missing " + mime)

    # Sidebar/chart-config persistence flows through the shared coalesced queue
    # (not a one-off fetch inside the handler).
    scc = extract_function(ui, "saveChartConfig")
    sso = extract_function(ui, "saveSidebarOrder")
    report("saveChartConfig enqueues via the drag-persist queue",
           bool(scc) and "enqueueDragPersistence(_dragPersistQueue" in scc, (scc or "")[:200])
    report("saveSidebarOrder enqueues via the drag-persist queue",
           bool(sso) and "enqueueDragPersistence(_dragPersistQueue" in sso, (sso or "")[:200])

    # shouldRenderDuringDrag exists and is the pure anti-freeze gate.
    report("shouldRenderDuringDrag pure gate defined",
           bool(extract_function(ui, "shouldRenderDuringDrag")), "missing shouldRenderDuringDrag")


# ── Issues 8 Milestone C: drop dispatch isolation + selection/scroll (#5/#17/#18) ─
def test_i8_drop_dispatch_selection():
    ui = UI_PATH.read_text(encoding="utf-8")

    # Single drop dispatcher: dragKindFromDataTransfer + shouldAcceptDrop exist
    # and are consulted by the drop handlers (R-B/R-C).
    dk = extract_function(ui, "dragKindFromDataTransfer")
    sa = extract_function(ui, "shouldAcceptDrop")
    report("dragKindFromDataTransfer pure helper defined", bool(dk), "missing")
    report("shouldAcceptDrop pure helper defined", bool(sa), "missing")
    coldrop = extract_function(ui, "onColDrop")
    report("onColDrop dispatches via dragKindFromDataTransfer + shouldAcceptDrop",
           bool(coldrop) and "dragKindFromDataTransfer(" in coldrop and "shouldAcceptDrop(" in coldrop,
           (coldrop or "")[:240])
    playerdrop = extract_function(ui, "onPlayerDrop")
    report("onPlayerDrop dispatches via dragKindFromDataTransfer + shouldAcceptDrop",
           bool(playerdrop) and "dragKindFromDataTransfer(" in playerdrop and "shouldAcceptDrop(" in playerdrop,
           (playerdrop or "")[:240])
    report("onColDrop stopPropagation once claimed (R-B: no bubble to file intake)",
           bool(coldrop) and "stopPropagation" in coldrop, (coldrop or "")[:240])

    # File intake fires ONLY for native file drops (kind === file-intake).
    m = re.search(r'tableWrap\.addEventListener\("drop",e=>\{.*?\}\);', ui, re.S)
    tw = m.group(0) if m else ""
    report("tableWrap drop gated on dragKindFromDataTransfer==='file-intake' (R-C)",
           'dragKindFromDataTransfer(' in tw and '"file-intake"' in tw, tw[-260:])

    # #5: loadPlayer collapses to single selection; togglePlayTrack delegates.
    load = extract_function(ui, "loadPlayer")
    toggle = extract_function(ui, "togglePlayTrack")
    report("loadPlayer resets selection via setSingleSelection (#5)",
           bool(load) and "setSingleSelection(state,id)" in load, (load or "")[:240])
    report("togglePlayTrack delegates play to loadPlayer",
           bool(toggle) and "loadPlayer(id,{play:true})" in toggle, (toggle or "")[:240])

    # #17: selection is class-only (applySelectionClasses, no renderTable); the
    # scroll target is the LIVE re-queried row; no invalid capitalized nearest survives.
    imm = extract_function(ui, "selectTrackImmediate")
    report("selectTrackImmediate updates selection class-only (#17)",
           bool(imm) and "applySelectionClasses()" in imm and "renderTable()" not in imm, (imm or "")[:240])
    ssel = extract_function(ui, "scrollSelectedIntoView")
    report("scrollSelectedIntoView re-queries a live row + lowercase nearest",
           bool(ssel) and "querySelector" in ssel and '{block:"nearest"}' in ssel, (ssel or "")[:240])
    report('no invalid block:"Nearest" scroll survives anywhere',
           'scrollIntoView({block:"Nearest"' not in ui and '{block:"Nearest"}' not in ui,
           "a block:Nearest literal survives")

    # #18: selectTrack uses an AbortController + monotonic generation token.
    sel = extract_function(ui, "selectTrack")
    report("selectTrack bumps a generation token on each call (#18)",
           bool(sel) and "_selectionGen" in sel, (sel or "")[:240])
    report("selectTrack aborts prior in-flight fetches via AbortController (#18)",
           bool(sel) and "AbortController" in sel and ".abort()" in sel, (sel or "")[:240])
    report("selectTrack gates resolutions on the generation token (isSelectionCurrent)",
           bool(sel) and "isSelectionCurrent(" in sel, (sel or "")[:240])
    report("isSelectionCurrent pure predicate defined",
           bool(extract_function(ui, "isSelectionCurrent")), "missing isSelectionCurrent")


# ── Issues 8 Phase 2: live insertion gap + player drop outline ────────────
def test_i8_phase2_drop_affordances():
    ui = UI_PATH.read_text(encoding="utf-8")

    # Pure insertion-index helpers exist (eval-tested in test_ui_drag_drop_model.js).
    report("insertionIndex pure helper defined",
           bool(extract_function(ui, "insertionIndex")), "missing insertionIndex")
    report("reorderByInsertion pure helper defined",
           bool(extract_function(ui, "reorderByInsertion")), "missing reorderByInsertion")

    # Live indicator wired into BOTH reorder dragover surfaces (column headers +
    # the shared sidebar/chart-config list dragover).
    coldrag = extract_function(ui, "onColDragOver")
    report("column dragover renders the live indicator (_renderColDropIndicator)",
           bool(coldrag) and "_renderColDropIndicator(" in coldrag, (coldrag or "")[:200])
    sdrag = extract_function(ui, "onSidebarDragOver")
    report("sidebar/config dragover renders the live indicator (_renderListDropIndicator)",
           bool(sdrag) and "_renderListDropIndicator(" in sdrag, (sdrag or "")[:200])

    # All FOUR reorder drops clear the indicator on drop.
    for fn, clearer in (("onColDrop", "_clearColDropIndicator"),
                        ("onSidebarChartDrop", "_clearListDropIndicator"),
                        ("onSidebarVibeDrop", "_clearListDropIndicator"),
                        ("onChartConfigDrop", "_clearListDropIndicator")):
        body = extract_function(ui, fn)
        report(fn + " clears the live indicator on drop",
               bool(body) and (clearer + "(") in body, (body or "")[:160])

    # Player drop affordance: a SEPARATE dotted outline (not the list indicator).
    over = extract_function(ui, "onPlayerDragOver")
    drop = extract_function(ui, "onPlayerDrop")
    report("player section has a dragover handler toggling drop-target",
           'id="playerSection" ondragover="onPlayerDragOver' in ui
               and bool(over) and "drop-target" in over,
           "player dragover affordance not wired")
    report("player affordance is its own outline, not the list insertion indicator",
           bool(over) and "_renderListDropIndicator" not in over and "_renderColDropIndicator" not in over,
           "player wiring reuses insertion indicator (should be separate outline)")
    report("onPlayerDrop clears the drop-target affordance",
           bool(drop) and "drop-target" in drop, (drop or "")[:160])
    report("player drop-target CSS (dotted outline) present",
           ".player-section.drop-target" in ui and "outline" in ui, "missing player drop outline CSS")

    # row→player / file-intake must NOT carry the reorder insertion indicator.
    rowdrop = extract_function(ui, "onPlayerDrop")
    report("row→player path does not use the reorder insertion indicator",
           bool(rowdrop) and "_renderListDropIndicator" not in rowdrop
               and "_renderColDropIndicator" not in rowdrop,
           "row→player leaks reorder indicator")


# ── Issues 7 S3/S4/S5: chart/vibe sidebar config + order persistence ──────
def test_i7_chart_vibe_order_config_contracts():
    ui = UI_PATH.read_text(encoding="utf-8")

    # API loaders/savers exist and use the local-only endpoints.
    for fn, endpoint in (("loadChartConfig", "/api/chart-config"), ("saveChartConfig", "/api/chart-config"), ("loadSidebarOrders", "/api/sidebar-order"), ("saveSidebarOrder", "/api/sidebar-order")):
        body = extract_function(ui, fn)
        report(f"{fn} helper defined", bool(body), f"missing {fn}")
        report(f"{fn} uses {endpoint}", bool(body) and endpoint in body, body[:240] if body else "missing")

    # Settings renders a chart configuration section, grouped by source/provider,
    # and the chart rows are draggable/removable/addable.
    settings = extract_function(ui, "renderSettingsModal")
    report("Settings modal includes Chart Configuration section",
           bool(settings) and "Chart Configuration" in settings and "renderChartConfigSettings" in settings,
           settings[:400] if settings else "missing")
    rcc = extract_function(ui, "renderChartConfigSettings")
    report("renderChartConfigSettings helper defined", bool(rcc), "missing helper")
    report("chart config rows are draggable within sections",
           bool(rcc) and 'draggable="true"' in rcc and "onChartConfigDrop" in rcc, rcc[:500] if rcc else "missing")
    report("chart config can remove and add available charts",
           bool(rcc) and "removeChartFromConfig" in rcc and "addChartToConfig" in rcc, rcc[:500] if rcc else "missing")
    report("chart config rows use spacing classes for icon/label/remove button",
           bool(rcc) and "chart-config-drag" in rcc and "chart-config-label" in rcc
               and "chart-config-list" in rcc,
           rcc[:700] if rcc else "missing")
    report("chart config provider cards have padded card class",
           bool(rcc) and "mik-write-section chart-config-provider" in rcc and "chart-config-add" in rcc,
           rcc[:700] if rcc else "missing")
    report("chart config no longer renders per-chart item counts",
           bool(rcc) and "trackIds||[]).length" not in rcc and "trackIds || []" not in rcc,
           rcc[:900] if rcc else "missing")
    report("chart config CSS provides row gap/padding and provider padding",
           ".chart-config-provider{padding:" in ui and ".chart-config-row{position:relative;display:flex;align-items:center;gap:" in ui
               and ".chart-config-row .pane-action-btn" in ui,
           "chart config spacing CSS missing")
    if settings:
        report("Settings order puts Vibes Management before Chart Configuration",
               settings.find("Vibes Management") >= 0 and settings.find("Chart Configuration") >= 0
                   and settings.find("Vibes Management") < settings.find("Chart Configuration"),
               settings[:1200])
    report("chart config save posts after reorder/add/remove",
           "saveChartConfig()" in ui and "onChartConfigDrop" in ui, "saveChartConfig wiring missing")

    # Discover sidebar chart children and Library vibe views are draggable and save
    # through the sidebar-order endpoint after drop.
    sidebar = extract_function(ui, "renderSidebar")
    report("Discover sidebar chart items are draggable",
           bool(sidebar) and "onSidebarChartDrop" in sidebar and 'data-chart="' in sidebar and 'draggable="true"' in sidebar,
           sidebar[:700] if sidebar else "missing")
    report("Library sidebar vibe items are draggable",
           bool(sidebar) and "onSidebarVibeDrop" in sidebar and 'data-view="' in sidebar and 'draggable="true"' in sidebar,
           sidebar[:700] if sidebar else "missing")
    report("renderSidebar uses ordered chart categories/charts",
           bool(sidebar) and "orderedChartCategories()" in sidebar and "orderedChartsForCategory" in sidebar,
           sidebar[:700] if sidebar else "missing")
    report("renderSidebar uses ordered enabled vibes",
           bool(sidebar) and "orderedEnabledVibes()" in sidebar, sidebar[:700] if sidebar else "missing")

    for fn in ("onSidebarChartDrop", "onSidebarVibeDrop"):
        body = extract_function(ui, fn)
        report(f"{fn} helper defined", bool(body), f"missing {fn}")
        report(f"{fn} persists via saveSidebarOrder", bool(body) and "saveSidebarOrder(" in body, body[:300] if body else "missing")

    # Boot loads persisted config/order after charts/vibes are available.
    boot = extract_function(ui, "boot")
    report("boot loads chart config and sidebar orders",
           bool(boot) and "loadChartConfig()" in boot and "loadSidebarOrders()" in boot,
           boot)


# ── Issues 7 S6/S11/S12: playback race, player drop, vibe gradients ─────────
def test_i7_playback_drop_and_vibe_gradient_contracts():
    ui = UI_PATH.read_text(encoding="utf-8")
    load = extract_function(ui, "loadPlayer")
    toggle_track = extract_function(ui, "togglePlayTrack")
    drop = extract_function(ui, "onPlayerDrop")
    overflow = extract_function(ui, "checkPlayerVibeOverflow")
    report("loadPlayer accepts explicit options argument",
           bool(load) and re.search(r'function\s+loadPlayer\(id,opts\)', load) is not None,
           load)
    report("loadPlayer supports explicit play override for row play button",
           bool(load) and "opts.play===true" in load and "autoPlayDecision" in load,
           load)
    report("row play different-track path calls loadPlayer with play:true",
           bool(toggle_track) and "loadPlayer(id,{play:true})" in toggle_track,
           toggle_track)
    report("row play different-track path does not double-toggle after loadPlayer",
           bool(toggle_track) and "loadPlayer(id);togglePlay()" not in toggle_track,
           toggle_track)
    report("player drop handler only loads track from dataTransfer (no fetch/network)",
           bool(drop) and "dataTransfer.getData(\"text/track-id\")" in drop and "fetch(" not in drop,
           drop)
    report("player vibe gradients are gated by real overflow before edge classes",
           bool(overflow) and "const canOverflow" in overflow and "canOverflow&&" in overflow,
           overflow)
    # Right-pane analysis (Meaning/Mood/etc.) must populate when a track is
    # PLAYED or the pane OPENED — not only on a row click (which left it as "—").
    report("loadPlayer fetches the track's analysis on load (ensureTrackDetail)",
           bool(load) and "ensureTrackDetail(" in load, load[:300] if load else "missing loadPlayer")
    etd = extract_function(ui, "ensureTrackDetail")
    report("ensureTrackDetail defined + idempotent (__placeholder + __detailFetching guards)",
           bool(etd) and "__placeholder" in etd and "__detailFetching" in etd
           and "finally{t.__detailFetching=false}" in etd, etd[:300] if etd else "missing ensureTrackDetail")
    top = extract_function(ui, "toggleRightPane")
    report("toggleRightPane populates detail for the pane track when it opens",
           bool(top) and "ensureTrackDetail(" in top and "state.rightPaneOpen" in top,
           top[:300] if top else "missing toggleRightPane")


def test_vibe_chip_colors_complete():
    """Every DEFAULT vibe must have a .vibe-chip.v-<Name>{background:…} rule.
    Chips render dark text (--tag-text #111) on a light background; a vibe with
    no background rule falls back to transparent and is unreadable in dark mode
    (the Romantic-on-black regression). Cross-checks ORIGINAL_DEFAULTS names
    against the chip CSS so a renamed/added vibe can't silently lose its color."""
    ui = UI_PATH.read_text(encoding="utf-8")
    # ORIGINAL_DEFAULTS=[{...,name:"..."},…] — scope to the array's own close
    # (\n] on its own line; the per-entry tags:["…"] `]` is inline, not matched).
    start = ui.find("ORIGINAL_DEFAULTS")
    end = ui.find("\n]", start)
    block = ui[start:end] if end > start else ""
    names = re.findall(r'name:"([^"]+)"', block)
    report("ORIGINAL_DEFAULTS default vibe names found", len(names) >= 8, str(names))
    missing = []
    for nm in names:
        cls = "v-" + nm.replace(" ", "-")
        if not re.search(r'\.vibe-chip\.' + re.escape(cls) + r'\{[^}]*background:', ui):
            missing.append(nm)
    report("every default vibe has a .vibe-chip background rule",
           not missing, ("missing chip bg for: " + ", ".join(missing)) if missing else "")


# ── Issues 7 S8/S9: row menu toggle/position + instant selection ─────────────
def test_i7_row_menu_toggle_and_instant_selection():
    ui = UI_PATH.read_text(encoding="utf-8")
    immediate = extract_function(ui, "selectTrackImmediate")
    report("selectTrackImmediate helper exists for synchronous row highlight", bool(immediate), "missing helper")
    # #17: selectTrackImmediate is synchronous (no await) and updates selection
    # CLASS-ONLY (applySelectionClasses) — no full renderTable (the old freeze /
    # detached-row cause). The async enrichment still happens in selectTrack.
    report("selectTrackImmediate is sync + class-only (applySelectionClasses, no renderTable, #17)",
           bool(immediate) and "applySelectionClasses()" in immediate and "renderTable()" not in immediate and "await" not in immediate,
           immediate)
    select = extract_function(ui, "selectTrack")
    report("selectTrack delegates first to selectTrackImmediate",
           bool(select) and re.search(r'const\s+t\s*=\s*selectTrackImmediate\(id,e\)', select) is not None,
           select)
    open_row = extract_function(ui, "openRowMenu")
    report("openRowMenu has same-button close toggle",
           bool(open_row) and "state.actionsMenuTrackId===id" in open_row and "classList.contains(\"open\")" in open_row and "return" in open_row,
           open_row)
    report("openRowMenu captures button rect before re-render selection",
           bool(open_row) and open_row.find("getBoundingClientRect()") >= 0 and open_row.find("getBoundingClientRect()") < open_row.find("selectTrackImmediate"),
           open_row)
    report("openRowMenu selects row synchronously before opening menu",
           bool(open_row) and "selectTrackImmediate(id,null)" in open_row and "openBatchMenu" in open_row,
           open_row)


# ── Issues 7 S13: custom-vibe prefix-group semantics ──────────────────────────
def test_i7_custom_vibe_prefix_group_wiring():
    ui = UI_PATH.read_text(encoding="utf-8")
    helper = extract_function(ui, "customVibeMatchesAtomicTags")
    report("customVibeMatchesAtomicTags helper defined", bool(helper), "missing helper")
    report("customVibeMatchesAtomicTags groups by prefix before first underscore",
           bool(helper) and "indexOf(\"_\")" in helper and "slice(0,i)" in helper, helper)
    report("customVibeMatchesAtomicTags ORs within additive groups and ANDs across groups",
           bool(helper) and "Object.keys(addGroups).every" in helper and ".some(tag=>at.has(tag))" in helper, helper)
    report("customVibeMatchesAtomicTags applies grouped exclusions as NOT",
           bool(helper) and "Object.keys(exGroups).every" in helper and "!exGroups[k].some" in helper, helper)
    vmt = extract_function(ui, "vibeMatchesTrack")
    report("custom vibe branch delegates to customVibeMatchesAtomicTags",
           bool(vmt) and "customVibeMatchesAtomicTags(vibe.tags||[],vibe.excludeTags||[],track.atomic_tags||[])" in vmt,
           vmt)


# ── F1: async concurrency-limited chart metadata enrichment (Pass 6 §3.x) ───────
def test_f1_async_chart_metadata_enrich():
    """F1 (Pass 6 §3.x — Chart tracks async metadata load): opening a chart
    async-loads metadata for ALL its tracks — cache-first, concurrency-limited
    (small fan-out, ~3–4, because the analysis cap is ~10k/day), and 429/402-
    aware (STOP fanning out + surface a gentle quota status; no retry-storm).
    Chart renders immediately from fixtures, then enriches progressively
    (C-ASYNC). Wiring/source contract — the progressive load is manual smoke."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # A small concurrency-limit constant (the quota-aware fan-out cap).
    cm = re.search(r'const\s+CHART_ENRICH_CONCURRENCY\s*=\s*(\d+)\s*;', ui)
    report("CHART_ENRICH_CONCURRENCY constant defined", cm is not None, "no limit constant")
    if cm:
        n = int(cm.group(1))
        report("CHART_ENRICH_CONCURRENCY is a small fan-out (2–6)",
               2 <= n <= 6, f"got {n}")

    # An in-memory cache, keyed by identity (isrc/commontrack_id), so repeats are
    # cache-first (no re-fan-out).
    report("in-memory chart meta cache present (_chartMetaCache)",
           re.search(r'_chartMetaCache\s*=\s*\{\}', ui) is not None, "no _chartMetaCache")
    report("chartMetaCacheKey helper keys by isrc then commontrack_id",
           bool(extract_function(ui, "chartMetaCacheKey"))
           and '"isrc:"' in (extract_function(ui, "chartMetaCacheKey") or "")
           and '"cid:"' in (extract_function(ui, "chartMetaCacheKey") or ""),
           "no identity-keyed cache key fn")

    # The concurrency-limited enrichment loop exists.
    enrich = extract_function(ui, "enrichChartTracks")
    report("enrichChartTracks function defined", bool(enrich), "no enrichChartTracks")
    if enrich:
        report("enrichChartTracks fans out CHART_ENRICH_CONCURRENCY workers",
               "CHART_ENRICH_CONCURRENCY" in enrich and "Promise.all" in enrich, enrich[:200])
        # Cache-first: it skips tracks already in the cache.
        report("enrichChartTracks is cache-first (skips cached keys)",
               "_chartMetaCache[" in enrich and "chartMetaCacheKey(" in enrich, enrich[:260])

    # 429/402 awareness: the fetch stops fanning out (sets a paused flag) on a
    # quota response. No retry-storm.
    fcm = extract_function(ui, "fetchChartTrackMeta")
    report("fetchChartTrackMeta helper defined", bool(fcm), "no fetchChartTrackMeta")
    if fcm:
        report("fetchChartTrackMeta checks HTTP 429",
               "429" in fcm, fcm[:200])
        report("fetchChartTrackMeta checks HTTP 402 (quota)",
               "402" in fcm, fcm[:200])
        report("fetchChartTrackMeta sets a paused flag on quota",
               "_chartEnrichPaused=true" in fcm, fcm[:200])
    report("a paused flag exists for quota stop", "_chartEnrichPaused" in ui, "no _chartEnrichPaused")
    # The loop honors the paused flag (stops fanning out, no retry-storm).
    report("enrichChartTracks honors the paused flag (breaks/returns)",
           bool(enrich) and "_chartEnrichPaused" in enrich, enrich[:300])

    # A gentle quota status is surfaced to the user.
    report("quota status string present",
           re.search(r'metadata enrichment paused \(quota\)', ui) is not None,
           "no quota status string")
    report("showChartEnrichStatus surfaces the quota status",
           bool(extract_function(ui, "showChartEnrichStatus")), "no showChartEnrichStatus")

    # Opening a chart triggers the enrichment loop (C-ASYNC: optimistic paint
    # first, then enrich). setChart is the chart-open hook.
    sc = extract_function(ui, "setChart")
    report("setChart triggers enrichChartTracks on chart open",
           bool(sc) and "enrichChartTracks()" in sc, sc)


# ── F2: chart track in library uses local id3/metadata (Pass 6 §3.x) ───────────
def test_f2_chart_library_merge():
    """F2 (Pass 6 §3.x — Chart tracks library-data priority): a chart track
    present in the local library is rendered with the local file's id3/metadata
    (and play button) while RETAINING chart_position. Library data wins over
    chart-API data for shared fields. Wiring/source contract — the merge MATH is
    unit-tested in tests/test_ui_chart_vibe_filters.js."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Pure merge fn (the unit-tested single source of truth).
    report("mergeChartWithLibrary pure fn defined",
           bool(extract_function(ui, "mergeChartWithLibrary")), "no mergeChartWithLibrary")
    mfn = extract_function(ui, "mergeChartWithLibrary")
    report("mergeChartWithLibrary keeps chart_position",
           bool(mfn) and "chart_position" in mfn, mfn[:200])

    # Identity lookup against the local library (ISRC first, then commontrack_id).
    fnd = extract_function(ui, "findLibraryMatchForChart")
    report("findLibraryMatchForChart helper defined", bool(fnd), "no findLibraryMatchForChart")
    if fnd:
        report("findLibraryMatchForChart matches by ISRC first",
               "isrc" in fnd, fnd[:200])
        report("findLibraryMatchForChart falls back to commontrack_id",
               "commontrack_id" in fnd, fnd[:200])

    # The merge is wired into the chart→row path so displayed chart rows carry
    # library data. getTrackById resolves chart tracks through the merge.
    gbi = extract_function(ui, "getTrackById")
    report("getTrackById routes chart tracks through mergeChartWithLibrary",
           bool(gbi) and "mergeChartWithLibrary(" in gbi, gbi[:260])

    # chart_position is attached to displayed chart rows (the merge preserves it;
    # the Position column still resolves via posMap[id]).
    gav = extract_function(ui, "getActiveViewTracks")
    report("getActiveViewTracks attaches chart_position to discover rows",
           bool(gav) and "chart_position" in gav, gav[:300])

    # A merged chart row carries the library file_path, so it must be playable:
    # hasRealAudioFile no longer REQUIRES isLibraryTrack (a real file_path is
    # enough — plain chart tracks have no file_path, so they stay non-playable).
    hra = extract_function(ui, "hasRealAudioFile")
    report("hasRealAudioFile accepts a real file_path (no isLibraryTrack requirement)",
           bool(hra) and "isLibraryTrack" not in hra and "file_path" in hra, hra)


# ── F3: vibe filter on vibe views (supersedes Pass 3 suppression) ──────────────
def test_f3_vibe_filter_on_vibe_views():
    """F3 (Pass 6 §3.x — Vibe filter on vibe views): vibe views now SHOW the vibe
    filter (Pass 3 suppression removed). The filter EXCLUDES the current vibe
    from its options, and a track passes iff it matches the current vibe AND at
    least one selected other vibe. The match MATH is unit-tested in
    tests/test_ui_chart_vibe_filters.js (vibeFilterMatch)."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # The Pass 3 suppression of the vibes filter on vibe views is GONE.
    report("vibes filter no longer suppressed on vibe views",
           'def.id==="vibes"&&state.headerTab==="library"&&state.activeView!=="all"&&state.activeView!=="queue"'
           not in ui, "Pass 3 suppression still present")

    # Pure match fn (currentVibe AND selected.some(other)).
    report("vibeFilterMatch pure fn defined",
           bool(extract_function(ui, "vibeFilterMatch")), "no vibeFilterMatch")

    # The vibes filter delegates its match to the pure fn. (Require `options:` so
    # we match the FILTER_DEFS entry, not the ALL_COLUMNS column def of the same id.)
    vibes_def = re.search(r'\{id:"vibes",label:"Vibes",options:[^}]*\}', ui)
    report("vibes FILTER_DEF entry found", vibes_def is not None, "no vibes filter def with options:")
    if vibes_def:
        vd = vibes_def.group(0)
        report("vibes filter match delegates to vibeFilterMatch",
               "vibeFilterMatch(" in vd, vd[:200])

    # Current-vibe awareness + option exclusion on vibe views.
    report("currentVibeForFilter helper defined",
           bool(extract_function(ui, "currentVibeForFilter")), "no currentVibeForFilter")
    report("vibeFilterOptions helper defined",
           bool(extract_function(ui, "vibeFilterOptions")), "no vibeFilterOptions")
    vfo = extract_function(ui, "vibeFilterOptions")
    report("vibeFilterOptions excludes the current vibe from options",
           bool(vfo) and "currentVibeForFilter" in vfo, vfo[:200])
    if vibes_def:
        report("vibes filter options delegate to vibeFilterOptions",
               "vibeFilterOptions()" in vibes_def.group(0), vibes_def.group(0)[:200])


# ── F4: ISRC-but-no-lyrics surfaces available metadata (Pass 6 §3.x) ───────────
def test_f4_matched_no_analysis_branch():
    """F4 (Pass 6 §3.x — ISRC-but-no-lyrics): a track matched by ISRC with no
    analysis (status=matched_no_analysis) is rendered with a DISTINCT Track
    Match branch (not the bare no-match —) that surfaces identity, popularity
    (track_rating), and a 'needs analysis' state. Wiring/source contract — the
    endpoint field surface is tested in tests/test_phase3_endpoints.py."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # The distinct branch renderer exists.
    mnah = extract_function(ui, "matchedNoAnalysisHtml")
    report("matchedNoAnalysisHtml helper defined", bool(mnah), "no matchedNoAnalysisHtml")
    if mnah:
        # Surfaces the available fields: identity + popularity + needs-analysis.
        report("matched_no_analysis branch surfaces popularity (track_rating)",
               "track_rating" in mnah, mnah[:200])
        report("matched_no_analysis branch surfaces identity (matched_title/artist)",
               "matched_title" in mnah or "matched_artist" in mnah, mnah[:200])
        report("matched_no_analysis branch surfaces a needs-analysis state",
               "needs analysis".lower() in mnah.lower(), mnah[:300])

    # The Track Match panel routes status=matched_no_analysis to the distinct
    # branch (instead of the bare matchedDisplay/— used for matched/no-match).
    report("Track Match panel has a matched_no_analysis status branch",
           re.search(r'm\.status\s*===\s*"matched_no_analysis"|status==="matched_no_analysis"', ui) is not None,
           "no matched_no_analysis branch in Track Match panel")
    report("matched_no_analysis branch renders via matchedNoAnalysisHtml",
           re.search(r'status\s*===\s*"matched_no_analysis"\)?\s*\?\s*matchedNoAnalysisHtml', ui) is not None
           or "matchedNoAnalysisHtml(t)" in ui,
           "branch not routed to matchedNoAnalysisHtml")
    # The genuine matched/no-match path still uses matchedDisplay (D7 preserved).
    report("non-matched_no_analysis path still renders via matchedDisplay (D7)",
           re.search(r'<span class="label">Matched</span><span class="value">\$\{matchedDisplay\(t\)\}', ui) is not None,
           "matchedDisplay Matched row dropped")


def test_i8_phase12_contrast_tooltip_tabs():
    """Issues 8 loop: WCAG-AA contrast variables, clipped-cell custom tooltip,
    Settings/How-to vertical tabs, and sentinel guards for the freshly verified
    row-selected/separator/per-column-min column fixes."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Contrast variables/foregrounds: avoid the known AA failures without relying
    # on visual inspection. Ratios are computed/report-listed in the task summary.
    report("dark theme muted/dim colors are lightened for AA normal text",
           "--text-muted:#9aa4af" in ui and "--text-dim:#8f98a3" in ui,
           "dark muted/dim not adjusted")
    report("light theme dim + semantic colors are darkened for AA normal text",
           "--text-dim:#606973" in ui and "--accent:#116329" in ui
           and "--accent-blue:#0550ae" in ui and "--warning:#7d4e00" in ui
           and "--danger:#b42318" in ui,
           "light AA palette missing")
    report("component borders use lighter decorative tokens (design: borders not vital, reverted from WCAG 3:1)",
           "--border:#30363d" in ui and "--border:#d0d7de" in ui,
           "border tokens not reverted to lighter decorative values")
    report("accent/danger/warning filled controls use on-color variables (blue unified to green)",
           "--accent-on:#0d1117" in ui
           and "--danger-on:#0d1117" in ui and "--warning-on:#0d1117" in ui
           and "color:var(--accent-on)" in ui
           and "color:var(--danger-on)" in ui and "color:var(--warning-on)" in ui,
           "filled-control on-colors missing")
    report("danger soft badges/tags are reduced to 6% tint for AA colored text",
           ".status-Error{background:rgba(248,81,73,.06);color:var(--danger)}" in ui
           and ".atomic-tag.exclude{cursor:pointer;color:var(--danger);background:rgba(248,81,73,.06)" in ui,
           "danger tint still too strong")

    # Clipped-cell tooltip: single shared custom element, delegated listeners,
    # scrollWidth/clientWidth clipping test, text-column allowlist, chip/icon skip.
    report("single shared cellTooltip element exists",
           'id="cellTooltip"' in ui and 'class="cell-tooltip"' in ui and 'role="tooltip"' in ui,
           "missing shared tooltip element")
    report("custom .cell-tooltip CSS exists with 12px font and pointer-events:none",
           re.search(r'\.cell-tooltip\{[^}]*font-size:12px[^}]*pointer-events:none', ui, re.S) is not None,
           "tooltip CSS missing or can intercept clicks")
    for fn in ("cellTooltipText", "isCellTextClipped", "placeCellTooltip", "showCellTooltip", "hideCellTooltip"):
        report(f"{fn} helper defined", bool(extract_function(ui, fn)), f"missing {fn}")
    clip = extract_function(ui, "isCellTextClipped")
    report("tooltip detects ellipsis clipping via scrollWidth > clientWidth",
           bool(clip) and "scrollWidth>cell.clientWidth+1" in clip,
           clip)
    ctt = extract_function(ui, "cellTooltipText")
    report("tooltip allowlists text columns and skips chip/icon/rating cells",
           bool(ctt) and "TEXT_TOOLTIP_COLS" in ui and "title" in ui and "filePath" in ui
           and ".vibe-chips,.tag-chips,.cover-cell,.play-col-btn,.actions-btn,.rating-widget" in ctt,
           ctt[:400] if ctt else "missing cellTooltipText")
    report("renderTable annotates each td with data-col-id for tooltip filtering",
           'td data-col-id="${c.id}"' in ui,
           "td column id not rendered")
    report("tableWrap delegates tooltip mouseover/mouseout and hides on scroll",
           'tableWrap.addEventListener("mouseover",onTableCellMouseOver)' in ui
           and 'tableWrap.addEventListener("mouseout",onTableCellMouseOut)' in ui
           and 'tableWrap.addEventListener("scroll",hideCellTooltip' in ui,
           "tooltip listeners not delegated")

    # Vertical tab modals: role/tablist structure + exact requested tabs.
    report("modal tab CSS/layout exists",
           ".modal-tab-layout" in ui and ".modal-tablist" in ui and ".modal-tab-panel" in ui,
           "modal tab CSS missing")
    report("modalTabsHtml emits vertical ARIA tabs",
           "role=\"tablist\" aria-orientation=\"vertical\"" in ui
           and "role=\"tab\"" in ui and "role=\"tabpanel\"" in ui,
           "ARIA tab markup missing")
    settings_modal = extract_function(ui, "renderSettingsModal")
    report("settings modal has General / Vibes / Charts tabs in order",
           'id:"general",label:"General"' in settings_modal
           and 'id:"vibes",label:"Vibes"' in settings_modal
           and 'id:"charts",label:"Charts"' in settings_modal
           and settings_modal.find('id:"general",label:"General"') < settings_modal.find('id:"vibes",label:"Vibes"') < settings_modal.find('id:"charts",label:"Charts"'),
           "settings tabs missing or wrong order")
    report("How-to modal has Getting Started / Keyboard Shortcuts / More Help tabs in order",
           'id:"getting-started",label:"Getting Started"' in ui
           and 'id:"keyboard-shortcuts",label:"Keyboard Shortcuts"' in ui
           and 'id:"more-help",label:"More Help"' in ui
           and ui.find('id:"getting-started",label:"Getting Started"') < ui.find('id:"keyboard-shortcuts",label:"Keyboard Shortcuts"') < ui.find('id:"more-help",label:"More Help"'),
           "help tabs missing or wrong order")
    report("tab keyboard handler supports ArrowUp/ArrowDown/Home/End",
           bool(extract_function(ui, "onModalTabKey"))
           and all(k in extract_function(ui, "onModalTabKey") for k in ("ArrowDown", "ArrowUp", "Home", "End")),
           "modal tab keyboard handler incomplete")

    # Phase 13: vertical-tab styling is coherent with the greyscale + green-accent
    # design system (active state uses the green accent, not the prior blue).
    report("active modal tab uses coherent green-accent state (not blue)",
           ".modal-tab.active{color:var(--text);background:var(--accent-soft);box-shadow:inset 2px 0 0 var(--accent)}" in ui
           and ".modal-tab.active{color:var(--text);background:var(--accent-blue-soft);box-shadow:inset 2px 0 0 var(--accent-blue)}" not in ui,
           "active tab styling not coherent green accent")
    report("inactive modal tabs are muted text on a greyscale surface base",
           re.search(r'\.modal-tab\{[^}]*color:var\(--text-muted\)', ui) is not None
           and re.search(r'\.modal-tablist\{[^}]*background:var\(--surface\)', ui) is not None,
           "inactive tab/tablist styling off-brand")

    # Phase 13: chart-config reorder shows a BETWEEN-cards insert marker (a
    # floating pseudo-element bar in the row gap), not a card-border box-shadow.
    report("chart-config drop indicator is a between-cards pseudo-element marker",
           ".chart-config-row.lv-drop-above::before" in ui and ".chart-config-row.lv-drop-below::after" in ui
           and re.search(r'\.chart-config-row\.lv-drop-above::before[^}]*position:absolute', ui) is not None,
           "between-cards drop indicator missing")
    report("chart-config rows anchor the drop marker (position:relative)",
           re.search(r'\.chart-config-row\{[^}]*position:relative', ui) is not None,
           "chart-config-row missing position:relative")
    report("chart-config drop marker decoupled from card-border box-shadow",
           ".chart-config-row.lv-drop-above{box-shadow" not in ui
           and ".chart-config-row.lv-drop-below{box-shadow" not in ui,
           "chart-config drop still uses card-border box-shadow")

    # Phase 13: chart-config drop preserves the Settings scroll position.
    cc_drop = extract_function(ui, "onChartConfigDrop")
    report("chart-config drop preserves panel scrollTop across re-render",
           bool(cc_drop) and "#settingsBody .modal-tab-panels" in cc_drop
           and "scrollTop" in cc_drop and "renderSettingsModal()" in cc_drop,
           (cc_drop or "")[:300])

    # Phase 13: Playback is its own section, no longer nested under Metadata Writeback.
    report("Playback is a separate titled section distinct from Metadata Writeback",
           "<h4>Playback</h4>" in settings_modal and "<h4>Metadata Writeback</h4>" in settings_modal
           and settings_modal.find("<h4>Playback</h4>") > settings_modal.find("<h4>Metadata Writeback</h4>")
           and 'mik-write-section-title">Playback' not in settings_modal,
           "Playback not a separate section")

    # Explicit non-regression sentinels requested in this task.
    report("selected row contrast bump stays at dark .20 / light .14",
           "--row-selected:rgba(63,185,80,.20)" in ui
           and "--row-selected:rgba(26,127,55,.14)" not in ui
           and "--row-selected:rgba(17,99,41,.14)" in ui,
           "selected row contrast bump regressed")
    report("column separator is 70%-height th::after line (design: no header bg distinction, 70% separator)",
           ".table-wrap th::after{content:\"\";position:absolute;right:0;top:15%;bottom:15%;width:1px;background:var(--border)" in ui,
           "separator not 70% th::after")
    report("per-column minimums for fixed columns remain in place (vibes min stays low — resizable)",
           "const COL_MIN_WIDTHS={cover:24,play:16,actions:16}" in ui
           and "function colMinWidth(id)" in ui
           and "vibes" not in "const COL_MIN_WIDTHS={cover:24,play:16,actions:16}",
           "COL_MIN_WIDTHS/colMinWidth missing or vibes wrongly in the min map")
    report("vibes has an auto-fit FLOOR (not a min) so chart-view async vibes start wide but stay resizable",
           "function colAutoFitFloor(id)" in ui and "colAutoFitFloor(colId)" in ui,
           "colAutoFitFloor missing or not used in initial auto-fit")
    report("resize and auto-fit use colMinWidth(id), not only global COL_MIN_WIDTH",
           "nextColumnWidth(d.initialWidth,d.lastX-d.startX,colMinWidth(d.sourceId),COL_MAX_WIDTH)" in ui
           and "autoFitColumnWidth(samples,colDef.label||\"\",colMinWidth(colId),maxWidth)" in ui,
           "colMinWidth not used by resize/autofit")


def test_c1_async_intake_concurrency_and_progressive():
    """C-ASYNC (Task C1): JS fallback intake is concurrency-limited and does
    not block the UI thread. Large batches must not call loadLibrary once per
    resolved track; that caused visible freezes on big drops. The intended shape
    is progressive per-track status inside a bounded runner, then one batched
    library refresh/reconcile after the worker pool drains.
    """
    ui = UI_PATH.read_text(encoding="utf-8")

    # A small, bounded concurrency constant (3–6 in flight) must be declared.
    m = re.search(r"const\s+ADD_CONCURRENCY\s*=\s*([0-9]+)", ui)
    report("ADD_CONCURRENCY limit constant declared", bool(m), "no ADD_CONCURRENCY const")
    if m:
        val = int(m.group(1))
        report("ADD_CONCURRENCY is a sane in-flight cap (3–6)", 3 <= val <= 6, str(val))

    # A shared concurrency-limited runner exists (not N ad-hoc loops).
    report("shared runConcurrentBatch runner is defined",
           re.search(r"async\s+function\s+runConcurrentBatch\s*\(", ui) is not None,
           "no runConcurrentBatch helper")

    # Every fallback intake path uses the runner — i.e. none is a bare serial
    # ``for(...) { ...await... }`` intake loop anymore.
    for fn in ("addTracksClick", "ingestCloudFiles", "ingestDroppedFiles"):
        body = extract_function(ui, fn)
        report(f"{fn} found", bool(body), "function not found")
        report(f"{fn} routes intake through runConcurrentBatch (no bare serial loop)",
               bool(body) and "runConcurrentBatch(" in body,
               (body[:160] if body else "missing"))

    # Progressive status: each per-track worker emits an 'Analyzing i/N — name'
    # status from inside the concurrent worker (not once after the batch).
    atc = extract_function(ui, "addTracksClick")
    report("addTracksClick emits progressive Analyzing i/N status inside the worker",
           bool(atc) and re.search(r'setStatus\("Analyzing "\s*\+\s*\w+\s*\+\s*"/"', atc) is not None,
           (atc[:200] if atc else "missing"))

    # Batch refresh: each intake path updates status per item, but refreshes the
    # library once after the concurrent worker pool drains (not once per track).
    for fn in ("addTracksClick", "ingestCloudFiles", "ingestDroppedFiles"):
        body = extract_function(ui, fn) or ""
        report(f"{fn} avoids per-track loadLibrary refreshes",
               "return loadLibrary(" not in body, (body[:240] if body else "missing"))
        report(f"{fn} performs one batched await loadLibrary() before queue reconciliation",
               "await loadLibrary();" in body and body.find("await loadLibrary();") > body.find("runConcurrentBatch("),
               (body[-500:] if body else "missing"))

    # The serial anti-pattern must be gone from these functions: no bare
    # ``for(...){ ...await... }`` immediately followed by a single loadLibrary.
    for fn in ("addTracksClick", "ingestCloudFiles", "ingestDroppedFiles"):
        body = extract_function(ui, fn) or ""
        serial_then_single = bool(re.search(r"for\s*\([^)]*\)\s*\{[\s\S]*?await[\s\S]*?\}\s*await\s+loadLibrary\(", body))
        report(f"{fn} has no bare serial-for-await + single loadLibrary anti-pattern",
               not serial_then_single, "serial anti-pattern still present")


# ── Issues 8 Phase 9: pywebview regression fixes (A–H) ───────────────────────
def test_i8_phase9_pywebview_fixes():
    ui = UI_PATH.read_text(encoding="utf-8")

    # #B: file-intake overlay has a guaranteed hide path on every exit. The
    # dragCounter counting alone misses "file dragged out of the window".
    report("hideDropOverlay helper defined (#B)",
           "function hideDropOverlay()" in ui, "missing hideDropOverlay")
    hdo = extract_function(ui, "hideDropOverlay")
    report("hideDropOverlay resets counter + flag + overlay class (#B)",
           bool(hdo) and "dragCounter=0" in hdo and "isDraggingOver=false" in hdo
               and 'remove("visible")' in hdo, (hdo or "")[:240])
    report("_dragLeftWindow helper defined (#B)",
           "function _dragLeftWindow(e)" in ui, "missing _dragLeftWindow")
    report("drop handler hides overlay via hideDropOverlay (#B)",
           'addEventListener("drop",e=>{e.preventDefault();hideDropOverlay()' in ui,
           "drop does not hide via hideDropOverlay")
    report("dragend hides overlay (#B)",
           '"drop-target");hideDropOverlay()' in ui, "dragend does not hide overlay")
    report("dragleave hides when the file leaves the window (#B)",
           'if(_dragLeftWindow(e)){hideDropOverlay();return}' in ui,
           "dragleave does not reset on window exit")
    report("window dragleave(blur/pagehide) guarantee the overlay hides (#B)",
           'addEventListener("blur",hideDropOverlay)' in ui
               and 'addEventListener("pagehide",hideDropOverlay)' in ui
               and 'hasFiles(e)&&_dragLeftWindow(e))hideDropOverlay()' in ui,
           "missing window-level hide guards")

    # #C: Escape aborts an in-progress file drag (scoped to the drag state, before
    # menu/modal Escape handling).
    report("Escape aborts an active file drag via hideDropOverlay (#C)",
           'if(e.key==="Escape")' in ui and 'if(state.isDraggingOver){hideDropOverlay();return}' in ui,
           "Escape does not abort file drag")

    # #D: the live insertion-gap renders ONLY where a drop is allowed (same
    # sectionId + kind). isListDropAllowed is the pure, unit-tested predicate.
    ila = extract_function(ui, "isListDropAllowed")
    report("isListDropAllowed pure helper defined (#D)", bool(ila), "missing isListDropAllowed")
    report("isListDropAllowed is DOM-free/state-free (#D)",
           bool(ila) and "document" not in ila and "state." not in ila, (ila or "")[:240])
    report("isListDropAllowed section-scopes sidebar-chart (#D)",
           bool(ila) and 'sidebar-chart' in ila and 'sectionId' in ila, (ila or "")[:240])
    ov = extract_function(ui, "onSidebarDragOver")
    report("onSidebarDragOver gates the indicator via isListDropAllowed (#D)",
           bool(ov) and "isListDropAllowed(" in ov and 'dropEffect="none"' in ov,
           (ov or "")[:240])

    # #G: player empty-state occupies the SAME height as loaded — no jump on load.
    report("empty player rows reserve space (visibility:hidden, not display:none) (#G)",
           '.player-section.empty .player-waveform-row,.player-section.empty .player-title-row,.player-section.empty .player-info-row{visibility:hidden}' in ui,
           "empty rows collapsed (display:none) → height jump")
    report("player-empty is an absolute overlay centered over the reserved rows (#G)",
           'player-empty{display:none;position:absolute;inset:0' in ui,
           "player-empty not an overlay")
    report("player-info-row has a min-height so empty badges can't shrink it (#G)",
           '.player-info-row{min-height:24px}' in ui, "player-info-row missing min-height")
    report("player-section is position:relative (overlay anchor) (#G)",
           '.player-section{position:relative' in ui, "player-section not position:relative")

    # #H: Vibes/Moods/Themes stay single-line; chip children must not shrink so
    # shrink-to-1px auto-fit measures the real chip content width.
    report("table chip containers are single-line (nowrap, scoped to table) (#H)",
           '.table-wrap .vibe-chips,.table-wrap .tag-chips{flex-wrap:nowrap' in ui,
           "chip containers not capped to one line")
    report("table chip children do not flex-shrink (auto-fit measures true chip width)",
           '.table-wrap .vibe-chips>*,.table-wrap .tag-chips>*{flex-shrink:0}' in ui,
           "chip children can still shrink during the 1px auto-fit probe")
    report(".tag-chips still wraps outside the table (#H, no collateral damage)",
           '.tag-chips{display:flex;gap:4px;flex-wrap:wrap' in ui,
           "non-table tag-chips lost its wrap")
    report("initial no-saved layout auto-fits all visible columns at cap 400",
           'autoFitAllVisible(400)' in ui and 'clampInitialWidth(Math.max(measured,colAutoFitFloor(colId)),cap,COL_MIN_WIDTH)' in ui,
           "initial content-width cap path missing")


def test_css_well_formed():
    """CSS well-formedness. An unclosed rule (missing }) makes the browser swallow
    every following rule into one invalid block, silently dropping sidebar/modal
    styling — exactly the WCAG-edit th-rule truncation regression. Lock brace
    balance and that load-bearing rules actually close."""
    ui = UI_PATH.read_text(encoding="utf-8")
    styles = re.findall(r"<style[^>]*>(.*?)</style>", ui, re.S)
    css = "\n".join(styles)
    report("CSS brace balance (each { has a matching })",
           css.count("{") == css.count("}"), "{=%d }=%d" % (css.count("{"), css.count("}")))
    report(".table-wrap th rule is closed (not truncated)",
           re.search(r"\.table-wrap th\{[^}]*text-overflow:ellipsis\}", css) is not None,
           "th rule missing its tail/closing brace")
    report("cover/play/actions/position are non-resizable fixed-content columns",
           ui.count("resizable:false") >= 5, "non-resizable flag missing on fixed columns (cover/play/actions/position/rating)")
    report("resize handle + dblclick gated on resizable (c.resizable!==false)",
           "c.resizable!==false?" in ui, "handle/dblclick not gated on resizable")


def test_i8_preview_player():
    """Preview player contracts: iTunes 30s preview for chart/catalog tracks
    without a local file; library tracks always play full audio; visual
    indicators (amber pill, amber play button, amber waveform) for previews."""
    ui = UI_PATH.read_text(encoding="utf-8")
    canplay = extract_function(ui, "canPlayTrack")
    report("canPlayTrack allows non-local tracks with identity for preview",
           bool(canplay) and "hasRealAudioFile(t)||!!(t&&(t.isrc||(t.artist&&t.title)))" in canplay,
           canplay[:200] if canplay else "missing canPlayTrack")
    load = extract_function(ui, "loadPlayer")
    report("loadPlayer routes non-local tracks to /api/discover/preview",
           bool(load) and "/api/discover/preview" in load and "isPreview" in load,
           load[:300] if load else "missing loadPlayer")
    report("isPreview requires !hasRealAudioFile AND identity (library tracks play full)",
           'isPreview=!hasRealAudioFile(t)&&!!(t.isrc||(t.artist&&t.title))' in ui,
           "isPreview logic missing or wrong")
    report("textual '30s Preview' pill in player title row (colorblind-accessible)",
           'id="playerPreviewLabel"' in ui and "30s Preview" in ui,
           "preview label missing")
    report("amber play button class for preview tracks in rows",
           "preview-track" in ui and "--warning" in ui,
           "preview-track play button styling missing")
    match = extract_function(ui, "findLibraryMatchForChart")
    report("chart-track library match has title+artist fallback (iTunes/Apple tracks)",
           bool(match) and '_norm' in match and 'chartRow.title' in match and 'chartRow.artist' in match,
           match[:300] if match else "missing findLibraryMatchForChart")
    report("scoped row update helper exists (prevents chart-enrichment flicker)",
           "_scopedRowUpdate" in ui and "renderCell" in ui,
           "scoped row update missing")
    wf = extract_function(ui, "renderWaveform")
    report("waveform uses --warning (amber) for preview played bars",
           bool(wf) and "--warning" in wf and "_playedColor" in wf,
           "waveform preview color missing")
    report("player shows textual no-vibes reason (not silent)",
           'noVibeReason' in ui and 'Vibes unavailable' in ui,
           "no-vibes indicator missing")
    report("'Preview' badge removed from badges row (replaced by title-row pill)",
           "badge-preview" not in ui,
           "old badge-preview still present")


def test_t2_playlists_sidebar_category():
    """T2 (Playlists handoff): a sticky Playlists sidebar category rendered on
    ALL tabs, with a `+` icon-only add button behind the category title, a
    per-playlist dropdown offering Edit / Delete / Export playlist /
    Export to-source list / Export files (T7 wired the two T2 disabled
    placeholders + added the to-source item; none are disabled now), a
    persistent create/edit modal whose backdrop click does NOT close, a
    delete-confirm flow for non-empty playlists, and a playlists sidebar-order
    kind. Playlist CRUD uses PATH-based /api/playlists/{id} URLs (NOT the
    ?id= query form that /api/vibes uses)."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Sticky sidebar Playlists category region — a sibling OUTSIDE the
    # .sidebar-nav scroller so it stays pinned while the nav scrolls.
    report("playlists sidebar category region present (data-kind=playlists)",
           'data-kind="playlists"' in ui,
           "missing playlists category region")

    # `+` icon-only add button behind the category title (tooltip New playlist).
    report("playlists + add button present (id=btnAddPlaylist, tooltip)",
           'id="btnAddPlaylist"' in ui and 'New playlist' in ui,
           "missing add-playlist button or tooltip")

    # sidebarOrders carries a playlists kind (future reorder + load path).
    report("state.sidebarOrders has a playlists kind",
           re.search(r"sidebarOrders\s*:\s*\{[^}]*\bplaylists\s*:", ui) is not None,
           "sidebarOrders.playlists missing")

    # loadPlaylists fetches the path-based list endpoint.
    lp = extract_function(ui, "loadPlaylists")
    report("loadPlaylists exists and GETs /api/playlists",
           bool(lp) and "/api/playlists" in lp and "fetch(" in lp,
           lp[:200] if lp else "missing loadPlaylists")

    # T7: all dropdown items are now functional. The two T2 disabled placeholders
    # ("Export files" / "Export playlist") are wired, and a to-source item ships
    # for PART B (the unowned acquisition shopping list).
    for label in ["Edit playlist", "Delete playlist", "Export playlist",
                  "Export to-source list", "Export files"]:
        report(f"playlist dropdown item label present: {label!r}",
               label in ui, f"missing label {label!r}")

    # T7: the Export items are NO LONGER disabled placeholders.
    report("Export menu items no longer disabled (no 'later step' placeholder)",
           'Available in a later step' not in ui,
           "disabled placeholder title still present")
    report("Export menu items wired to handlers (exportPlaylist/exportPlaylistFiles)",
           'exportPlaylist(' in ui and 'exportPlaylistFiles(' in ui,
           "export handler wiring missing")
    # T7: the pure .m3u8 formatter exists (node-tested in test_ui_m3u8_export.js).
    report("m3u8 pure formatter present (formatM3u8Entry + buildM3u8)",
           'function formatM3u8Entry' in ui and 'function buildM3u8' in ui,
           "m3u8 pure fns missing")

    # T8: "Remove duplicates" action item is present in openPlaylistMenu (after a
    # menu-divider separating it from the Export items), wired to a handler that
    # keeps the first occurrence by position — mirrors Traktor.
    opm = extract_function(ui, "openPlaylistMenu")
    report("openPlaylistMenu has a 'Remove duplicates' item label",
           bool(opm) and "Remove duplicates" in opm,
           "Remove duplicates label missing from openPlaylistMenu")
    report("Remove duplicates item wired to removePlaylistDuplicates handler",
           bool(opm) and "removePlaylistDuplicates(" in opm,
           "removePlaylistDuplicates handler wiring missing from openPlaylistMenu")
    report("Remove duplicates sits behind a menu-divider (separated from Export)",
           bool(opm) and "menu-divider" in opm,
           "menu-divider missing before Remove duplicates")

    # Playlist create/edit modal is persistent: backdrop click must NOT close.
    report("playlist edit modal present and marked persistent (backdrop-no-close)",
           'id="modalPlaylistEdit"' in ui and 'data-persistent' in ui,
           "persistent playlist modal missing")

    # Delete-confirm flow checks membership first (path-based tracks endpoint).
    rdp = extract_function(ui, "requestDeletePlaylist")
    report("requestDeletePlaylist checks tracks before deleting",
           bool(rdp) and "/api/playlists/" in rdp and "/tracks" in rdp,
           rdp[:200] if rdp else "missing requestDeletePlaylist")

    # Playlist CRUD uses PATH-based URLs (NOT the ?id= query form vibes uses).
    # The implementation builds the path with encodeURIComponent (safer than a
    # bare template literal), so assert the absence of the query anti-pattern AND
    # the presence of a path build (concatenation or template form).
    report("playlist CRUD uses path-based URLs (no /api/playlists?id= query)",
           "/api/playlists?id=" not in ui and
           ('/api/playlists/"+encodeURIComponent' in ui or
            re.search(r"/api/playlists/\$\{", ui) is not None),
           "playlist URLs not path-based")


def test_t3_playlists_view():
    """T3 (Playlists handoff): a playlist TABLE VIEW activated by
    openPlaylistView(id) via the activeView machinery (activeView="playlist:"+id),
    showing a per-row # position column that is DUPLICATE-SAFE (each member
    carries its own _playlistPosition, NOT a shared {id:pos} posMap), a dedicated
    playlist_views column profile, and member->track resolution keyed on
    file_path. This replaces the T2 openPlaylistView toast stub. Unresolved
    members are omitted (the E-MISSINGFILE badge is a fast-follow)."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # A dedicated playlist_views column profile exists (alongside the other 4).
    report("DEFAULT_COLUMN_LAYOUTS has a playlist_views profile",
           re.search(r"playlist_views\s*:\s*\{", ui) is not None,
           "no playlist_views profile key")

    # profileForView maps a playlist:* activeView -> playlist_views (before the
    # vibe fallback, so a playlist opened from any header tab resolves correctly).
    pfv = extract_function(ui, "profileForView")
    report("profileForView branches playlist:* views -> playlist_views",
           bool(pfv) and '"playlist:"' in pfv and '"playlist_views"' in pfv, pfv)

    # isPlaylistView helper exists (the per-view predicate used for gating).
    report("isPlaylistView helper defined",
           bool(extract_function(ui, "isPlaylistView")), "no isPlaylistView")

    # The # position column is shown for playlist views, not just Discover: the
    # renderTable unshift is gated on a condition broader than headerTab==discover.
    report("# position column unshift covers playlist views (not discover-only)",
           re.search(r"showPosCol\s*=\s*isDiscover\|\|isPlaylistView\(\)", ui) is not None
           and 'if(showPosCol)cols.unshift({id:"position"' in ui,
           "position column still discover-only")

    # The # column is duplicate-safe: it reads a PER-ROW _playlistPosition for
    # playlist views, not the {id:pos} posMap (which cannot hold two positions
    # for one track id).
    report("# position cell renders per-row _playlistPosition for playlist views",
           "isPlaylistView()?t._playlistPosition" in ui,
           "no per-row _playlistPosition in cell render")

    # openPlaylistView activates the view (sets activeView="playlist:"+id, fetches
    # /tracks) -- it is NOT the T2 toast stub.
    opv = extract_function(ui, "openPlaylistView")
    report('openPlaylistView sets activeView="playlist:"+id',
           bool(opv) and '"playlist:"+id' in opv, opv[:200] if opv else "missing openPlaylistView")
    report("openPlaylistView fetches the playlist tracks endpoint",
           bool(opv) and "/tracks" in opv and "fetch(" in opv, opv[:200] if opv else "missing openPlaylistView")
    report("openPlaylistView no longer toasts a 'later step' stub",
           "Playlist view opens in a later step" not in ui,
           "T2 toast stub still present")

    # getActiveViewTracks serves a playlist branch (one row per member), checked
    # BEFORE the discover branch so a playlist opened from Discover resolves.
    gav = extract_function(ui, "getActiveViewTracks")
    report("getActiveViewTracks has a playlist branch before the discover branch",
           bool(gav) and "isPlaylistView()" in gav
           and gav.index("isPlaylistView()") < gav.index('state.headerTab==="discover"'),
           gav[:240] if gav else "missing getActiveViewTracks")

    # Member->track resolution is a pure, file_path-keyed helper (eval-tested in
    # test_ui_playlist_members.js) that carries a per-member position onto rows.
    rpm = extract_function(ui, "resolvePlaylistMembers")
    report("resolvePlaylistMembers pure helper defined (members -> rows by file_path)",
           bool(rpm) and "file_path" in rpm and "_playlistPosition" in rpm,
           rpm[:240] if rpm else "missing resolvePlaylistMembers")


def test_t4_playlists_row_to_playlist_drop():
    """T4 (Playlists handoff): sidebar playlist rows are DROP TARGETS for a row
    drag. onPlaylistDragOver accepts a track-id drag (preventDefault + a
    drop-highlight class); onPlaylistDrop reads text/track-id, resolves the
    track, and POSTs {file_path} to /api/playlists/{id}/members. The drag SOURCE
    (onRowDragStart, still row-to-player) is UNCHANGED, and the playlist drop
    path must NOT carry over the row-to-player audio prefetch."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # renderSidebarPlaylists wires ondragover/ondrop onto each .playlist-row,
    # preserving the existing onclick=openPlaylistView (drop + click coexist).
    rsp = extract_function(ui, "renderSidebarPlaylists")
    report("renderSidebarPlaylists found", bool(rsp), "missing renderSidebarPlaylists")
    report("playlist rows carry ondragover=onPlaylistDragOver",
           bool(rsp) and 'ondragover="onPlaylistDragOver(event)"' in rsp,
           (rsp[:400] if rsp else "missing"))
    report("playlist rows carry ondrop=onPlaylistDrop(event,'<id>')",
           bool(rsp) and 'ondrop="onPlaylistDrop(event,' in rsp,
           (rsp[:400] if rsp else "missing"))
    report("playlist rows keep onclick=openPlaylistView",
           bool(rsp) and 'onclick="openPlaylistView(' in rsp,
           (rsp[:400] if rsp else "missing"))

    # The drop handlers are defined.
    report("onPlaylistDragOver handler defined",
           bool(extract_function(ui, "onPlaylistDragOver")), "no onPlaylistDragOver function")
    report("onPlaylistDrop handler defined",
           bool(extract_function(ui, "onPlaylistDrop")), "no onPlaylistDrop function")

    # onPlaylistDragOver accepts the drag ONLY when it carries a track-id, then
    # allows the drop and lights up the row.
    over = extract_function(ui, "onPlaylistDragOver")
    report("onPlaylistDragOver checks for the text/track-id data type",
           bool(over) and '"text/track-id"' in over, (over[:300] if over else "missing"))
    report("onPlaylistDragOver calls preventDefault (allow the drop)",
           bool(over) and "e.preventDefault()" in over, (over[:300] if over else "missing"))
    report("onPlaylistDragOver adds a drop-target highlight class",
           bool(over) and "drop-target" in over, (over[:300] if over else "missing"))

    # onPlaylistDrop reads the track-id, resolves the track, and POSTs its
    # file_path as a member.
    drop = extract_function(ui, "onPlaylistDrop")
    report("onPlaylistDrop reads getData('text/track-id')",
           bool(drop) and 'getData("text/track-id")' in drop, (drop[:400] if drop else "missing"))
    report("onPlaylistDrop resolves the track via getTrackById",
           bool(drop) and "getTrackById(" in drop, (drop[:400] if drop else "missing"))
    report("onPlaylistDrop guards a track without file_path",
           bool(drop) and "file_path" in drop and "toast(" in drop, (drop[:500] if drop else "missing"))
    report("onPlaylistDrop POSTs to the /members endpoint",
           bool(drop) and '"POST"' in drop and "/members" in drop, (drop[:500] if drop else "missing"))
    report("onPlaylistDrop sends {file_path} via JSON.stringify",
           bool(drop) and "file_path" in drop and "JSON.stringify(" in drop, (drop[:500] if drop else "missing"))
    report("onPlaylistDrop refreshes the open view (activePlaylistId match -> re-fetch + renderTable)",
           bool(drop) and "state.activePlaylistId" in drop and "renderTable(" in drop,
           (drop[:500] if drop else "missing"))

    # T4 invariant: the playlist drop path must NOT carry over the row-to-player
    # audio prefetch (the existing onRowDragStart prefetch stays as-is).
    report("onPlaylistDrop adds NO audio prefetch (no new Audio)",
           bool(drop) and "new Audio(" not in drop, (drop[:500] if drop else "missing"))

    # The drag SOURCE stays row-to-player (unchanged): onRowDragStart still sets
    # the text/track-id payload the playlist drop target reads.
    rds = extract_function(ui, "onRowDragStart")
    report("onRowDragStart still carries text/track-id (drag source unchanged)",
           bool(rds) and 'setData("text/track-id"' in rds, (rds[:300] if rds else "missing"))

    # Visual feedback: a .playlist-row.drop-target highlight CSS rule exists.
    report(".playlist-row.drop-target highlight CSS rule exists",
           re.search(r"\.playlist-row\.drop-target\s*\{[^}]*\}", ui) is not None,
           "no .playlist-row.drop-target CSS rule")


def test_t5_playlists_member_reorder():
    """T5 PART B (Playlists handoff): in a playlist VIEW, table rows become
    REORDER drop targets. The drag source (onRowDragStart, still row-to-player)
    ADDITIONALLY carries text/playlist-src-idx = the source member's 0-based
    position — the duplicate-safe instance handle (a playlist may hold the same
    track more than once; trackId alone is ambiguous). The drop computes the new
    file_path order via a pure computeReorder and PUTs /api/playlists/{id}/order,
    then re-fetches + renderTable so the # positions refresh. The player drag and
    the T4 acceptance matrix are unchanged (text/track-id stays set)."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Pure duplicate-safe reorder helper (index-based, unlike reorderByInsertion).
    cr = extract_function(ui, "computeReorder")
    report("computeReorder pure helper defined", bool(cr), "no computeReorder")
    report("computeReorder is index-based (no sourceId lookup)",
           bool(cr) and "indexOf" not in cr and "Math.floor(Number(srcIndex))" in cr, cr[:200])
    report("computeReorder does not mutate its input (returns a slice/splice of a copy)",
           bool(cr) and "currentOrder.slice()" in cr, cr[:200])

    # The drag source carries the member-instance handle ONLY in a playlist view,
    # WITHOUT removing text/track-id (player drag + T4 acceptance matrix intact).
    rds = extract_function(ui, "onRowDragStart")
    report("onRowDragStart still sets text/track-id (player drag unchanged)",
           bool(rds) and 'setData("text/track-id"' in rds, rds[:200])
    report("onRowDragStart sets text/playlist-src-idx (member-instance handle)",
           bool(rds) and 'setData("text/playlist-src-idx"' in rds, rds[:300])
    report("onRowDragStart gates the playlist-src-idx on isPlaylistView()",
           bool(rds) and "isPlaylistView()" in rds, rds[:300])
    report("onRowDragStart reads the source position from the row (data-pl-idx)",
           bool(rds) and "dataset.plIdx" in rds, rds[:300])

    # renderTable emits data-pl-idx + the reorder drop handlers on playlist rows.
    render = extract_function(ui, "renderTable")
    report("renderTable adds data-pl-idx to playlist-view rows",
           bool(render) and 'data-pl-idx="${t._playlistPosition-1}"' in render, render[:200])
    report("renderTable wires onPlaylistRowDragOver on playlist-view rows",
           bool(render) and 'ondragover="onPlaylistRowDragOver(event)"' in render, render[:200])
    report("renderTable wires onPlaylistRowDrop on playlist-view rows",
           bool(render) and 'ondrop="onPlaylistRowDrop(event)"' in render, render[:200])
    report("renderTable gates the playlist attrs on isPlaylistView()",
           bool(render) and "isPlaylistView()&&t._playlistPosition!=null" in render, render[:200])

    # The reorder dragover/drop handlers exist and act only on a playlist-src-idx drag.
    over = extract_function(ui, "onPlaylistRowDragOver")
    report("onPlaylistRowDragOver handler defined", bool(over), "no onPlaylistRowDragOver")
    report("onPlaylistRowDragOver checks the text/playlist-src-idx data type",
           bool(over) and '"text/playlist-src-idx"' in over, over[:300])
    report("onPlaylistRowDragOver calls preventDefault (allow the drop)",
           bool(over) and "e.preventDefault()" in over, over[:300])
    report("onPlaylistRowDragOver renders the live indicator (_renderPlaylistRowDropIndicator)",
           bool(over) and "_renderPlaylistRowDropIndicator(" in over, over[:300])
    report("onPlaylistRowDragOver gates on isPlaylistView()",
           bool(over) and "isPlaylistView()" in over, over[:300])

    # Regression guard: the indicator adds .lv-drop-above/.lv-drop-below to a
    # tr.track-row, so there MUST be a visible CSS rule for it. The table is
    # border-collapse:collapse, where box-shadow on <td> does NOT paint — the
    # rule must use a border (the .th.drag-over trick). A missing rule was the
    # "no drop line shows" bug.
    report("playlist row drop indicator has visible CSS (.track-row.lv-drop-* border)",
           re.search(r'\.track-row\.lv-drop-above\s+td\{[^}]*border-top:2px\s+solid\s+var\(--accent\)', ui) is not None
           and re.search(r'\.track-row\.lv-drop-below\s+td\{[^}]*border-bottom:2px\s+solid\s+var\(--accent\)', ui) is not None,
           "no .track-row.lv-drop-* border CSS")

    drop = extract_function(ui, "onPlaylistRowDrop")
    report("onPlaylistRowDrop handler defined", bool(drop), "no onPlaylistRowDrop")
    report("onPlaylistRowDrop reads getData('text/playlist-src-idx')",
           bool(drop) and 'getData("text/playlist-src-idx")' in drop, drop[:300])
    report("onPlaylistRowDrop builds the member file_path order from state.playlistMembers",
           bool(drop) and "state.playlistMembers" in drop and ".file_path" in drop, drop[:300])
    report("onPlaylistRowDrop computes the new order via computeReorder",
           bool(drop) and "computeReorder(" in drop, drop[:400])
    report("onPlaylistRowDrop PUTs /api/playlists/{id}/order with {order:...}",
           bool(drop) and '"PUT"' in drop and '/order' in drop and '{order:order}' in drop
           and "JSON.stringify(" in drop, drop[:400])
    report("onPlaylistRowDrop re-fetches /tracks + renderTable after reorder",
           bool(drop) and "/tracks" in drop and "renderTable(" in drop, drop[:400])
    report("onPlaylistRowDrop clears the live indicator on drop",
           bool(drop) and "_clearListDropIndicator(" in drop, drop[:400])

    # A table-row drop indicator renderer reuses the shared indicator primitives.
    rpdi = extract_function(ui, "_renderPlaylistRowDropIndicator")
    report("_renderPlaylistRowDropIndicator defined (reuses insertionIndex/_peerMidpoints)",
           bool(rpdi) and "insertionIndex(" in rpdi and "_peerMidpoints(" in rpdi
           and "_clearListDropIndicator(" in rpdi, rpdi[:200] if rpdi else "missing")
    report("_renderPlaylistRowDropIndicator targets the playlist-view track rows",
           bool(rpdi) and '#tableBody tr.track-row' in rpdi, rpdi[:200] if rpdi else "missing")

    # Non-destructive sort: the # column is sortable (it is the revert-to-#-order
    # path) and applySort's position branch reads the per-row _playlistPosition
    # (never mutates stored members). Sorting by another column reorders the view
    # only; positions are rewritten ONLY by the reorder endpoint.
    report("# position column is sortable (the revert-to-#-order path)",
           re.search(r'unshift\(\{id:"position",label:"#",sortable:true', ui) is not None,
           "position column not sortable")
    sort = extract_function(ui, "applySort")
    report("applySort position branch reads per-row _playlistPosition for playlists",
           bool(sort) and 'isPlaylistView()?a._playlistPosition' in sort
           and 'isPlaylistView()?b._playlistPosition' in sort, sort[:300] if sort else "missing applySort")
    # Non-destructive sort: applySort is a pure view — it performs NO network write
    # (no fetch/PUT), so sorting by another column cannot mutate stored positions;
    # the # column (sortable, above) is the revert-to-position-order path.
    report("applySort performs no network write (sort is a non-destructive view)",
           bool(sort) and 'fetch(' not in sort and '"PUT"' not in sort and 'fetch (' not in sort,
           sort[:300] if sort else "missing applySort")


def test_t5_playlists_sidebar_reorder():
    """T5 PART C (Playlists handoff): sidebar playlist rows are draggable WITHIN
    the Playlists category and reorder the category by id (mirrors the vibe/chart
    sidebar drops). ondragstart sets text/lv-pl + state.drag kind 'sidebar-playlist';
    ondrop reorders via reorderByInsertion and persists via saveSidebarOrder
    ('playlists',...). The same rows remain T4 track-add drop targets (text/track-id);
    the two drag types are disambiguated by dataTransfer type in onPlaylistDragOver/
    onPlaylistDrop."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Sidebar playlist rows are draggable; ondragstart sets the playlist drag kind.
    rsp = extract_function(ui, "renderSidebarPlaylists")
    report("playlist sidebar rows are draggable (draggable=true)",
           bool(rsp) and 'draggable="true"' in rsp, (rsp[:300] if rsp else "missing"))
    report("playlist sidebar rows wire ondragstart=onSidebarPlaylistDragStart",
           bool(rsp) and 'ondragstart="onSidebarPlaylistDragStart(event' in rsp,
           (rsp[:300] if rsp else "missing"))
    report("playlist sidebar rows keep T4 track-add handlers (onPlaylistDragOver/onPlaylistDrop)",
           bool(rsp) and 'ondragover="onPlaylistDragOver(event)"' in rsp
           and 'ondrop="onPlaylistDrop(event' in rsp, (rsp[:400] if rsp else "missing"))
    report("playlist sidebar rows keep onclick=openPlaylistView",
           bool(rsp) and 'onclick="openPlaylistView(' in rsp, (rsp[:300] if rsp else "missing"))

    # The drag-start sets the playlist MIME key + drag kind.
    pds = extract_function(ui, "onSidebarPlaylistDragStart")
    report("onSidebarPlaylistDragStart handler defined", bool(pds), "missing")
    report("onSidebarPlaylistDragStart sets text/lv-pl dataTransfer",
           bool(pds) and 'setData("text/lv-pl"' in pds, pds[:200] if pds else "missing")
    report("onSidebarPlaylistDragStart sets state.drag kind sidebar-playlist",
           bool(pds) and 'kind:"sidebar-playlist"' in pds, pds[:200] if pds else "missing")

    # The reorder drop mirrors onSidebarVibeDrop (by id) and persists.
    pdrop = extract_function(ui, "onSidebarPlaylistDrop")
    report("onSidebarPlaylistDrop handler defined", bool(pdrop), "missing")
    report("onSidebarPlaylistDrop gates on drag kind sidebar-playlist",
           bool(pdrop) and 'd.kind!=="sidebar-playlist"' in pdrop, pdrop[:200] if pdrop else "missing")
    report("onSidebarPlaylistDrop reorders via reorderByInsertion",
           bool(pdrop) and "reorderByInsertion(" in pdrop, pdrop[:300] if pdrop else "missing")
    report("onSidebarPlaylistDrop persists via saveSidebarOrder('playlists',...)",
           bool(pdrop) and 'saveSidebarOrder("playlists"' in pdrop, pdrop[:300] if pdrop else "missing")
    report("onSidebarPlaylistDrop re-renders only the sidebar (no renderTable)",
           bool(pdrop) and "requestAnimationFrame(renderSidebar)" in pdrop and "renderTable(" not in pdrop,
           pdrop[:300] if pdrop else "missing")
    report("onSidebarPlaylistDrop clears the live indicator on drop",
           bool(pdrop) and "_clearListDropIndicator(" in pdrop, pdrop[:300] if pdrop else "missing")

    # Disambiguation: onPlaylistDragOver/onPlaylistDrop branch on text/lv-pl vs
    # text/track-id (reorder vs track-add) while keeping the T4 track-id path.
    over = extract_function(ui, "onPlaylistDragOver")
    report("onPlaylistDragOver branches on text/lv-pl (reorder indicator)",
           bool(over) and '"text/lv-pl"' in over and "_renderListDropIndicator(" in over,
           over[:300] if over else "missing")
    report("onPlaylistDragOver still handles text/track-id (T4 highlight intact)",
           bool(over) and '"text/track-id"' in over and 'classList.add("drop-target")' in over,
           over[:300] if over else "missing")
    drop = extract_function(ui, "onPlaylistDrop")
    report("onPlaylistDrop dispatches text/lv-pl to onSidebarPlaylistDrop",
           bool(drop) and '"text/lv-pl"' in drop and "onSidebarPlaylistDrop(" in drop,
           drop[:300] if drop else "missing")
    report("onPlaylistDrop still runs the T4 track-add path (text/track-id + /members)",
           bool(drop) and 'getData("text/track-id")' in drop and '"POST"' in drop and "/members" in drop,
           drop[:300] if drop else "missing")

    # Shared reorder plumbing is extended to include playlist sidebar rows.
    ldp = extract_function(ui, "_listDropPeers")
    report("_listDropPeers selector includes .playlist-row[draggable]",
           bool(ldp) and ".playlist-row[draggable]" in ldp, ldp[:200] if ldp else "missing")
    srd = extract_function(ui, "shouldRenderDuringDrag")
    report("shouldRenderDuringDrag recognizes the sidebar-playlist kind",
           bool(srd) and '"sidebar-playlist"' in srd, srd[:200] if srd else "missing")


def test_t6_playlists_ownership_filter():
    """T6 (Playlists): the owned/unowned filter is an Ownership entry in
    FILTER_DEFS — a dropdown in the filter row, just like Key/BPM/Genre — NOT a
    separate segmented toolbar control (that broke the toolbar layout). It is
    gated to playlist views via an `applicable` predicate, multi-select (empty
    selection = All; Owned/Unowned OR-combine), and its match delegates to the
    DOM-free ownershipFilterMatch helper (eval-tested in
    tests/test_ui_ownership_filter.js). applyFilters/renderFilterGroup honor
    `applicable`; re-entering a playlist clears the filter.

    Also locks the chart→playlist fix: chart tracks carry a synthetic "chart:"
    file_path (normalizeChartTrack) and playlistViewRows indexes the chart pool,
    so an unowned chart item dropped onto a playlist resolves to a row instead of
    silently vanishing."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # Ownership is a FILTER_DEF entry (dropdown in the filter row), gated to
    # playlist views, multi-select over Owned/Unowned, delegating to the pure
    # ownershipFilterMatch helper. The object literal has no nested braces, so a
    # [^}]* span captures it cleanly.
    m = re.search(r'\{id:"ownership"[^}]*\}', ui)
    report("Ownership is a FILTER_DEFS entry (id=ownership)",
           bool(m), "no {id:\"ownership\"} in FILTER_DEFS")
    report("Ownership filter gated to playlist views (applicable: isPlaylistView)",
           bool(m) and "applicable" in m.group(0) and "isPlaylistView" in m.group(0),
           m.group(0)[:200] if m else "missing")
    report("Ownership options are Owned/Unowned (empty selection = All)",
           bool(m) and '"owned"' in m.group(0) and '"unowned"' in m.group(0),
           m.group(0)[:200] if m else "missing")
    report("Ownership match delegates to ownershipFilterMatch (empty vals = All)",
           bool(m) and "ownershipFilterMatch(t," in m.group(0) and "!vals.length" in m.group(0),
           m.group(0)[:220] if m else "missing")

    # The pure match helper is unchanged (eval-tested separately).
    ofm = extract_function(ui, "ownershipFilterMatch")
    report("ownershipFilterMatch pure helper defined", bool(ofm), "no ownershipFilterMatch function")
    report("ownershipFilterMatch is DOM-free (no document/window refs)",
           bool(ofm) and "document" not in ofm and "window" not in ofm, ofm[:200] if ofm else "")
    report("ownershipFilterMatch delegates 'owned' to hasRealAudioFile",
           bool(ofm) and 'mode==="owned"' in ofm and "hasRealAudioFile(track)" in ofm, ofm[:200] if ofm else "")
    report("ownershipFilterMatch inverts hasRealAudioFile for 'unowned'",
           bool(ofm) and 'mode==="unowned"' in ofm and "!hasRealAudioFile(track)" in ofm, ofm[:240] if ofm else "")

    # applyFilters + renderFilterGroup honor `applicable` so Ownership only shows
    # and applies inside a playlist view.
    af = extract_function(ui, "applyFilters")
    report("applyFilters skips non-applicable filter defs",
           bool(af) and "def.applicable" in af and "!def.applicable()" in af,
           af[:200] if af else "missing applyFilters")
    rfg = extract_function(ui, "renderFilterGroup")
    report("renderFilterGroup renders only applicable filter defs",
           bool(rfg) and "applicable" in rfg, rfg[:200] if rfg else "missing renderFilterGroup")

    # Ownership (now via applyFilters) still runs before search/sort in renderTable.
    render = extract_function(ui, "renderTable")
    if render:
        af_idx = render.find("applyFilters(")
        search_idx = render.find("applySearch(")
        sort_idx = render.find("applySort(")
        report("ownership (in applyFilters) applied before search/sort in renderTable",
               af_idx != -1 and search_idx != -1 and sort_idx != -1
               and af_idx < search_idx < sort_idx,
               "af=%d search=%d sort=%d" % (af_idx, search_idx, sort_idx))

    # The OLD segmented control is GONE — no leftover state/element/renderer/CSS.
    report("no playlistOwnershipFilter state field remains",
           "playlistOwnershipFilter" not in ui, "stale playlistOwnershipFilter reference")
    report("no #playlistOwnershipFilter toolbar element remains",
           'id="playlistOwnershipFilter"' not in ui, "stale #playlistOwnershipFilter element")
    report("no renderPlaylistOwnershipFilter renderer remains",
           "renderPlaylistOwnershipFilter" not in ui, "stale renderPlaylistOwnershipFilter")
    report("no setPlaylistOwnershipFilter handler remains",
           "setPlaylistOwnershipFilter" not in ui, "stale setPlaylistOwnershipFilter")
    report("no .ownership-filter / .own-seg CSS remains",
           "ownership-filter" not in ui and "own-seg" not in ui, "stale ownership CSS")

    # Re-entering / leaving a playlist clears the Ownership filter (back to All).
    sv = extract_function(ui, "setView")
    opv = extract_function(ui, "openPlaylistView")
    report("setView clears the Ownership filter when leaving a playlist",
           bool(sv) and 'state.filters.ownership=[]' in sv, sv[:300] if sv else "missing setView")
    report("openPlaylistView clears the Ownership filter (re-enter at All)",
           bool(opv) and 'state.filters.ownership=[]' in opv, opv[:300] if opv else "missing openPlaylistView")

    # Chart→playlist fix: chart tracks carry a synthetic chart:<id> membership
    # key and the playlist view indexes the chart pool, so dropped chart items
    # resolve instead of being omitted as "unresolved".
    nct = extract_function(ui, "normalizeChartTrack")
    report("normalizeChartTrack gives chart tracks a chart:<id> membership key",
           bool(nct) and 'file_path:"chart:"+id' in nct, nct[:260] if nct else "missing normalizeChartTrack")
    pvr = extract_function(ui, "playlistViewRows")
    report("playlistViewRows indexes the chart pool so chart members resolve",
           bool(pvr) and "ALL_CHART_TRACKS" in pvr, pvr[:260] if pvr else "missing playlistViewRows")

    # Regression guard for "charts appear empty after opening a playlist":
    # getActiveViewTracks() checks isPlaylistView() BEFORE the discover branch,
    # so a stale activeView="playlist:X" made a clicked chart keep showing the
    # playlist. Selecting a chart must LEAVE the playlist view, and a playlist
    # view must never be stashed as a tab's restorable home state.
    sc = extract_function(ui, "setChart")
    report("setChart leaves an open playlist view (clears activeView/activePlaylistId)",
           bool(sc) and "isPlaylistView()" in sc and "activeView=null" in sc
           and "activePlaylistId=null" in sc, sc[:300] if sc else "missing setChart")
    st = extract_function(ui, "snapshotTab")
    report("snapshotTab does not stash a playlist view (strips playlist: → 'all')",
           bool(st) and 'indexOf("playlist:")' in st and 'o.activeView="all"' in st,
           st[:300] if st else "missing snapshotTab")

    # Regression guard for sidebar-highlight consistency: exactly ONE sidebar
    # item may read as active, and it must match the table. The open playlist
    # highlights (mirroring vibes/charts); charts suppress their own .active
    # while a playlist view is open; and switching tabs leaves a playlist view
    # even on first visit (destination stash is null → restoreTab is a no-op).
    rsp = extract_function(ui, "renderSidebarPlaylists")
    report("open playlist gets .active (mirrors vibe/chart highlight)",
           bool(rsp) and "isPlaylistView()" in rsp and "state.activePlaylistId" in rsp
           and 'playlist-row${active}' in rsp, rsp[:300] if rsp else "missing renderSidebarPlaylists")
    report(".playlist-row.active CSS exists (accent fill + left bar)",
           ".playlist-row.active{" in ui and "accent-soft" in ui, "no .playlist-row.active style")
    report("chart .active is suppressed while a playlist view is open",
           re.search(r'cur===c\.id&&!isPlaylistView\(\)', ui) is not None,
           "chart active not gated on !isPlaylistView()")
    sw = extract_function(ui, "switchTab")
    report("switchTab leaves a playlist view even on first tab visit (stash=null)",
           bool(sw) and "restoreTab(" in sw
           and sw.find("isPlaylistView()") > sw.find("restoreTab(")
           and 'state.activeView="all"' in sw, sw[:340] if sw else "missing switchTab")


def test_playback_path_surgical_no_full_rebuild():
    """Play/pause must NOT trigger full renderTable() rebuilds of the table.
    The audio play/pause/ended listeners are the source of truth and commit
    playback UI via surgical helpers (commitPlaybackState -> refreshPlaybackRows)
    that touch only the player row(s); loadPlayer/togglePlay likewise avoid
    renderTable(). Regression guard for the 'table refreshes 3-4x on play' issue."""
    ui = UI_PATH.read_text(encoding="utf-8")
    rpr = extract_function(ui, "refreshPlaybackRows")
    cps = extract_function(ui, "commitPlaybackState")
    report("refreshPlaybackRows surgical helper defined", bool(rpr), "no refreshPlaybackRows")
    report("commitPlaybackState surgical helper defined", bool(cps), "no commitPlaybackState")
    report("commitPlaybackState updates player + rows (not full table)",
           bool(cps) and "renderPlayer()" in cps and "refreshPlaybackRows(" in cps and "renderTable(" not in cps,
           cps[:240] if cps else "missing commitPlaybackState")
    report("refreshPlaybackRows is row-scoped (no full table)",
           bool(rpr) and 'data-id="' in rpr and "renderCell(t" in rpr and "renderTable(" not in rpr,
           rpr[:240] if rpr else "missing refreshPlaybackRows")
    load = extract_function(ui, "loadPlayer")
    toggle = extract_function(ui, "togglePlay")
    report("loadPlayer does not full-rebuild the table on play",
           bool(load) and "renderTable(" not in load, (load or "")[:300])
    report("loadPlayer surgically refreshes old+new player rows",
           bool(load) and "refreshPlaybackRows([oldId,id])" in load and "applySelectionClasses()" in load,
           (load or "")[:300])
    report("togglePlay does not full-rebuild the table",
           bool(toggle) and "renderTable(" not in toggle, (toggle or "")[:300])
    init = extract_function(ui, "initAudio")
    report("audio play/pause/ended listeners use commitPlaybackState (no renderTable)",
           bool(init) and "commitPlaybackState(true)" in init and "commitPlaybackState(false)" in init
           and "renderTable(" not in init,
           (init or "")[:300] if init else "missing initAudio")


if __name__ == "__main__":
    print("UI contract checks (prototypes/musicathon_mvp_ui.html):")
    test_issue3_space_togglePlay_enter_loadPlayer()
    test_playback_path_surgical_no_full_rebuild()
    test_issue4_queue_reorders_analysis_status_after_play()
    test_issue5_shift_arrow_sidebar_nav()
    test_issue7_remove_from_analysis_queue_menu_item()
    test_queue_is_session_only_not_localstorage()
    test_issue1_dateAdded_maps_from_added_at()
    test_gap1_grouping_label_mapped()
    test_gap2_analysis_missing_is_distinct_from_no_match()
    test_gap3_keyboard_shortcuts_settings_and_tabs()
    test_gap4_derivedrow_maps_dj_metadata()
    test_amb_player_global_not_per_tab()
    test_a2_custom_vibes_persist_via_api()
    test_c2_drop_overlay_fixed_and_native_hide()
    test_c3_troubleshoot_modal_and_logs()
    test_d1_centralized_placemenu()
    test_d2_arrow_nav_scroll_into_view()
    test_d3_reactive_register_relayouts_on_toggle()
    test_d4_autoplay_decision_respected()
    test_d5_search_clear_button()
    test_d6_copy_lyrics_button()
    test_d7_track_match_attempted_name()
    test_i8_variant_field_is_informative_only()
    test_d8_reveal_in_finder_and_single_track_first_ordering()
    test_b2_inline_rating_widget_three_zones()
    test_b3_rating_multi_select_filter()
    test_e1_columns_per_profile()
    test_e2_drag_reorder_persists()
    test_e3_mood_theme_columns_tags_filters()
    test_i7_column_resize_width_persistence()
    test_i8_column_resize_mouse_events()
    test_i8_sort_arrow_direction_alignment()
    test_i8_column_width_invariants()
    test_i8_central_drag_state_reorders()
    test_i8_drop_dispatch_selection()
    test_i8_phase2_drop_affordances()
    test_i8_phase9_pywebview_fixes()
    test_i7_chart_vibe_order_config_contracts()
    test_i7_playback_drop_and_vibe_gradient_contracts()
    test_vibe_chip_colors_complete()
    test_i7_row_menu_toggle_and_instant_selection()
    test_i8_preview_player()
    test_i7_custom_vibe_prefix_group_wiring()
    test_f1_async_chart_metadata_enrich()
    test_f2_chart_library_merge()
    test_f3_vibe_filter_on_vibe_views()
    test_f4_matched_no_analysis_branch()
    test_i8_phase12_contrast_tooltip_tabs()
    test_css_well_formed()
    test_c1_async_intake_concurrency_and_progressive()
    test_t2_playlists_sidebar_category()
    test_t3_playlists_view()
    test_t4_playlists_row_to_playlist_drop()
    test_t5_playlists_member_reorder()
    test_t5_playlists_sidebar_reorder()
    test_t6_playlists_ownership_filter()
    print(f"\nResults: {passed} passed, {failed} failed, {passed + failed} total")
    print("STATUS:", "ALL TESTS PASSED" if not failed else "FAILURES")
    sys.exit(1 if failed else 0)
    """Preview player contracts: iTunes 30s preview for chart/catalog tracks
    without a local file; library tracks always play full audio; visual
    indicators (amber pill, amber play button, amber waveform) for previews."""
    ui = UI_PATH.read_text(encoding="utf-8")

    # canPlayTrack allows non-local tracks with identity (isrc OR artist+title)
    canplay = extract_function(ui, "canPlayTrack")
    report("canPlayTrack allows non-local tracks with identity for preview",
           bool(canplay) and "hasRealAudioFile(t)||!!(t&&(t.isrc||(t.artist&&t.title)))" in canplay,
           canplay[:200] if canplay else "missing canPlayTrack")

    # loadPlayer uses preview path for non-local tracks with identity
    load = extract_function(ui, "loadPlayer")
    report("loadPlayer routes non-local tracks to /api/discover/preview",
           bool(load) and "/api/discover/preview" in load and "isPreview" in load,
           load[:300] if load else "missing loadPlayer")

    # isPreview requires no local file AND identity (library tracks play full)
    report("isPreview requires !hasRealAudioFile AND identity (library tracks play full)",
           'isPreview=!hasRealAudioFile(t)&&!!(t.isrc||(t.artist&&t.title))' in ui,
           "isPreview logic missing or wrong")

    # Preview pill (textual, accessible) in player title row
    report("textual '30s Preview' pill in player title row (colorblind-accessible)",
           'id="playerPreviewLabel"' in ui and "30s Preview" in ui,
           "preview label missing")

    # Amber play button for preview tracks
    report("amber play button class for preview tracks in rows",
           "preview-track" in ui and "--warning" in ui,
           "preview-track play button styling missing")

    # Chart-track library matching has title/artist fallback
    match = extract_function(ui, "findLibraryMatchForChart")
    report("chart-track library match has title+artist fallback (iTunes/Apple tracks)",
           bool(match) and '_norm' in match and 'chartRow.title' in match and 'chartRow.artist' in match,
           match[:300] if match else "missing findLibraryMatchForChart")

    # Scoped row update (no flicker during chart enrichment)
    report("scoped row update helper exists (prevents chart-enrichment flicker)",
           "_scopedRowUpdate" in ui and "renderCell" in ui,
           "scoped row update missing")

    # Waveform uses amber for previews
    wf = extract_function(ui, "renderWaveform")
    report("waveform uses --warning (amber) for preview played bars",
           bool(wf) and "--warning" in wf and "_playedColor" in wf,
           "waveform preview color missing")

    # Player no-vibes indicator
    report("player shows textual no-vibes reason (not silent)",
           'noVibeReason' in ui and 'Vibes unavailable' in ui,
           "no-vibes indicator missing")

    # Redundant 'Preview' badge removed from badges row
    report("'Preview' badge removed from badges row (replaced by title-row pill)",
           "badge-preview" not in ui,
           "old badge-preview still present")

