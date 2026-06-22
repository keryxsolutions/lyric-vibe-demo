"""
C-ASYNC (Task C1) — UI-event marshal unit tests for the desktop intake path.

The desktop drag/drop intake was moved OFF the pywebview UI thread: a daemon
worker thread runs the blocking per-track ``httpx.post`` loop and marshals ALL
UI side-effects through a pure-Python :class:`local_app.UIEventQueue`. Worker
code calls ``emit(...)`` only — it NEVER calls ``win.evaluate_js`` directly. A
single drainer applies the events. These tests lock the deterministic core
(queue + coalescing + event→JS mapping + the no-direct-evaluate_js invariant)
without needing pywebview or a live server.

The responsiveness gate itself (window stays clickable mid-batch) is behavioral
→ it is verified by MANUAL desktop smoke, not here (see AGENTS.md +
docs/progress/verify-fix-loop.md; pywebview can't be driven in the test suite).

Run:  .venv/bin/python tests/test_ui_marshal.py
"""

import ast
import inspect
import json
import os
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

# ── Env MUST be set before importing local_app (it connects + seeds at import) ─
_tmp = Path(tempfile.mkdtemp(prefix="lv_ui_marshal_"))
os.environ["SERVER_DB_PATH"] = str(_tmp / "srv.sqlite")
os.environ["LOCAL_DB_PATH"] = str(_tmp / "lib.sqlite")
os.environ["LYRICVIBE_SEED_PATH"] = str(_tmp / "no_seed.json")  # skip demo seeding
os.environ["LYRICVIBE_CLOUD_URL"] = "http://127.0.0.1:59999"   # cloud unreachable
os.environ.pop("MUSIXMATCH_API_KEY", None)                      # deterministic, no live calls
os.environ["LYRICVIBE_LOG_DIR"] = str(_tmp / "logs")

import local_app  # noqa: E402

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


def _ast_contains(tree, *, attr=None, name=None):
    """True if AST ``tree`` references attribute ``attr`` (a ``*.attr`` access)
    and/or a name/import ``name``. The AST holds real code only — docstrings and
    comments are excluded — so this is a faithful 'does the code actually do X'
    check, unlike substring scans that trip on a docstring *describing* X."""
    for node in ast.walk(tree):
        if attr is not None and isinstance(node, ast.Attribute) and node.attr == attr:
            return True
        if name is not None:
            if isinstance(node, ast.Name) and node.id == name:
                return True
            if isinstance(node, ast.alias) and (node.name == name or node.name.split(".")[0] == name):
                return True
            if isinstance(node, ast.ImportFrom) and (node.module or "") == name:
                return True
    return False


# ─── UIEventQueue: order + non-blocking drain ──────────────────────────────────

def test_event_queue_preserves_emit_order():
    q = local_app.UIEventQueue()
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})
    q.emit({"type": "added", "file_path": "/x/a.mp3"})
    q.emit({"type": "status", "msg": "Analyzing 2/3 — b.mp3"})
    q.emit({"type": "done", "ok": 1, "total": 3, "failed": 0, "added": ["/x/a.mp3"]})
    drained = q.drain()
    report("drain preserves emit order", [e["type"] for e in drained] ==
           ["status", "added", "status", "done"], str([e["type"] for e in drained]))
    report("drain is non-blocking + clears the queue", q.drain() == [],
           "second drain was not empty")


def test_event_queue_empty_drain_is_empty():
    q = local_app.UIEventQueue()
    report("drain on empty queue returns []", q.drain() == [])


# ─── Coalescing of consecutive identical status events ─────────────────────────

def test_event_queue_coalesces_consecutive_identical_status():
    q = local_app.UIEventQueue()
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})   # dup-consecutive → collapse
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})   # dup-consecutive → collapse
    q.emit({"type": "status", "msg": "Analyzing 2/3 — b.mp3"})   # different msg → kept
    drained = q.drain()
    msgs = [e["msg"] for e in drained if e["type"] == "status"]
    report("consecutive identical status events coalesce to one",
           msgs == ["Analyzing 1/3 — a.mp3", "Analyzing 2/3 — b.mp3"], str(msgs))


def test_event_queue_does_not_coalesce_non_consecutive_status():
    q = local_app.UIEventQueue()
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})
    q.emit({"type": "added", "file_path": "/x/a.mp3"})            # breaks the run
    q.emit({"type": "status", "msg": "Analyzing 1/3 — a.mp3"})   # same msg, not consecutive → kept
    drained = q.drain()
    report("non-consecutive identical status events are both kept",
           [e["type"] for e in drained] == ["status", "added", "status"], str(drained))


def test_event_queue_does_not_coalesce_non_status_events():
    q = local_app.UIEventQueue()
    q.emit({"type": "added", "file_path": "/x/a.mp3"})
    q.emit({"type": "added", "file_path": "/x/a.mp3"})           # identical, but NOT status → kept
    q.emit({"type": "refresh"})
    q.emit({"type": "refresh"})                                  # identical, but NOT status → kept
    drained = q.drain()
    report("non-status events are never coalesced (each side-effect matters)",
           len(drained) == 4, str(len(drained)))


def test_event_queue_rejects_non_dict_events():
    q = local_app.UIEventQueue()
    q.emit("not-a-dict")
    q.emit(None)
    q.emit(42)
    report("emit ignores non-dict payloads (robustness)", q.drain() == [],
           "non-dict payloads were enqueued")


# ─── The marshal invariant: workers never call evaluate_js directly ────────────

def test_ui_event_queue_class_is_pure_no_evaluate_js():
    tree = ast.parse(inspect.getsource(local_app.UIEventQueue))
    report("UIEventQueue never references *.evaluate_js",
           not _ast_contains(tree, attr="evaluate_js"))
    report("UIEventQueue never imports/uses webview",
           not _ast_contains(tree, name="webview"))


def test_process_dropped_paths_marshalls_via_emit_not_evaluate_js():
    tree = ast.parse(inspect.getsource(local_app._process_dropped_paths))
    report("_process_dropped_paths emits via the marshal queue",
           _ast_contains(tree, attr="emit"))
    report("_process_dropped_paths never calls evaluate_js directly",
           not _ast_contains(tree, attr="evaluate_js"))
    report("_process_dropped_paths never touches a webview window",
           not _ast_contains(tree, name="webview") and not _ast_contains(tree, name="win"))
    src = inspect.getsource(local_app._process_dropped_paths)
    report("_process_dropped_paths emits a terminal done event",
           re.search(r"['\"]done['\"]\s*,", src) is not None, src)


def test_process_dropped_paths_signature_takes_queue():
    sig = str(inspect.signature(local_app._process_dropped_paths))
    report("_process_dropped_paths signature accepts the ui_queue", "ui_queue" in sig, sig)


def test_process_dropped_paths_emits_progressive_status_format():
    src = inspect.getsource(local_app._process_dropped_paths)
    report("_process_dropped_paths emits progressive 'Analyzing i/total — name' status",
           re.search(r"Analyzing \{i\}/\{total\} — \{name\}", src) is not None, src)


# ─── The single apply point: event → JS mapping ───────────────────────────────

def test_ui_event_to_js_status():
    msg = "Analyzing 1/3 — a.mp3"  # contains a non-ASCII em-dash on purpose
    js = local_app._ui_event_to_js({"type": "status", "msg": msg})
    expected = "setStatus(" + json.dumps(msg) + ");"  # json.dumps escapes the em-dash → —
    report("status event → setStatus(msg) with JSON-encoded text", expected in js, js)


def test_ui_event_to_js_added_is_progressive_refresh():
    js = local_app._ui_event_to_js({"type": "added", "file_path": "/x/a.mp3"})
    report("added event → progressive loadLibrary + markAddedTracksQueued for that track",
           "loadLibrary(" in js and "markAddedTracksQueued" in js and "/x/a.mp3" in js, js)


def test_ui_event_to_js_refresh():
    js = local_app._ui_event_to_js({"type": "refresh"})
    report("refresh event → bare loadLibrary()", js == "loadLibrary();", js)


def test_ui_event_to_js_done_preserves_end_of_batch_behavior():
    js = local_app._ui_event_to_js(
        {"type": "done", "ok": 2, "total": 3, "failed": 1, "added": ["/x/a.mp3", "/x/b.mp3"]})
    report("done event clears status", "setStatus()" in js, js)
    report("done event refreshes + marks all added queued",
           "loadLibrary(" in js and "markAddedTracksQueued" in js, js)
    report("done event toasts the Added N of M (+failed) summary",
           "toast(" in js and "Added 2 of 3 track(s)" in js and "1 failed" in js, js)


def test_ui_event_to_js_unknown_is_noop():
    report("unknown event type → empty string (robust no-op)",
           local_app._ui_event_to_js({"type": "bogus"}) == "")


def test_ui_event_to_js_is_the_central_apply_point():
    # The drainer is the ONLY desktop caller of evaluate_js for worker events.
    src = inspect.getsource(local_app._start_ui_drainer)
    report("drainer applies events via _ui_event_to_js", "_ui_event_to_js(" in src, src)
    report("drainer is the single evaluate_js call site for worker events",
           "evaluate_js" in src, src)
    report("drainer drops events silently when the window is gone (try/except)",
           "except Exception" in src, src)
    report("drainer runs on a daemon thread", "daemon=True" in src, src)


# ─── Progressive appearance: throttled coalescing of `progress` events ─────────
# A bulk drop emits one `progress` per completed track. Each would be a full
# loadLibrary() re-render, so the marshal coalesces+throttles them into ONE
# render per PROGRESS_RENDER_MIN_INTERVAL (and folds any held batch into the
# terminal `done`). These lock that contract without a pywebview window.

def test_event_queue_coalesces_progress_into_one_batch():
    q = local_app.UIEventQueue()
    for fp in ["/a.mp3", "/b.mp3", "/c.mp3"]:
        q.emit({"type": "progress", "file_path": fp})
    d = q.drain(now=5.0)
    report("a burst of progress collapses to a single coalesced event",
           [e.get("type") for e in d] == ["progress"], str(d))
    report("coalesced progress carries every path in emit order",
           bool(d) and d[0].get("file_paths") == ["/a.mp3", "/b.mp3", "/c.mp3"], str(d))


def test_event_queue_progress_respects_throttle():
    q = local_app.UIEventQueue()
    q.emit({"type": "progress", "file_path": "/a.mp3"})
    d1 = q.drain(now=100.0)   # 100.0 - 0.0 >= interval → flush
    report("first progress flushes (window since epoch has elapsed)",
           [e.get("type") for e in d1] == ["progress"]
           and d1[0]["file_paths"] == ["/a.mp3"], str(d1))
    q.emit({"type": "progress", "file_path": "/b.mp3"})
    d2 = q.drain(now=100.05)  # 0.05 < 0.2 → held, no render this tick
    report("progress inside the throttle window is held (no render yet)",
           [e.get("type") for e in d2] == [], str(d2))
    q.emit({"type": "progress", "file_path": "/c.mp3"})
    d3 = q.drain(now=100.3)   # 0.3 >= 0.2 → flush the held batch (b, c)
    report("held progress flushes once the window elapses, batched in order",
           [e.get("type") for e in d3] == ["progress"]
           and d3[0]["file_paths"] == ["/b.mp3", "/c.mp3"], str(d3))


def test_event_queue_progress_folds_into_done():
    q = local_app.UIEventQueue()
    q.emit({"type": "progress", "file_path": "/a.mp3"})
    q.emit({"type": "progress", "file_path": "/b.mp3"})
    q.emit({"type": "done", "ok": 2, "total": 2, "failed": 0, "added": ["/a.mp3", "/b.mp3"]})
    d = q.drain(now=1.0)
    report("progress folds into the terminal done (no separate progress render)",
           [e.get("type") for e in d] == ["done"], str(d))
    report("done carries the folded paths (deduped)",
           bool(d) and set(d[0].get("added", [])) == {"/a.mp3", "/b.mp3"}, str(d[0].get("added")))


def test_event_queue_progress_does_not_break_non_progress_coalescing_rules():
    # Non-progress events still pass through untouched; progress is the ONLY type
    # coalesced besides consecutive-identical status.
    q = local_app.UIEventQueue()
    q.emit({"type": "status", "msg": "Analyzing 1/2 — a.mp3"})
    q.emit({"type": "progress", "file_path": "/a.mp3"})
    q.emit({"type": "added", "file_path": "/a.mp3"})   # distinct side-effect, kept
    q.emit({"type": "progress", "file_path": "/b.mp3"})
    d = q.drain(now=9.0)
    types = [e.get("type") for e in d]
    report("status + added pass through while progress coalesces separately",
           types == ["status", "added", "progress"], str(types))
    report("coalesced progress holds both paths",
           d[-1].get("file_paths") == ["/a.mp3", "/b.mp3"], str(d[-1]))


def test_ui_event_to_js_progress_is_single_render():
    js = local_app._ui_event_to_js({"type": "progress", "file_paths": ["/x/a.mp3", "/x/b.mp3"]})
    report("progress → addPathsToQueueNoRender + a single loadLibrary()",
           "addPathsToQueueNoRender(" in js and "loadLibrary(" in js
           and "/x/a.mp3" in js and "/x/b.mp3" in js, js)
    # The whole point of the progress path vs `added`: ONE render set, so the new
    # track appears AND is marked queued without markAddedTracksQueued's extra render.
    report("progress does NOT chain a second markAddedTracksQueued render",
           "markAddedTracksQueued" not in js, js)


def test_process_dropped_paths_emits_progress_per_track():
    src = inspect.getsource(local_app._process_dropped_paths)
    report("_process_dropped_paths emits a per-track progress event",
           re.search(r"['\"]progress['\"]\s*,", src) is not None, src[:400])


if __name__ == "__main__":
    print("C-ASYNC UI-event marshal checks (local_app.UIEventQueue):")
    test_event_queue_preserves_emit_order()
    test_event_queue_empty_drain_is_empty()
    test_event_queue_coalesces_consecutive_identical_status()
    test_event_queue_does_not_coalesce_non_consecutive_status()
    test_event_queue_does_not_coalesce_non_status_events()
    test_event_queue_rejects_non_dict_events()
    test_ui_event_queue_class_is_pure_no_evaluate_js()
    test_process_dropped_paths_marshalls_via_emit_not_evaluate_js()
    test_process_dropped_paths_signature_takes_queue()
    test_process_dropped_paths_emits_progressive_status_format()
    test_ui_event_to_js_status()
    test_ui_event_to_js_added_is_progressive_refresh()
    test_ui_event_to_js_refresh()
    test_ui_event_to_js_done_preserves_end_of_batch_behavior()
    test_ui_event_to_js_unknown_is_noop()
    test_ui_event_to_js_is_the_central_apply_point()
    print("\nProgressive-appearance (progress throttle/coalesce) checks:")
    test_event_queue_coalesces_progress_into_one_batch()
    test_event_queue_progress_respects_throttle()
    test_event_queue_progress_folds_into_done()
    test_event_queue_progress_does_not_break_non_progress_coalescing_rules()
    test_ui_event_to_js_progress_is_single_render()
    test_process_dropped_paths_emits_progress_per_track()
    print(f"\nResults: {passed} passed, {failed} failed, {passed + failed} total")
    print("STATUS:", "ALL TESTS PASSED" if not failed else "FAILURES")
    sys.exit(1 if failed else 0)
