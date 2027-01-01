#!/usr/bin/env python3
"""Behavior tests for the topic-level Socratic IR v4 state manager.

Every test uses a temporary vault, state directory, and fake ``orca-ir-queue``
CLI.  No fixture reads or writes the real queue, vault, or skills mirror.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import socratic_ir as si  # noqa: E402


FAKE_CLI = r'''#!/usr/bin/env python3
import copy
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

def root():
    return Path(os.environ.get("ORCA_IR_QUEUE_STATE_DIR", str(Path.home() / ".local/state/orca-ir-queue")))

def load():
    path = root() / "queue.json"
    if not path.exists():
        return {"schemaVersion": 1, "items": []}
    return json.loads(path.read_text(encoding="utf-8"))

def save(doc):
    root().mkdir(parents=True, exist_ok=True)
    path = root() / "queue.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)

def flags(argv):
    out = {}
    i = 0
    while i < len(argv):
        item = argv[i]
        if not item.startswith("--"):
            i += 1
            continue
        key = item[2:]
        if "=" in key:
            key, out[key] = key.split("=", 1)
            i += 1
        elif key in ("json", "dry-run", "upsert"):
            out[key] = True
            i += 1
        else:
            out[key] = argv[i + 1] if i + 1 < len(argv) else ""
            i += 2
    return out

def select(doc, op):
    matches = []
    for item in doc["items"]:
        if op.get("id") and item.get("id") != op["id"]:
            continue
        if op.get("sourcePath") and item.get("sourcePath") != op["sourcePath"]:
            continue
        if op.get("topicId") and item.get("topicId") != op["topicId"]:
            continue
        matches.append(item)
    if len(matches) != 1:
        raise SystemExit(json.dumps({"ok": False, "code": "BAD_SELECTOR", "error": str(op)}))
    return matches[0]

def apply(doc, op):
    kind = op["op"]
    if kind in ("add", "upsert"):
        data = op["input"]
        item = next((x for x in doc["items"] if x.get("sourcePath") == data["sourcePath"] and x.get("sourceKind") == data["sourceKind"]), None)
        if item is None:
            item = {
                "id": data.get("id") or "iq_" + str(len(doc["items"]) + 1),
                "kind": data.get("kind", "input"),
                "sourceKind": data["sourceKind"],
                "sourcePath": data["sourcePath"],
                "blockId": data.get("blockId"),
                "topicId": data.get("topicId"),
                "status": data.get("status", "active"),
                "priority": data.get("priority", 5),
                "nextReviewAt": data.get("nextReviewAt", "2027-01-01"),
                "intervalDays": data.get("intervalDays", 1),
                "lastReviewedAt": data.get("lastReviewedAt"),
                "deferCount": 0,
                "doneReason": data.get("doneReason"),
                "graduated": bool(data.get("graduated", False)),
                "tags": list(data.get("tags") or []),
                "createdAt": now(),
            }
            doc["items"].append(item)
        else:
            for key in ("title", "status", "nextReviewAt", "intervalDays", "lastReviewedAt", "doneReason", "graduated", "topicId", "tags"):
                if key in data:
                    item[key] = data[key]
        item.update({key: value for key, value in data.items() if key not in ("priority",) or item.get("priority") is None})
        item.setdefault("title", data.get("title") or data["sourcePath"])
        item["updatedAt"] = now()
        return {"op": kind, "item": item, "upserted": kind == "upsert"}
    if kind == "update":
        item = select(doc, op)
        allowed = {"title", "priority", "nextReviewAt", "intervalDays", "lastReviewedAt", "graduated", "topicId", "tags"}
        for key, value in op["patch"].items():
            if key in allowed:
                item[key] = value
        item["updatedAt"] = now()
        return {"op": kind, "item": item}
    if kind == "reschedule":
        item = select(doc, op)
        item["deferCount"] = int(item.get("deferCount") or 0) + 1
        item["lastReviewedAt"] = now()
        if op.get("date"):
            item["nextReviewAt"] = op["date"]
            base = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
            target = datetime.strptime(op["date"][:10], "%Y-%m-%d").astimezone()
            item["intervalDays"] = max(0, (target - base).days)
        else:
            days = int(op.get("days", 2))
            item["intervalDays"] = days
            item["nextReviewAt"] = (datetime.now().astimezone() + timedelta(days=days)).date().isoformat()
        if op.get("reason"):
            item["rescheduleReason"] = op["reason"]
        return {"op": kind, "item": item}
    if kind == "done":
        item = select(doc, op)
        item["status"] = "done"
        item["doneReason"] = op.get("reason", "completed")
        if op.get("reason") == "graduated":
            item["graduated"] = True
        return {"op": kind, "item": item}
    if kind == "remove":
        item = select(doc, op)
        doc["items"] = [x for x in doc["items"] if x is not item]
        return {"op": kind, "removedId": item["id"]}
    if kind == "resume":
        item = select(doc, op)
        item["status"] = "active"
        item["doneReason"] = None
        if op.get("due"):
            item["nextReviewAt"] = op["due"]
        return {"op": kind, "item": item}
    raise SystemExit("unknown op")

def main():
    argv = sys.argv[1:]
    command, opts = (argv[0], flags(argv[1:])) if argv else ("help", {})
    if os.environ.get("FAKE_ORCA_SLEEP_SEC"):
        time.sleep(float(os.environ["FAKE_ORCA_SLEEP_SEC"]))
    if os.environ.get("FAKE_ORCA_BAD_JSON") == "1":
        print("{bad-json")
        return 0
    if os.environ.get("FAKE_ORCA_FAIL_CMD") == command:
        print(json.dumps({"ok": False, "code": "INJECTED", "error": "injected"}), file=sys.stderr)
        return int(os.environ.get("FAKE_ORCA_EXIT_CODE", "2"))
    doc = load()
    with (root() / "cli-calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"argv": argv, "ops": []}, ensure_ascii=False) + "\n")
    if command == "list":
        items = list(doc["items"])
        if opts.get("status", "all") != "all":
            items = [x for x in items if x.get("status") == opts["status"]]
        if opts.get("source-kind", "all") != "all":
            items = [x for x in items if x.get("sourceKind") == opts["source-kind"]]
        print(json.dumps({"ok": True, "items": items}, ensure_ascii=False))
        return 0
    if command == "sync-batch":
        ops = json.loads(Path(opts["spec"]).read_text(encoding="utf-8"))
        with (root() / "cli-calls.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"argv": argv, "ops": ops}, ensure_ascii=False) + "\n")
        draft = copy.deepcopy(doc)
        results = [apply(draft, op) for op in ops]
        if not opts.get("dry-run"):
            save(draft)
        print(json.dumps({"ok": True, "dryRun": bool(opts.get("dry-run")), "results": results}, ensure_ascii=False))
        return 0
    print(json.dumps({"ok": False, "code": "UNKNOWN", "error": command}), file=sys.stderr)
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
'''


def topic_markdown(title: str, *, status: str = "生长中", h2s=None, notes: str = "") -> str:
    headings = h2s or ["主张甲", "主张乙"]
    body = "\n".join(f"## {heading}\n\n正文 [^{index}]。\n" for index, heading in enumerate(headings, start=1))
    return (
        "---\n"
        "tags:\n"
        "  - Area/测试\n"
        f"状态: {status}\n"
        "---\n"
        f"# {title}\n\n"
        f"{body}\n"
        "## 开放问题\n\n"
        "- 尚未解决的问题 [^open]。\n\n"
        f"{notes}\n"
    )


DEFAULT_NOTES = """[^1]: [卡甲](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^2]: [卡乙](marginnote4app://note/BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF)
[^open]: [开放卡](marginnote4app://note/11111111-2222-3333-4444-555555555555)"""


def make_queue_item(
    source_path: str,
    item_id: str,
    *,
    source_kind: str = "study",
    status: str = "active",
    priority=5,
    next_review="2026-12-20T04:00:00.000Z",
    block_id=None,
    guide_point_kind=None,
    title=None,
    topic_id=None,
    graduated: bool = False,
    done_reason=None,
) -> dict:
    stem = Path(source_path).stem
    return {
        "id": item_id,
        "kind": "input",
        "sourceKind": source_kind,
        "sourcePath": source_path,
        "blockId": block_id,
        "topicId": topic_id if topic_id is not None else (stem if source_kind == "study" else None),
        "title": title or stem,
        "guidePointKind": guide_point_kind,
        "status": status,
        "priority": priority,
        "nextReviewAt": next_review,
        "intervalDays": 2,
        "lastReviewedAt": None,
        "deferCount": 0,
        "doneReason": done_reason,
        "graduated": graduated,
        "tags": [],
        "createdAt": "2026-12-01T00:00:00.000Z",
        "updatedAt": "2026-12-01T00:00:00.000Z",
    }


class SocraticIrTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.state_dir = self.root / "orca-state"
        (self.vault / "05_Study").mkdir(parents=True)
        self.state_dir.mkdir(parents=True)
        self.fake_bin = self.root / "fake-orca-ir-queue.py"
        self.fake_bin.write_text(FAKE_CLI, encoding="utf-8")
        self.fake_bin.chmod(self.fake_bin.stat().st_mode | stat.S_IXUSR)
        patch = mock.patch.dict(
            os.environ,
            {
                "ORCA_IR_QUEUE_BIN": str(self.fake_bin),
                "ORCA_IR_QUEUE_STATE_DIR": str(self.state_dir),
            },
            clear=False,
        )
        patch.start()
        self.addCleanup(patch.stop)

    @property
    def queue_path(self) -> Path:
        return self.state_dir / "queue.json"

    def topic(self, topic_id="T1", title="测试课题", **kwargs) -> Path:
        path = self.vault / "05_Study" / f"{topic_id}.md"
        options = {"notes": DEFAULT_NOTES, **kwargs}
        path.write_text(topic_markdown(title, **options), encoding="utf-8")
        return path

    def write_queue(self, items) -> None:
        self.queue_path.write_text(json.dumps({"schemaVersion": 1, "items": items}, ensure_ascii=False), encoding="utf-8")

    def read_queue(self) -> dict:
        return json.loads(self.queue_path.read_text(encoding="utf-8"))

    def state_path(self, topic_id="T1") -> Path:
        return self.state_dir / "socratic-state" / f"{topic_id}.json"

    def write_raw_state(self, topic_id: str, state) -> Path:
        path = self.state_path(topic_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def v4_state(self, topic_id="T1", *, title="测试课题", stage="S2", started=None, mastered=None, graduated=False, graduated_at=None, saved=None, updated="2026-12-20T00:00:00.000Z"):
        return {
            "schemaVersion": 4,
            "topicId": topic_id,
            "relPath": f"05_Study/{topic_id}.md",
            "title": title,
            "stage": stage,
            "startedAt": started,
            "masteredAt": mastered,
            "graduated": graduated,
            "graduatedAt": graduated_at,
            "savedState": saved,
            "updatedAt": updated,
        }

    def write_state(self, topic_id="T1", **kwargs) -> dict:
        state = self.v4_state(topic_id, **kwargs)
        self.write_raw_state(topic_id, state)
        return state

    def text_file(self, text="resume from:\nTopic: 测试课题\nSkill map:\n- L3 — 主张甲\n", name="saved.txt") -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = si.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, argv):
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 0, msg=err)
        return json.loads(out)

    def base_args(self, command, *extra):
        return [command, "--vault", str(self.vault), "--state-dir", str(self.state_dir), *extra, "--json"]

    def calls(self):
        path = self.state_dir / "cli-calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestTimeAndSchema(SocraticIrTestCase):
    def test_schema_version_is_v4(self):
        self.assertEqual(si.SCHEMA_VERSION, 4)
        self.assertEqual(si.STATE_SCHEMA_VERSION, 4)
        self.assertEqual(si.EXPORT_SCHEMA_VERSION, 2)
        self.assertEqual(si.ANKI_RELEASE_MIN_LEVEL, 1)
        self.assertEqual(si.SOURCE_DECK_LABEL, "orca-ir-queue")
        self.assertEqual(si.STUDY_REL, "05_Study")

    def test_valid_v4_state_has_exact_keys(self):
        state = si.validate_state_v4(self.v4_state(started="2026-12-20T00:00:00.000Z"))
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["schemaVersion"], 4)
        self.assertEqual(state["topicId"], "T1")
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(state["startedAt"], "2026-12-20T00:00:00.000Z")
        self.assertIsNone(state["masteredAt"])
        self.assertFalse(state["graduated"])

    def test_v4_state_rejects_missing_required_field(self):
        state = self.v4_state()
        state.pop("savedState")
        with self.assertRaises(ValueError):
            si.validate_state_v4(state)

    def test_v4_state_rejects_unknown_legacy_field(self):
        state = self.v4_state()
        state["subskills"] = []
        with self.assertRaises(ValueError):
            si.validate_state_v4(state)

    def test_v4_state_rejects_invalid_stage_and_bool(self):
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "stage": "S1"})
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "schemaVersion": True})
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "graduated": "yes"})
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "topicId": " "})

    def test_v4_state_rejects_non_utc_or_invalid_timestamp(self):
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "updatedAt": "2027-02-31T00:00:00Z"})
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "startedAt": "2026-12-20T08:00:00+08:00"})
        with self.assertRaises(ValueError):
            si.validate_state_v4({**self.v4_state(), "updatedAt": "  "})

    def test_parse_date_key_accepts_calendar_date(self):
        self.assertEqual(si.parse_date_key("2027-02-28"), "2027-02-28")
        self.assertEqual(si.parse_date_key(" 2027-02-28 "), "2027-02-28")
        self.assertEqual(si.date_key_add_days("2027-02-28", 1), "2027-03-01")
        self.assertEqual(si.date_key_add_days("2028-02-28", 1), "2028-02-29")
        self.assertEqual(si.date_key_add_days("2028-02-29", 365), "2029-02-28")
        self.assertEqual(si.parse_date_key("2024-02-29"), "2024-02-29")

    def test_parse_date_key_rejects_bad_calendar_and_whitespace(self):
        with self.assertRaises(ValueError):
            si.parse_date_key("2027-02-31")
        with self.assertRaises(ValueError):
            si.parse_date_key("2027-13-01")
        with self.assertRaises(ValueError):
            si.parse_date_key("")
        with self.assertRaises(ValueError):
            si.parse_date_key("   ")
        with self.assertRaises(ValueError):
            si.parse_date_key(None)

    def test_date_key_to_iso_uses_local_day_start(self):
        expected = datetime.strptime("2027-01-03", "%Y-%m-%d").astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(si.date_key_to_iso("2027-01-03"), expected)
        self.assertTrue(si.date_key_to_iso("2027-01-03").endswith("Z"))
        self.assertEqual(len(si.date_key_to_iso("2027-01-03")), 24)
        self.assertEqual(si.iso_to_local_date_key(si.date_key_to_iso("2027-01-03")), "2027-01-03")
        with self.assertRaises(ValueError):
            si.date_key_to_iso("2027-02-31")

    def test_normalize_utc_iso_converts_offsets_to_z(self):
        self.assertEqual(si.normalize_utc_iso("2027-01-03T08:30:00+08:00"), "2027-01-03T00:30:00.000Z")
        self.assertEqual(si.normalize_utc_iso("2027-01-02T19:30:00-05:00"), "2027-01-03T00:30:00.000Z")
        self.assertEqual(si.normalize_utc_iso("2027-01-03T00:30:00Z"), "2027-01-03T00:30:00.000Z")
        self.assertIsNone(si.normalize_utc_iso(""))
        self.assertIsNone(si.normalize_utc_iso("   "))
        self.assertIsNone(si.normalize_utc_iso("2027-02-31T00:00:00Z"))

    def test_utc_now_is_strict_utc_millisecond_iso(self):
        clock = datetime.now(timezone.utc)
        before = clock.replace(microsecond=(clock.microsecond // 1000) * 1000)
        value = si.utc_now_iso()
        after = datetime.now(timezone.utc)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        self.assertRegex(value, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertIsNotNone(parsed)
        self.assertGreaterEqual(parsed, before)
        self.assertLessEqual(parsed, after)
        self.assertEqual(value[-1], "Z")
        self.assertEqual(value[10], "T")
        self.assertEqual(len(value), 24)


class TestPathBoundaries(SocraticIrTestCase):
    def test_safe_resolve_accepts_real_relative_file(self):
        file_path = self.topic()
        resolved = si.safe_resolve_under(self.vault, "05_Study/T1.md")
        self.assertEqual(resolved, file_path.resolve())
        self.assertTrue(resolved.is_file())
        self.assertTrue(resolved.is_relative_to(self.vault.resolve()))
        self.assertEqual(resolved.name, "T1.md")
        self.assertEqual(resolved.parent.name, "05_Study")

    def test_normalize_rel_path_accepts_legitimate_relative_path(self):
        self.topic()
        value = si.normalize_rel_path("05_Study/T1.md", self.vault)
        self.assertEqual(value, "05_Study/T1.md")
        self.assertNotIn("\\", value)
        self.assertFalse(value.startswith("/"))
        self.assertEqual(Path(value).name, "T1.md")
        self.assertEqual(Path(value).parent.name, "05_Study")

    def test_safe_resolve_rejects_parent_traversal(self):
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/../../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/../05_Study/T1.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "..\\outside.md")

    def test_normalize_rel_path_rejects_parent_traversal(self):
        with self.assertRaises(ValueError):
            si.normalize_rel_path("../vault-evil/T1.md", self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("05_Study/../../secret.md", self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("05_Study/..hidden.md/../T1.md", self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("", self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("   ", self.vault)

    def test_safe_resolve_rejects_absolute_and_drive_paths(self):
        outside = self.root / "outside.md"
        outside.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, str(outside))
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "/etc/passwd")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "C:/Windows/system.ini")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "\x00")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "")

    def test_normalize_rel_path_accepts_absolute_inside_root(self):
        file_path = self.topic()
        value = si.normalize_rel_path(str(file_path), self.vault)
        self.assertEqual(value, "05_Study/T1.md")
        self.assertFalse(Path(value).is_absolute())
        self.assertEqual(si.safe_resolve_under(self.vault, value), file_path.resolve())
        self.assertTrue(value.startswith("05_Study/"))
        self.assertEqual(value.count(".."), 0)

    def test_normalize_rel_path_rejects_absolute_outside_root(self):
        outside = self.root / "outside.md"
        outside.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            si.normalize_rel_path(str(outside), self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("/etc/passwd", self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path(str(self.root / "other" / "T1.md"), self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("", self.vault)

    def test_safe_resolve_rejects_symlink_escape(self):
        outside = self.root / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        link = self.vault / "05_Study" / "escape.md"
        link.symlink_to(outside)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/escape.md")
        self.assertEqual(outside.read_text(encoding="utf-8"), "secret")
        self.assertTrue(link.is_symlink())
        self.assertFalse(link.resolve().is_relative_to(self.vault.resolve()))

    def test_normalize_rel_path_rejects_symlink_escape(self):
        outside_dir = self.root / "outside-dir"
        outside_dir.mkdir()
        outside = outside_dir / "T1.md"
        outside.write_text("secret", encoding="utf-8")
        link = self.vault / "05_Study" / "linked-dir"
        link.symlink_to(outside_dir, target_is_directory=True)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("05_Study/linked-dir/T1.md", self.vault)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/linked-dir/T1.md")
        with self.assertRaises(ValueError):
            si.normalize_rel_path(str(link / "T1.md"), self.vault)
        self.assertEqual(outside.read_text(encoding="utf-8"), "secret")
        self.assertTrue(link.is_symlink())

    def test_safe_resolve_rejects_sibling_prefix_collision(self):
        sibling = Path(str(self.vault) + "-evil")
        sibling.mkdir()
        evil = sibling / "T1.md"
        evil.write_text("evil", encoding="utf-8")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, str(evil))
        with self.assertRaises(ValueError):
            si.normalize_rel_path(str(evil), self.vault)
        self.assertFalse(si.safe_resolve_under(self.vault, "05_Study").is_relative_to(sibling))
        self.assertNotEqual(self.vault.resolve().name, sibling.resolve().name)
        self.assertEqual(evil.read_text(encoding="utf-8"), "evil")

    def test_safe_resolve_rejects_symlink_loop(self):
        loop_a = self.root / "loop-a"
        loop_b = self.root / "loop-b"
        loop_a.symlink_to(loop_b)
        loop_b.symlink_to(loop_a)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.root, "loop-a/file.md")
        self.assertTrue(loop_a.is_symlink())
        self.assertTrue(loop_b.is_symlink())
        self.assertEqual(si.safe_resolve_under(self.root, "orca-state").name, "orca-state")

    def test_state_paths_stay_inside_state_dir(self):
        state_path = si.socratic_state_path(self.state_dir, "T1")
        self.write_state()
        state_file = self.state_path()
        self.assertEqual(state_path, state_file.resolve())
        self.assertTrue(state_path.is_relative_to(self.state_dir.resolve()))
        self.assertEqual(state_path.name, "T1.json")
        self.assertEqual(state_path.parent.name, "socratic-state")

    def test_state_path_rejects_bad_topic_id(self):
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "../T1")
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "a/b")
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "a\\b")
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "..")
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, " ")

    def test_socratic_state_dir_symlink_escape_is_rejected(self):
        outside = self.root / "outside-state"
        outside.mkdir()
        link = self.state_dir / "socratic-state"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "T1")
        with self.assertRaises(ValueError):
            si.resolve_socratic_state_dir(self.state_dir)
        self.assertTrue(link.is_symlink())
        self.assertFalse((outside / "T1.json").exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_topic_selector_accepts_id_filename_relative_and_absolute(self):
        file_path = self.topic()
        self.assertEqual(si.resolve_topic_selector("T1", self.vault)[0], "T1")
        self.assertEqual(si.resolve_topic_selector("T1.md", self.vault)[1], "05_Study/T1.md")
        self.assertEqual(si.resolve_topic_selector("05_Study/T1.md", self.vault)[2], file_path.resolve())
        self.assertEqual(si.resolve_topic_selector(str(file_path), self.vault)[2], file_path.resolve())
        with self.assertRaises(FileNotFoundError):
            si.resolve_topic_selector("missing", self.vault)
        with self.assertRaises(ValueError):
            si.resolve_topic_selector("../T1", self.vault)

    def test_resolve_state_dir_uses_explicit_then_env_then_default(self):
        explicit = self.root / "explicit"
        self.assertEqual(si.resolve_state_dir(str(explicit)), explicit.resolve())
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_STATE_DIR": str(self.root / "env")}, clear=False):
            self.assertEqual(si.resolve_state_dir(None), (self.root / "env").resolve())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(si.resolve_state_dir(None), Path.home() / ".local/state/orca-ir-queue")

    def test_resolve_external_path_accepts_absolute_and_home(self):
        target = self.root / "external" / "priorities.json"
        target.parent.mkdir()
        self.assertEqual(si.resolve_external_path(str(target)), target.resolve())
        self.assertEqual(si.resolve_external_path(target), target.resolve())
        self.assertEqual(si.resolve_external_path("~/priorities.json").name, "priorities.json")
        with self.assertRaises(ValueError):
            si.resolve_external_path("   ")
        with self.assertRaises(ValueError):
            si.resolve_external_path("bad\x00path")

    def test_iter_safe_children_ignores_symlinks_and_non_files(self):
        (self.vault / "05_Study" / "real.md").write_text("x", encoding="utf-8")
        outside = self.root / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        (self.vault / "05_Study" / "link.md").symlink_to(outside)
        (self.vault / "05_Study" / "dir").mkdir()
        names = si.iter_safe_files(self.vault, "05_Study", suffix=".md")
        self.assertEqual(names, ["05_Study/real.md"])
        self.assertNotIn("05_Study/link.md", names)
        self.assertNotIn("05_Study/dir", names)

    def test_atomic_write_uses_contained_temp_and_replaces_atomically(self):
        path = si.socratic_state_path(self.state_dir, "T1")
        si.atomic_write_json(path, {"a": 1})
        first = json.loads(path.read_text(encoding="utf-8"))
        si.atomic_write_json(path, {"a": 2})
        second = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(first, {"a": 1})
        self.assertEqual(second, {"a": 2})
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        self.assertTrue(path.is_file())


class TestMarkdownAndPriority(SocraticIrTestCase):
    def test_frontmatter_parses_scalars_lists_and_quotes(self):
        parsed = si.parse_frontmatter(topic_markdown("标题", status="常青", h2s=["一"]))
        self.assertEqual(parsed["状态"], "常青")
        self.assertEqual(parsed["tags"], ["Area/测试"])
        self.assertIsInstance(parsed["tags"], list)
        self.assertNotIn("missing", parsed)
        self.assertEqual(si.parse_frontmatter("no frontmatter"), {})

    def test_h1_title_parses_first_heading_only(self):
        text = "# 第一标题\n\n## 第二级\n\n# 后面的标题\n"
        self.assertEqual(si.parse_h1_title(text), "第一标题")
        self.assertEqual(si.parse_h1_title("## 只有二级"), None)
        self.assertEqual(si.parse_h1_title(""), None)
        self.assertEqual(si.parse_h1_title("#   带空格   "), "带空格")

    def test_h2_parser_skips_open_questions_and_fences(self):
        text = "## 甲\n```python\n## 假标题\n```\n## 乙\n## 开放问题\n## 不应出现\n"
        claims = si.parse_h2_claims(text)
        self.assertEqual(claims, ["甲", "乙"])
        self.assertNotIn("开放问题", claims)
        self.assertNotIn("假标题", claims)
        self.assertEqual(len(claims), 2)

    def test_h2_sections_extract_non_open_notes_only(self):
        text = topic_markdown("题", notes=DEFAULT_NOTES)
        sections = si.parse_h2_sections_with_notes(text)
        self.assertEqual([item["h2"] for item in sections], ["主张甲", "主张乙"])
        self.assertEqual(sections[0]["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(sections[1]["noteIds"], ["BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertNotIn("11111111-2222-3333-4444-555555555555", sections[0]["noteIds"])
        self.assertEqual([item["id"] for item in sections], ["SS1", "SS2"])

    def test_footnote_continuations_and_multiple_urls_are_deduplicated(self):
        text = """## 甲
正文 [^a]。
## 开放问题
[^a]: 首行
  续行 [卡A](marginnote4app://note/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee)
  再续 [卡B](marginnote4app://note/11111111-2222-3333-4444-555555555555)
  重复 [卡A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
"""
        sections = si.parse_h2_sections_with_notes(text)
        self.assertEqual(len(sections), 1)
        self.assertEqual(len(sections[0]["noteIds"]), 2)
        self.assertEqual(sections[0]["noteIds"][0], "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
        self.assertEqual(sections[0]["noteIds"][1], "11111111-2222-3333-4444-555555555555")

    def test_raw_url_in_body_without_footnote_reference_is_not_released(self):
        text = "## 甲\n正文 [链接](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)\n## 开放问题\n"
        sections = si.parse_h2_sections_with_notes(text)
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]["noteIds"], [])
        self.assertEqual(sections[0]["h2"], "甲")
        self.assertEqual(si.parse_h2_claims(text), ["甲"])

    def test_fm_list_normalizes_scalar_and_deduplicates(self):
        self.assertEqual(si.extract_fm_list({"x": "a"}, "x"), ["a"])
        self.assertEqual(si.extract_fm_list({"x": ["a", "a", " b ", ""]}, "x"), ["a", "b"])
        self.assertEqual(si.extract_fm_list({}, "x"), [])
        self.assertEqual(si.extract_fm_tags({"tags": "doing"}), ["doing"])

    def test_business_priority_doing_is_eight(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["doing"]}), 8)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["doing", "Area/x"]}), 8)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": "doing"}), 8)
        self.assertNotEqual(si.derive_business_priority(self.vault, {"tags": ["doing"]}), 3)

    def test_business_priority_active_project_alias_hit_is_eight(self):
        projects = self.vault / "04_Project"
        projects.mkdir()
        (projects / "P1.md").write_text(
            "---\ntags:\n  - doing\n  - Project/Alpha\naliases:\n  - 项目甲\n---\n# P1\n",
            encoding="utf-8",
        )
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["项目甲"]}), 8)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Project/Alpha"]}), 8)
        self.assertEqual(si.collect_active_project_labels(self.vault), ["Project/Alpha", "项目甲"])
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Area/无关"]}), 5)

    def test_business_priority_ignores_project_without_doing(self):
        projects = self.vault / "04_Project"
        projects.mkdir()
        (projects / "P2.md").write_text(
            "---\ntags:\n  - Project/Beta\naliases:\n  - 项目乙\n---\n# P2\n",
            encoding="utf-8",
        )
        self.assertEqual(si.collect_active_project_labels(self.vault), [])
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Project/Beta"]}), 3)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["项目乙"]}), 3)
        self.assertEqual(si.derive_business_priority(self.vault, {}), 3)

    def test_business_priority_area_only_is_five(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Area/甲"]}), 5)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": "Area/甲"}), 5)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["area/甲"]}), 3)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Area/"]}), 5)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Area/甲", "doing"]}), 8)

    def test_active_project_scan_ignores_symlink_escape(self):
        outside = self.root / "outside-project.md"
        outside.write_text("---\ntags:\n  - doing\n  - Project/秘密\n---\n", encoding="utf-8")
        projects = self.vault / "04_Project"
        projects.mkdir()
        (projects / "escape.md").symlink_to(outside)
        labels = si.collect_active_project_labels(self.vault)
        self.assertEqual(labels, [])
        self.assertNotIn("Project/秘密", labels)
        self.assertTrue((projects / "escape.md").is_symlink())
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Project/秘密"]}), 3)

    def test_numeric_priority_rejects_bool_nan_inf_and_strings(self):
        self.assertEqual(si.numeric_priority(True, 4), 4)
        self.assertEqual(si.numeric_priority(float("nan"), 4), 4)
        self.assertEqual(si.numeric_priority(float("inf"), 4), 4)
        self.assertEqual(si.numeric_priority("7", 4), 7)
        self.assertEqual(si.numeric_priority("7.5", 4), 7.5)
        self.assertEqual(si.numeric_priority("not-number", 4), 4)

    def test_clamp_business_priority_is_one_to_ten(self):
        self.assertEqual(si.clamp_business_priority(-4, 5), 1)
        self.assertEqual(si.clamp_business_priority(0, 5), 1)
        self.assertEqual(si.clamp_business_priority(11, 5), 10)
        self.assertEqual(si.clamp_business_priority(float("nan"), 6), 6)
        self.assertEqual(si.clamp_business_priority(True, 6), 6)
        self.assertEqual(si.clamp_business_priority("8", 6), 8)

    def test_queue_item_tags_keeps_only_project_and_area(self):
        tags = ["Project/A", "Area/B", "topic", "Status/doing", "doing", "Area/C"]
        self.assertEqual(si.queue_item_tags({"tags": tags}), ["Project/A", "Area/B", "Area/C"])
        self.assertEqual(si.queue_item_tags({"tags": []}), [])
        self.assertNotIn("doing", si.queue_item_tags({"tags": tags}))
        self.assertNotIn("topic", si.queue_item_tags({"tags": tags}))


class TestQueueAndDue(SocraticIrTestCase):
    def test_queue_merges_active_due_study_and_guide(self):
        self.topic("S1", "学习题")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G1.md").write_text("# 指南\n", encoding="utf-8")
        self.write_queue([
            make_queue_item("05_Study/S1.md", "study-1", priority=6),
            make_queue_item("07_Resource/G1.md", "guide-1", source_kind="guide", priority=5, block_id="B1", guide_point_kind="snag", title="[卡点] 问题"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual(report["totalDueCount"], 2)
        self.assertEqual(report["dueStudyCount"], 1)
        self.assertEqual(report["dueGuideCount"], 1)
        self.assertEqual(report["dueS3Count"], 0)
        self.assertEqual([item["kind"] for item in report["items"]], ["study", "guide"])
        self.assertEqual(report["items"][0]["topicId"], "S1")
        self.assertEqual(report["items"][1]["blockId"], "B1")

    def test_queue_guide_item_has_explicit_metadata(self):
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G1.md").write_text("# 指南\n", encoding="utf-8")
        self.write_queue([make_queue_item("07_Resource/G1.md", "guide-1", source_kind="guide", priority=7, block_id="B1", guide_point_kind="snag", title="[卡点] 问题")])
        item = self.run_json(self.base_args("queue", "--today", "2026-12-20"))["items"][0]
        self.assertEqual(item["kind"], "guide")
        self.assertEqual(item["sourceKind"], "guide")
        self.assertEqual(item["guidePointKind"], "snag")
        self.assertEqual(item["itemId"], "B1")
        self.assertEqual(item["pointId"], "guide-1")
        self.assertIsNone(item["stage"])

    def test_queue_study_item_has_topic_level_state_summary(self):
        self.topic("S1", "学习题")
        self.write_state("S1", title="学习题", started="2026-12-19T00:00:00.000Z")
        self.write_queue([make_queue_item("05_Study/S1.md", "study-1", priority=6)])
        item = self.run_json(self.base_args("queue", "--today", "2026-12-20"))["items"][0]
        self.assertEqual(item["kind"], "study")
        self.assertEqual(item["topicId"], "S1")
        self.assertEqual(item["itemId"], "S1")
        self.assertEqual(item["pointId"], "study-1")
        self.assertEqual(item["stage"], "S2")
        self.assertTrue(item["started"])
        self.assertEqual(item["title"], "学习题")

    def test_queue_includes_unstarted_study(self):
        self.topic("S1", "待开练题")
        self.write_queue([make_queue_item("05_Study/S1.md", "study-1")])
        item = self.run_json(self.base_args("queue", "--today", "2026-12-20"))["items"][0]
        self.assertEqual(item["kind"], "study")
        self.assertEqual(item["stage"], "S2")
        self.assertFalse(item["started"])
        self.assertFalse(item["graduated"])
        self.assertIsNone(item["startedAt"])
        self.assertEqual(item["title"], "待开练题")

    def test_queue_excludes_suspended_and_terminal_non_graduated(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", status="suspended"),
            make_queue_item("05_Study/B.md", "b", status="done", done_reason="archived"),
            make_queue_item("05_Study/C.md", "c", status="active"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["C"])
        self.assertEqual(report["totalDueCount"], 1)
        self.assertEqual(report["excludedCount"], 2)
        self.assertEqual(report["invalidCount"], 0)

    def test_queue_excludes_future_and_invalid_timestamps(self):
        self.topic("A", "未来")
        self.topic("B", "坏日期")
        self.topic("C", "到期")
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", next_review="2026-12-23T12:00:00.000Z"),
            make_queue_item("05_Study/B.md", "b", next_review="2027-02-31T00:00:00.000Z"),
            make_queue_item("05_Study/C.md", "c", next_review="2026-12-20T00:00:00.000Z"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["C"])
        self.assertEqual(report["totalDueCount"], 1)
        self.assertEqual(report["invalidCount"], 1)
        self.assertEqual(report["invalidItems"][0]["topicId"], "B")
        self.assertIn("nextReviewAt", report["invalidItems"][0]["error"])

    def test_queue_excludes_stub_topics(self):
        self.topic("S1", "雏形题", status="雏形")
        self.topic("S2", "生长题", status="生长中")
        self.write_queue([
            make_queue_item("05_Study/S1.md", "s1"),
            make_queue_item("05_Study/S2.md", "s2"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["S2"])
        self.assertEqual(report["totalDueCount"], 1)
        self.assertEqual(report["excludedCount"], 1)
        self.assertNotIn("S1", [item["topicId"] for item in report["items"]])

    def test_due_s3_is_separate_and_active_only(self):
        self.topic("S3", "压测题")
        self.write_state("S3", title="压测题", stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z")
        self.write_queue([make_queue_item("05_Study/S3.md", "study-3", priority=8)])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual(report["items"], [])
        self.assertEqual(report["dueS3Count"], 1)
        self.assertEqual(report["dueS3"][0]["topicId"], "S3")
        self.assertEqual(report["dueS3"][0]["stage"], "S3")
        self.assertEqual(report["dueS3"][0]["kind"], "study")
        self.assertEqual(report["totalDueCount"], 0)

    def test_graduated_topic_is_not_in_ordinary_or_s3_queue(self):
        self.topic("G", "常青题", status="常青")
        self.write_state("G", title="常青题", stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        self.write_queue([make_queue_item("05_Study/G.md", "g", status="done", done_reason="graduated", graduated=True)])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual(report["items"], [])
        self.assertEqual(report["dueS3"], [])
        self.assertEqual(report["totalDueCount"], 0)
        self.assertEqual(report["dueS3Count"], 0)

    def test_queue_sort_is_priority_then_time_then_item_id(self):
        for topic_id in ("A", "B", "C", "D"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "row-a", priority=5, next_review="2026-12-20T00:00:00.000Z"),
            make_queue_item("05_Study/B.md", "row-b", priority=7, next_review="2026-12-20T00:00:00.000Z"),
            make_queue_item("05_Study/C.md", "row-c", priority=7, next_review="2026-12-19T00:00:00.000Z"),
            make_queue_item("05_Study/D.md", "row-d", priority=7, next_review="2026-12-19T00:00:00.000Z"),
        ])
        items = self.run_json(self.base_args("queue", "--today", "2026-12-20"))["items"]
        self.assertEqual([item["topicId"] for item in items], ["C", "D", "B", "A"])
        self.assertEqual([item["businessPriority"] for item in items], [7, 7, 7, 5])
        self.assertEqual([item["nextReviewAt"] for item in items[:2]], ["2026-12-19T00:00:00.000Z", "2026-12-19T00:00:00.000Z"])
        self.assertEqual(items[0]["itemId"], "C")
        self.assertEqual(items[2]["itemId"], "B")

    def test_queue_has_no_periodic_dendrite_interleave(self):
        for topic_id in ("A", "B", "C", "D"):
            self.topic(topic_id, topic_id)
        items = [make_queue_item(f"05_Study/{name}.md", f"row-{name}", priority=8 - index, next_review=f"2026-12-{20 + index}T00:00:00.000Z") for index, name in enumerate(("A", "B", "C", "D"))]
        self.write_queue(items)
        report = self.run_json(self.base_args("queue", "--today", "2026-12-25"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["A", "B", "C", "D"])
        self.assertNotIn("slot", report["items"][0])
        self.assertNotIn("dendrite", report["items"][2])
        self.assertEqual(report["items"][2]["businessPriority"], 6)

    def test_queue_mixed_study_guide_uses_same_pure_sort(self):
        self.topic("S", "学习")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# 指南\n", encoding="utf-8")
        self.write_queue([
            make_queue_item("05_Study/S.md", "s", priority=4, next_review="2026-12-20T00:00:00.000Z"),
            make_queue_item("07_Resource/G.md", "g", source_kind="guide", priority=7, next_review="2026-12-20T00:00:00.000Z", block_id="B", guide_point_kind="base"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["kind"] for item in report["items"]], ["guide", "study"])
        self.assertEqual(report["items"][0]["businessPriority"], 7)
        self.assertEqual(report["items"][1]["businessPriority"], 4)
        self.assertEqual(report["dueGuideCount"], 1)
        self.assertEqual(report["dueStudyCount"], 1)

    def test_priority_ties_across_kinds_break_by_item_id(self):
        self.topic("Z", "Z")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# G\n", encoding="utf-8")
        self.write_queue([
            make_queue_item("05_Study/Z.md", "z-row", priority=5, next_review="2026-12-20T00:00:00.000Z"),
            make_queue_item("07_Resource/G.md", "g-row", source_kind="guide", priority=5, next_review="2026-12-20T00:00:00.000Z", block_id="A", guide_point_kind="base"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["itemId"] for item in report["items"]], ["A", "Z"])
        self.assertEqual(report["items"][0]["kind"], "guide")
        self.assertEqual(report["items"][1]["kind"], "study")
        self.assertEqual({item["businessPriority"] for item in report["items"]}, {5})

    def test_queue_deck_filter_study_and_guide(self):
        self.topic("S", "S")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# G\n", encoding="utf-8")
        self.write_queue([
            make_queue_item("05_Study/S.md", "s", priority=7),
            make_queue_item("07_Resource/G.md", "g", source_kind="guide", priority=7, block_id="B", guide_point_kind="base"),
        ])
        study = self.run_json(self.base_args("queue", "--today", "2026-12-20", "--deck", "study"))
        guide = self.run_json(self.base_args("queue", "--today", "2026-12-20", "--deck", "guide"))
        self.assertEqual([item["kind"] for item in study["items"]], ["study"])
        self.assertEqual([item["kind"] for item in guide["items"]], ["guide"])
        self.assertEqual(study["dueGuideCount"], 0)
        self.assertEqual(guide["dueStudyCount"], 0)
        self.assertEqual(study["deckFilter"], "study")
        self.assertEqual(guide["deckFilter"], "guide")

    def test_queue_exclude_accepts_comma_separated_ids(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_queue([make_queue_item(f"05_Study/{name}.md", f"row-{name}") for name in ("A", "B", "C")])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20", "--exclude", "A,row-B"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["C"])
        self.assertEqual(report["excludedCount"], 2)
        self.assertEqual(report["totalDueCount"], 1)
        self.assertNotIn("A", [item["topicId"] for item in report["items"]])
        self.assertNotIn("B", [item["topicId"] for item in report["items"]])

    def test_queue_limit_caps_only_main_items_not_due_s3(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.topic("S3", "S3")
        self.write_state("S3", title="S3", stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z")
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", priority=9),
            make_queue_item("05_Study/B.md", "b", priority=8),
            make_queue_item("05_Study/C.md", "c", priority=7),
            make_queue_item("05_Study/S3.md", "s3", priority=10),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20", "--limit", "2"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["A", "B"])
        self.assertEqual([item["topicId"] for item in report["dueS3"]], ["S3"])
        self.assertEqual(report["dueS3Count"], 1)
        self.assertEqual(report["totalDueCount"], 2)
        with self.assertRaises(ValueError):
            si.cmd_queue(self.vault, self.state_dir, type("A", (), {"today": "2026-12-20", "deck": "all", "exclude": None, "limit": 0})())

    def test_due_command_uses_same_merged_contract_as_queue(self):
        self.topic("S", "S")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# G\n", encoding="utf-8")
        self.write_queue([
            make_queue_item("05_Study/S.md", "s", priority=5),
            make_queue_item("07_Resource/G.md", "g", source_kind="guide", priority=6, block_id="B", guide_point_kind="base"),
        ])
        due = self.run_json(self.base_args("due", "--as-of", "2026-12-20"))
        queue = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual(due["items"], queue["items"])
        self.assertEqual([item["kind"] for item in due["items"]], ["guide", "study"])
        self.assertEqual(due["totalDueCount"], 2)
        self.assertEqual(due["dueS3"], [])

    def test_due_command_accepts_today_alias(self):
        self.topic("S", "S")
        self.write_queue([make_queue_item("05_Study/S.md", "s", next_review="2026-12-20")])
        report = self.run_json(self.base_args("due", "--today", "2026-12-20"))
        self.assertEqual(report["today"], "2026-12-20")
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["items"][0]["topicId"], "S")
        self.assertEqual(report["sourceDeck"], "orca-ir-queue")

    def test_queue_normalizes_offset_timestamps_for_due_and_order(self):
        for topic_id in ("A", "B"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", next_review="2026-12-20T08:00:00+08:00"),
            make_queue_item("05_Study/B.md", "b", next_review="2026-12-20T00:00:00Z"),
        ])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["A", "B"])
        self.assertEqual(report["items"][0]["nextReviewAt"], "2026-12-20T00:00:00.000Z")
        self.assertEqual(report["items"][1]["nextReviewAt"], "2026-12-20T00:00:00.000Z")
        self.assertTrue(all(item["nextReviewAt"].endswith("Z") for item in report["items"]))

    def test_queue_derives_priority_when_absent_or_nonfinite(self):
        self.topic("A", "A")
        self.topic("B", "B")
        item_a = make_queue_item("05_Study/A.md", "a")
        item_b = make_queue_item("05_Study/B.md", "b")
        item_a["priority"] = None
        item_b["priority"] = float("nan")
        self.write_queue([item_a, item_b])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual(len(report["items"]), 2)
        self.assertEqual({item["businessPriority"] for item in report["items"]}, {5})
        self.assertTrue(all(isinstance(item["priorityScore"], (int, float)) for item in report["items"]))
        self.assertTrue(all(1 <= item["businessPriority"] <= 10 for item in report["items"]))

    def test_queue_ignores_malformed_non_study_items_without_crashing(self):
        self.topic("A", "A")
        bad = make_queue_item("05_Study/missing.md", "missing")
        self.write_queue([bad, make_queue_item("05_Study/A.md", "a")])
        report = self.run_json(self.base_args("queue", "--today", "2026-12-20"))
        self.assertEqual([item["topicId"] for item in report["items"]], ["A"])
        self.assertEqual(report["invalidCount"], 1)
        self.assertEqual(report["invalidItems"][0]["topicId"], "missing")
        self.assertEqual(report["totalDueCount"], 1)
        self.assertEqual(report["excludedCount"], 0)


class TestTopicLifecycle(SocraticIrTestCase):
    NOW = "2026-12-20T06:30:00.000Z"

    def _queue_one(self, **kwargs):
        priority = kwargs.pop("priority", 6)
        item = make_queue_item("05_Study/T1.md", "study-1", priority=priority, **kwargs)
        self.write_queue([item])
        return item

    def test_init_creates_only_topic_level_v4_fields(self):
        self.topic()
        self._queue_one()
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("init", "--topic", "T1", "--sync-queue"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        self.assertEqual(state, report["state"])
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["schemaVersion"], 4)
        self.assertEqual(state["title"], "测试课题")
        self.assertIsNone(state["startedAt"])
        self.assertEqual(state["stage"], "S2")
        self.assertNotIn("subskills", state)
        self.assertEqual(self.read_queue()["items"][0]["title"], "[待开练] 测试课题")

    def test_init_refuses_overwrite_unless_forced(self):
        self.topic()
        self._queue_one()
        self.write_state(saved="keep me")
        failed = self.run_cli(self.base_args("init", "--topic", "T1"))
        self.assertNotEqual(failed[0], 0)
        self.assertIn("already", failed[1].lower() + failed[2].lower())
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["savedState"], "keep me")
        forced = self.run_json(self.base_args("init", "--topic", "T1", "--force"))
        self.assertEqual(forced["topicId"], "T1")
        self.assertIsNone(json.loads(self.state_path().read_text(encoding="utf-8"))["savedState"])
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["schemaVersion"], 4)
        self.assertTrue(self.state_path().is_file())

    def test_init_sync_queue_upserts_missing_item_with_derived_priority(self):
        self.topic()
        report = self.run_json(self.base_args("init", "--topic", "T1", "--sync-queue"))
        item = self.read_queue()["items"][0]
        self.assertEqual(item["sourcePath"], "05_Study/T1.md")
        self.assertEqual(item["title"], "[待开练] 测试课题")
        self.assertEqual(item["priority"], 5)
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["kind"], "input")
        self.assertEqual(item["sourceKind"], "study")
        self.assertTrue(report["commit"]["changed"])

    def test_init_dry_run_writes_neither_state_nor_queue(self):
        self.topic()
        self._queue_one(title="旧标题", priority=9)
        report = self.run_json(self.base_args("init", "--topic", "T1", "--sync-queue", "--dry-run"))
        self.assertFalse(self.state_path().exists())
        self.assertEqual(self.read_queue()["items"][0]["title"], "旧标题")
        self.assertEqual(self.read_queue()["items"][0]["priority"], 9)
        self.assertTrue(report["commit"]["dryRun"])
        self.assertEqual(report["commit"]["wroteStateCount"], 0)
        self.assertEqual(report["commit"]["wouldWriteStateCount"], 1)
        self.assertEqual(report["commit"]["wouldRunOpsCount"], 1)

    def test_record_saved_state_starts_topic_and_updates_without_defer(self):
        self.topic()
        self._queue_one(priority=7)
        saved = self.text_file()
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["startedAt"], self.NOW)
        self.assertEqual(state["savedState"], saved.read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "S2")
        self.assertIsNone(state["masteredAt"])
        self.assertEqual(item["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(item["priority"], 7)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(report["mode"], "saved")
        self.assertEqual(item["intervalDays"], 2)
        expected = datetime.strptime("2026-12-22", "%Y-%m-%d").astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(item["nextReviewAt"], expected)
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual([entry["op"] for entry in ops], ["update"])
        self.assertNotIn("priority", ops[0]["patch"])

    def test_record_existing_started_at_is_preserved(self):
        self.topic()
        self._queue_one()
        original = "2026-12-01T01:02:03.004Z"
        self.write_state(started=original, saved="old state")
        saved = self.text_file("new state")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        self.assertEqual(state["startedAt"], original)
        self.assertEqual(state["savedState"], "new state")
        self.assertEqual(state["updatedAt"], self.NOW)
        self.assertEqual(state["stage"], "S2")
        self.assertFalse(state["graduated"])
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 进行中] 测试课题")

    def test_record_without_state_file_still_starts_and_saves_queue_progress(self):
        self.topic()
        self._queue_one()
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("record", "--topic", "T1", "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        self.assertEqual(state["startedAt"], self.NOW)
        self.assertIsNone(state["savedState"])
        self.assertEqual(report["mode"], "saved")
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 0)
        self.assertEqual(self.read_queue()["items"][0]["intervalDays"], 2)
        self.assertNotIn("priority", report["pointUpdate"])

    def test_record_days_overrides_s2_pause_interval(self):
        self.topic()
        self._queue_one()
        self.write_state(started=self.NOW)
        saved = self.text_file()
        self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--days", "5", "--today", "2026-12-20"))
        item = self.read_queue()["items"][0]
        expected = datetime.strptime("2026-12-25", "%Y-%m-%d").astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(item["intervalDays"], 5)
        self.assertEqual(item["nextReviewAt"], expected)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["priority"], 6)
        self.assertEqual(item["status"], "active")
        self.assertIn("update", [entry["op"] for call in self.calls() for entry in call.get("ops") or []])

    def test_record_mastered_enters_s3_with_seven_day_interval(self):
        self.topic()
        self._queue_one(priority=8)
        saved = self.text_file("resume from:\nTopic: 测试课题\n")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--mastered", "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        expected = datetime.strptime("2026-12-27", "%Y-%m-%d").astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(state["stage"], "S3")
        self.assertEqual(state["startedAt"], self.NOW)
        self.assertEqual(state["masteredAt"], self.NOW)
        self.assertFalse(state["graduated"])
        self.assertIsNone(state["graduatedAt"])
        self.assertEqual(state["savedState"], saved.read_text(encoding="utf-8"))
        self.assertEqual(item["title"], "[S3 · 待压测] 测试课题")
        self.assertEqual(item["intervalDays"], 7)
        self.assertEqual(item["nextReviewAt"], expected)
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(report["mode"], "mastered")

    def test_record_mastered_preserves_prior_started_at(self):
        self.topic()
        self._queue_one()
        original = "2026-12-01T00:00:00.000Z"
        self.write_state(started=original)
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            self.run_json(self.base_args("record", "--topic", "T1", "--mastered", "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        self.assertEqual(state["startedAt"], original)
        self.assertEqual(state["masteredAt"], self.NOW)
        self.assertEqual(state["stage"], "S3")
        self.assertIsNone(state["savedState"])
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S3 · 待压测] 测试课题")

    def test_record_mastered_days_override_is_applied(self):
        self.topic()
        self._queue_one()
        self.write_state(started=self.NOW)
        self.run_json(self.base_args("record", "--topic", "T1", "--mastered", "--days", "3", "--today", "2026-12-20"))
        item = self.read_queue()["items"][0]
        expected = datetime.strptime("2026-12-23", "%Y-%m-%d").astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(item["intervalDays"], 3)
        self.assertEqual(item["nextReviewAt"], expected)
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["graduated"], False)
        self.assertEqual(item["priority"], 6)

    def test_record_saved_state_on_existing_s3_stays_s3(self):
        self.topic()
        self._queue_one()
        mastered = "2026-12-10T00:00:00.000Z"
        self.write_state(stage="S3", started="2026-12-01T00:00:00.000Z", mastered=mastered, saved="old")
        saved = self.text_file("new stress notes")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        self.assertEqual(state["stage"], "S3")
        self.assertEqual(state["masteredAt"], mastered)
        self.assertEqual(state["savedState"], "new stress notes")
        self.assertEqual(item["title"], "[S3 · 待压测] 测试课题")
        self.assertEqual(item["intervalDays"], 7)
        self.assertEqual(report["mode"], "saved")

    def test_record_skipped_uses_reschedule_and_increments_defer_count(self):
        self.topic()
        self._queue_one(priority=9)
        self.write_state(started="2026-12-01T00:00:00.000Z", saved="原有状态")
        report = self.run_json(self.base_args("record", "--topic", "T1", "--skipped", "--today", "2026-12-20"))
        item = self.read_queue()["items"][0]
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual([entry["op"] for entry in ops], ["reschedule"])
        self.assertEqual(item["deferCount"], 1)
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["nextReviewAt"], "2026-12-22")
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["savedState"], "原有状态")
        self.assertEqual(report["mode"], "skipped")

    def test_record_skipped_with_save_starts_topic_but_still_uses_reschedule(self):
        self.topic()
        self._queue_one(priority=4)
        saved = self.text_file("paused state")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            self.run_json(self.base_args("record", "--topic", "T1", "--skipped", "--saved-state-file", str(saved), "--today", "2026-12-20", "--days", "4"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(state["startedAt"], self.NOW)
        self.assertEqual(state["savedState"], "paused state")
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(item["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(item["nextReviewAt"], "2026-12-24")
        self.assertEqual(item["deferCount"], 1)
        self.assertEqual(item["priority"], 4)
        self.assertEqual([entry["op"] for entry in ops], ["update", "reschedule"])
        self.assertNotIn("priority", ops[0]["patch"])

    def test_record_skip_on_s3_never_demotes_stage(self):
        self.topic()
        self._queue_one()
        self.write_state(stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z")
        saved = self.text_file("stress retry")
        self.run_json(self.base_args("record", "--topic", "T1", "--skipped", "--saved-state-file", str(saved), "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        self.assertEqual(state["stage"], "S3")
        self.assertEqual(state["masteredAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(item["title"], "[S3 · 待压测] 测试课题")
        self.assertEqual(item["nextReviewAt"], "2026-12-22")
        self.assertEqual(item["deferCount"], 1)
        self.assertEqual(item["priority"], 6)

    def test_record_rejects_nonpositive_or_non_integer_days(self):
        self.topic()
        self._queue_one()
        for value in ("0", "-1"):
            code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--days", value, "--today", "2026-12-20"))
            self.assertNotEqual(code, 0)
            self.assertIn("days", (out + err).lower())
            self.assertFalse(self.state_path().exists())
        with self.assertRaises(SystemExit):
            si.build_parser().parse_args(["record", "--topic", "T1", "--days", "abc"])

    def test_record_missing_saved_state_file_fails_atomically(self):
        self.topic()
        self._queue_one(title="原队列")
        missing = self.root / "missing.txt"
        code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--saved-state-file", str(missing), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("saved", (out + err).lower())
        self.assertFalse(self.state_path().exists())
        self.assertEqual(self.read_queue()["items"][0]["title"], "原队列")
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 0)
        self.assertEqual(self.read_queue()["items"][0]["priority"], 6)
        self.assertEqual(self.calls(), [])

    def test_record_empty_or_whitespace_saved_state_is_rejected(self):
        self.topic()
        self._queue_one()
        empty = self.text_file("  \n\t\n", "empty.txt")
        code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--saved-state-file", str(empty), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("empty", (out + err).lower())
        self.assertFalse(self.state_path().exists())
        self.assertEqual(self.read_queue()["items"][0]["title"], "T1")
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 0)

    def test_record_requires_exactly_one_queue_item(self):
        self.topic()
        missing = self.run_cli(self.base_args("record", "--topic", "T1", "--today", "2026-12-20"))
        self.assertNotEqual(missing[0], 0)
        self.assertIn("no queue", (missing[1] + missing[2]).lower())
        self.assertFalse(self.state_path().exists())
        duplicate = [make_queue_item("05_Study/T1.md", "a"), make_queue_item("05_Study/T1.md", "b")]
        self.write_queue(duplicate)
        failed = self.run_cli(self.base_args("record", "--topic", "T1", "--today", "2026-12-20"))
        self.assertNotEqual(failed[0], 0)
        self.assertIn("duplicate", (failed[1] + failed[2]).lower())
        self.assertFalse(self.state_path().exists())
        self.assertEqual(len(self.read_queue()["items"]), 2)

    def test_record_rejects_graduated_topic(self):
        self.topic()
        self._queue_one()
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        before = self.state_path().read_bytes()
        code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--saved-state-file", str(self.text_file()), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("graduat", (out + err).lower())
        self.assertEqual(self.state_path().read_bytes(), before)
        self.assertEqual(self.read_queue()["items"][0]["status"], "active")
        self.assertEqual(self.calls(), [])

    def test_record_creates_v4_state_when_init_was_never_run(self):
        self.topic()
        self._queue_one()
        saved = self.text_file()
        self.run_json(self.base_args("record", "--topic", "T1", "--saved-state-file", str(saved), "--today", "2026-12-20"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["topicId"], "T1")
        self.assertEqual(state["relPath"], "05_Study/T1.md")
        self.assertEqual(state["title"], "测试课题")
        self.assertEqual(state["schemaVersion"], 4)
        self.assertRegex(state["updatedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

    def test_record_rejects_v3_state_instead_of_silently_dropping_subskills(self):
        self.topic()
        self._queue_one()
        self.write_raw_state("T1", {"schemaVersion": 3, "topicId": "T1", "relPath": "05_Study/T1.md", "title": "测试课题", "subskills": [{"id": "SS1", "h2": "甲", "level": 3}]})
        code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--saved-state-file", str(self.text_file()), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("migrate-state", (out + err).lower())
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["schemaVersion"], 3)
        self.assertEqual(self.read_queue()["items"][0]["title"], "T1")
        self.assertEqual(self.calls(), [])

    def test_graduate_s3_marks_s4_done_graduated_and_preserves_priority(self):
        self.topic()
        self._queue_one(priority=9)
        self.write_state(stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z", saved="last state")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("graduate", "--topic", "T1"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["stage"], "S4")
        self.assertTrue(state["graduated"])
        self.assertEqual(state["graduatedAt"], self.NOW)
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(state["masteredAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(state["savedState"], "last state")
        self.assertEqual(item["title"], "[常青已毕业] 测试课题")
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["doneReason"], "graduated")
        self.assertTrue(item["graduated"])
        self.assertEqual(item["priority"], 9)
        self.assertEqual([entry["op"] for entry in ops], ["update", "done"])
        self.assertNotIn("priority", ops[0]["patch"])
        self.assertEqual(ops[1]["reason"], "graduated")
        self.assertEqual(report["graduated"], True)

    def test_graduate_rejects_unmastered_s2_without_writes(self):
        self.topic()
        self._queue_one()
        self.write_state(started="2026-12-01T00:00:00.000Z")
        before = self.state_path().read_bytes()
        code, out, err = self.run_cli(self.base_args("graduate", "--topic", "T1"))
        self.assertNotEqual(code, 0)
        self.assertIn("s3", (out + err).lower())
        self.assertEqual(self.state_path().read_bytes(), before)
        self.assertEqual(self.read_queue()["items"][0]["status"], "active")
        self.assertEqual(self.calls(), [])

    def test_graduate_rejects_unstarted_and_already_graduated(self):
        self.topic()
        self._queue_one()
        self.write_state()
        unstarted = self.run_cli(self.base_args("graduate", "--topic", "T1"))
        self.assertNotEqual(unstarted[0], 0)
        self.assertFalse(json.loads(self.state_path().read_text(encoding="utf-8"))["graduated"])
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        again = self.run_cli(self.base_args("graduate", "--topic", "T1"))
        self.assertNotEqual(again[0], 0)
        self.assertIn("already", (again[1] + again[2]).lower())
        self.assertEqual(self.read_queue()["items"][0]["status"], "active")
        self.assertEqual(self.calls(), [])

    def test_graduate_requires_queue_item_and_rejects_duplicates(self):
        self.topic()
        self.write_state(stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z")
        missing = self.run_cli(self.base_args("graduate", "--topic", "T1"))
        self.assertNotEqual(missing[0], 0)
        self.assertFalse(json.loads(self.state_path().read_text(encoding="utf-8"))["graduated"])
        self.assertIn("no queue", (missing[1] + missing[2]).lower())
        self.write_queue([make_queue_item("05_Study/T1.md", "a"), make_queue_item("05_Study/T1.md", "b")])
        duplicate = self.run_cli(self.base_args("graduate", "--topic", "T1"))
        self.assertNotEqual(duplicate[0], 0)
        self.assertIn("duplicate", (duplicate[1] + duplicate[2]).lower())
        self.assertEqual(len(self.read_queue()["items"]), 2)
        self.assertEqual([call for call in self.calls() if call["argv"][0] == "sync-batch"], [])

    def test_status_previews_uninitialized_v4_state_without_writing(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="[待开练] 测试课题")])
        report = self.run_json(self.base_args("status", "--topic", "T1"))
        self.assertFalse(report["state"]["initialized"])
        preview = report["state"]["synthesizedPreview"]
        self.assertEqual(set(preview), set(si.STATE_V4_KEYS))
        self.assertEqual(preview["stage"], "S2")
        self.assertIsNone(preview["startedAt"])
        self.assertEqual(preview["title"], "测试课题")
        self.assertFalse(self.state_path().exists())
        self.assertTrue(report["queue"]["present"])
        self.assertEqual(report["queue"]["priority"], 5)

    def test_status_returns_validated_v4_grad_state_and_h2_sections(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        report = self.run_json(self.base_args("status", "--topic", "T1"))
        self.assertTrue(report["state"]["initialized"])
        self.assertEqual(report["state"]["data"]["stage"], "S4")
        self.assertEqual(report["state"]["data"]["graduatedAt"], "2026-12-03T00:00:00.000Z")
        self.assertEqual(len(report["h2Claims"]), 2)
        self.assertEqual(report["h2Claims"][0]["h2"], "主张甲")
        self.assertEqual(report["h2Claims"][0]["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertNotIn("11111111-2222-3333-4444-555555555555", report["h2Claims"][0]["noteIds"])

    def test_status_previews_legacy_v3_as_v4_without_rewriting_file(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        legacy = {
            "schemaVersion": 3,
            "topicId": "T1",
            "relPath": "05_Study/T1.md",
            "title": "测试课题",
            "stage": "S2",
            "startedAt": None,
            "lastSessionAt": "2026-12-01T01:00:00+08:00",
            "graduated": False,
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 2, "lastCheckedAt": "2026-12-02T08:00:00+08:00", "misconceptions": ["混淆"], "nextProbe": "解释"}],
        }
        self.write_raw_state("T1", legacy)
        before = self.state_path().read_bytes()
        report = self.run_json(self.base_args("status", "--topic", "T1"))
        data = report["state"]["data"]
        self.assertEqual(report["state"]["migratedFromVersion"], 3)
        self.assertEqual(set(data), set(si.STATE_V4_KEYS))
        self.assertEqual(data["startedAt"], "2026-11-30T17:00:00.000Z")
        self.assertIn("L2", data["savedState"])
        self.assertEqual(self.state_path().read_bytes(), before)
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["schemaVersion"], 3)

    def test_status_and_record_reject_symlink_state_escape(self):
        self.topic()
        self._queue_one()
        outside = self.root / "outside-state.json"
        outside.write_text(json.dumps(self.v4_state()), encoding="utf-8")
        path = self.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(outside)
        status = self.run_cli(self.base_args("status", "--topic", "T1"))
        self.assertNotEqual(status[0], 0)
        self.assertIn("escape", (status[1] + status[2]).lower())
        record = self.run_cli(self.base_args("record", "--topic", "T1", "--today", "2026-12-20"))
        self.assertNotEqual(record[0], 0)
        self.assertEqual(json.loads(outside.read_text(encoding="utf-8"))["startedAt"], None)
        self.assertEqual(self.read_queue()["items"][0]["title"], "T1")
        self.assertTrue(path.is_symlink())


class TestExportPriorities(SocraticIrTestCase):
    def _export(self):
        return self.run_json(self.base_args("export-priorities"))

    def test_export_empty_store_has_schema_v2_envelope(self):
        report = self._export()
        self.assertEqual(report["schemaVersion"], 2)
        self.assertEqual(report["releaseMinLevel"], 1)
        self.assertEqual(report["sourceDeck"], "orca-ir-queue")
        self.assertEqual(report["activeTopics"], [])
        self.assertEqual(report["dormantTopicIds"], [])
        self.assertIsNotNone(report["generatedAt"])
        self.assertRegex(report["generatedAt"], r"Z$")

    def test_export_topic_contract_has_all_consumer_fields(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=7, next_review="2026-12-25T00:00:00.000Z")])
        self.write_state(title="测试课题", started="2026-12-20T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        required = {
            "topicId", "relPath", "title", "status", "priorityScore", "businessPriority",
            "nextReviewAt", "intervalDays", "overallLevel", "stage", "graduated",
            "latestReleasedAt", "latestPassedAt", "releasedNoteIds", "releasedH2s",
            "unreleasedH2s", "mnRoots", "footnoteNoteIds",
        }
        self.assertTrue(required.issubset(topic))
        self.assertEqual(topic["topicId"], "T1")
        self.assertEqual(topic["relPath"], "05_Study/T1.md")
        self.assertEqual(topic["title"], "测试课题")
        self.assertEqual(topic["status"], "生长中")
        self.assertEqual(topic["priorityScore"], 7)
        self.assertEqual(topic["businessPriority"], 7)
        self.assertEqual(topic["nextReviewAt"], "2026-12-25T00:00:00.000Z")
        self.assertEqual(topic["intervalDays"], 2)

    def test_export_unstarted_s2_releases_no_notes_and_lists_all_h2s_unreleased(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_state(started=None)
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["releasedNoteIds"], [])
        self.assertEqual(topic["releasedH2s"], [])
        self.assertEqual(len(topic["unreleasedH2s"]), 2)
        self.assertEqual([item["h2"] for item in topic["unreleasedH2s"]], ["主张甲", "主张乙"])
        self.assertEqual(topic["unreleasedH2s"][0]["level"], 0)
        self.assertIsNone(topic["latestReleasedAt"])
        self.assertFalse(topic["graduated"])

    def test_export_topic_without_state_is_unstarted(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["releasedNoteIds"], [])
        self.assertEqual(topic["releasedH2s"], [])
        self.assertEqual(len(topic["unreleasedH2s"]), 2)
        self.assertEqual(topic["stage"], "S2")
        self.assertFalse(topic["graduated"])
        self.assertIsNone(topic["latestReleasedAt"])

    def test_export_started_s2_releases_every_non_open_question_note(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=6)])
        started = "2026-12-19T03:04:05.006Z"
        self.write_state(started=started)
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(len(topic["releasedH2s"]), 2)
        self.assertEqual(topic["unreleasedH2s"], [])
        self.assertEqual(topic["latestReleasedAt"], started)
        self.assertEqual(topic["releasedH2s"][0]["releasedAt"], started)
        self.assertIsNone(topic["releasedH2s"][0]["passedAt"])
        self.assertEqual(topic["stage"], "S2")

    def test_export_excludes_open_questions_note_even_after_start(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_state(started="2026-12-19T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertNotIn("11111111-2222-3333-4444-555555555555", topic["releasedNoteIds"])
        self.assertEqual(len(topic["releasedNoteIds"]), 2)
        self.assertEqual(len(topic["releasedH2s"]), 2)
        self.assertNotIn("开放问题", [item["h2"] for item in topic["releasedH2s"]])
        self.assertEqual(topic["footnoteNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])

    def test_export_dynamically_summarizes_current_markdown_h2s(self):
        self.topic(h2s=["旧甲"], notes="[^1]: [甲](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_state(started="2026-12-19T00:00:00.000Z")
        self.topic(h2s=["新甲", "新乙"], notes="[^1]: [甲](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)\n[^2]: [乙](marginnote4app://note/BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF)")
        topic = self._export()["activeTopics"][0]
        self.assertEqual([item["h2"] for item in topic["releasedH2s"]], ["新甲", "新乙"])
        self.assertEqual([item["id"] for item in topic["releasedH2s"]], ["SS1", "SS2"])
        self.assertEqual(len(topic["releasedNoteIds"]), 2)
        self.assertNotIn("旧甲", [item["h2"] for item in topic["releasedH2s"]])
        self.assertEqual(topic["unreleasedH2s"], [])

    def test_export_graduated_topic_releases_with_mastered_pass_time(self):
        self.topic(status="常青")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", status="done", done_reason="graduated", graduated=True, priority=8)])
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z", graduated=True, graduated_at="2026-12-11T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertTrue(topic["graduated"])
        self.assertEqual(topic["stage"], "S4")
        self.assertEqual(topic["overallLevel"], 5)
        self.assertEqual(topic["latestReleasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(topic["latestPassedAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(topic["releasedH2s"][0]["passedAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(len(topic["releasedNoteIds"]), 2)

    def test_export_graduated_state_without_queue_item_remains_active(self):
        self.topic(status="常青")
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        report = self._export()
        self.assertEqual(len(report["activeTopics"]), 1)
        self.assertEqual(report["dormantTopicIds"], [])
        topic = report["activeTopics"][0]
        self.assertEqual(topic["topicId"], "T1")
        self.assertEqual(topic["priorityScore"], 5)
        self.assertEqual(topic["businessPriority"], 5)
        self.assertTrue(topic["graduated"])
        self.assertEqual(topic["stage"], "S4")

    def test_export_s3_topic_exposes_mastery_without_graduation(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=7)])
        self.write_state(stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["stage"], "S3")
        self.assertEqual(topic["overallLevel"], 4)
        self.assertFalse(topic["graduated"])
        self.assertEqual(topic["latestPassedAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(topic["latestReleasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(topic["releasedH2s"][1]["passedAt"], "2026-12-10T00:00:00.000Z")

    def test_export_previews_started_v3_without_rewriting_it(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        legacy = {
            "schemaVersion": 3,
            "topicId": "T1",
            "relPath": "05_Study/T1.md",
            "title": "测试课题",
            "lastSessionAt": "2026-12-02T08:00:00+08:00",
            "graduated": False,
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 2, "readAt": "2026-12-01T08:00:00+08:00"}],
        }
        path = self.write_raw_state("T1", legacy)
        before = path.read_bytes()
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["latestReleasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(len(topic["releasedNoteIds"]), 2)
        self.assertEqual(topic["releasedH2s"][0]["releasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schemaVersion"], 3)

    def test_export_previews_unstarted_v3_as_unreleased(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_raw_state("T1", {"schemaVersion": 3, "topicId": "T1", "relPath": "05_Study/T1.md", "title": "测试课题", "graduated": False, "subskills": []})
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["releasedNoteIds"], [])
        self.assertEqual(topic["releasedH2s"], [])
        self.assertEqual(len(topic["unreleasedH2s"]), 2)
        self.assertIsNone(topic["latestReleasedAt"])
        self.assertFalse(topic["graduated"])

    def test_export_latest_released_prefers_started_at_over_graduated_at(self):
        self.topic(status="常青")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", status="done", done_reason="graduated", graduated=True)])
        self.write_state(stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["latestReleasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertNotEqual(topic["latestReleasedAt"], topic["latestPassedAt"])
        self.assertEqual(topic["latestPassedAt"], "2026-12-02T00:00:00.000Z")
        self.assertEqual(topic["graduated"], True)

    def test_export_graduation_without_started_uses_graduated_at(self):
        self.topic(status="常青")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", status="done", done_reason="graduated", graduated=True)])
        self.write_state(stage="S4", started=None, mastered=None, graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["latestReleasedAt"], "2026-12-03T00:00:00.000Z")
        self.assertEqual(topic["releasedH2s"][0]["releasedAt"], "2026-12-03T00:00:00.000Z")
        self.assertEqual(len(topic["releasedNoteIds"]), 2)
        self.assertTrue(topic["graduated"])

    def test_export_collects_multiline_footnotes_and_deduplicates_notes(self):
        text = """## 甲
正文 [^a]。
## 乙
正文 [^a] [^b]。
## 开放问题
[^a]: 首行
  续行 [卡A](marginnote4app://note/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee)
  再续 [重复A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^b]: [卡B](marginnote4app://note/BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF)
"""
        (self.vault / "05_Study/T1.md").write_text(text, encoding="utf-8")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        self.write_state(started="2026-12-01T00:00:00.000Z")
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(topic["releasedH2s"][0]["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic["releasedH2s"][1]["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(len(topic["releasedH2s"]), 2)
        self.assertEqual(len(topic["releasedNoteIds"]), 2)

    def test_export_collects_mn_roots_from_frontmatter(self):
        text = topic_markdown("测试课题", notes=DEFAULT_NOTES).replace(
            "状态: 生长中\n",
            "状态: 生长中\nmn_roots:\n  - f0000000-0000-4000-8000-000000000001\n  - F0000000-0000-4000-8000-000000000002\n",
        )
        (self.vault / "05_Study/T1.md").write_text(text, encoding="utf-8")
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        topic = self._export()["activeTopics"][0]
        self.assertEqual(topic["mnRoots"], ["F0000000-0000-4000-8000-000000000001", "F0000000-0000-4000-8000-000000000002"])
        self.assertEqual(topic["unreleasedH2s"][0]["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic["unreleasedH2s"][1]["noteIds"], ["BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(len(topic["mnRoots"]), 2)
        self.assertEqual(topic["releasedNoteIds"], [])

    def test_export_sort_is_business_priority_descending(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", priority=5),
            make_queue_item("05_Study/B.md", "b", priority=9),
            make_queue_item("05_Study/C.md", "c", priority=7),
        ])
        topics = self._export()["activeTopics"]
        self.assertEqual([topic["topicId"] for topic in topics], ["B", "C", "A"])
        self.assertEqual([topic["businessPriority"] for topic in topics], [9, 7, 5])
        self.assertEqual([topic["priorityScore"] for topic in topics], [9, 7, 5])

    def test_export_sort_places_timestamped_before_never_released(self):
        self.topic("A", "A")
        self.topic("B", "B")
        self.write_queue([make_queue_item("05_Study/A.md", "a", priority=7), make_queue_item("05_Study/B.md", "b", priority=7)])
        self.write_state("B", title="B", started="2026-12-01T00:00:00.000Z")
        topics = self._export()["activeTopics"]
        self.assertEqual([topic["topicId"] for topic in topics], ["B", "A"])
        self.assertIsNotNone(topics[0]["latestReleasedAt"])
        self.assertIsNone(topics[1]["latestReleasedAt"])
        self.assertEqual([topic["businessPriority"] for topic in topics], [7, 7])

    def test_export_sort_desc_effective_timestamp_within_priority(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_queue([make_queue_item(f"05_Study/{name}.md", name.lower(), priority=8) for name in ("A", "B", "C")])
        self.write_state("A", title="A", started="2026-12-01T00:00:00.000Z")
        self.write_state("B", title="B", started="2026-12-03T00:00:00.000Z")
        self.write_state("C", title="C", started="2026-12-02T00:00:00.000Z")
        topics = self._export()["activeTopics"]
        self.assertEqual([topic["topicId"] for topic in topics], ["B", "C", "A"])
        self.assertEqual(topics[0]["latestReleasedAt"], "2026-12-03T00:00:00.000Z")
        self.assertEqual(topics[2]["latestReleasedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(len({topic["businessPriority"] for topic in topics}), 1)

    def test_export_sort_uses_next_review_then_topic_id(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", priority=8, next_review="2026-12-22T00:00:00.000Z"),
            make_queue_item("05_Study/B.md", "b", priority=8, next_review="2026-12-21T00:00:00.000Z"),
            make_queue_item("05_Study/C.md", "c", priority=8, next_review="2026-12-21T00:00:00.000Z"),
        ])
        topics = self._export()["activeTopics"]
        self.assertEqual([topic["topicId"] for topic in topics], ["B", "C", "A"])
        self.assertEqual([topic["nextReviewAt"] for topic in topics], ["2026-12-21T00:00:00.000Z", "2026-12-21T00:00:00.000Z", "2026-12-22T00:00:00.000Z"])
        self.assertEqual(topics[0]["businessPriority"], 8)

    def test_export_priority_score_is_always_nonempty_finite_number(self):
        self.topic("A", "A")
        self.topic("B", "B")
        first = make_queue_item("05_Study/A.md", "a")
        second = make_queue_item("05_Study/B.md", "b")
        first["priority"] = None
        second["priority"] = "not-a-number"
        self.write_queue([first, second])
        topics = self._export()["activeTopics"]
        self.assertEqual(len(topics), 2)
        self.assertTrue(all(isinstance(topic["priorityScore"], (int, float)) and not isinstance(topic["priorityScore"], bool) for topic in topics))
        self.assertEqual({topic["priorityScore"] for topic in topics}, {5})
        self.assertEqual({topic["businessPriority"] for topic in topics}, {5})
        self.assertTrue(all(topic["priorityScore"] is not None for topic in topics))

    def test_export_clamps_business_priority_and_keeps_numeric_score(self):
        self.topic("A", "A")
        self.topic("B", "B")
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", priority=-2),
            make_queue_item("05_Study/B.md", "b", priority=25),
        ])
        by_id = {topic["topicId"]: topic for topic in self._export()["activeTopics"]}
        self.assertEqual(by_id["A"]["businessPriority"], 1)
        self.assertEqual(by_id["B"]["businessPriority"], 10)
        self.assertEqual(by_id["A"]["priorityScore"], -2)
        self.assertEqual(by_id["B"]["priorityScore"], 25)
        self.assertEqual([topic["topicId"] for topic in self._export()["activeTopics"]], ["B", "A"])

    def test_export_dormant_ids_include_suspended_and_non_graduated_done(self):
        for topic_id in ("A", "B", "C", "D"):
            self.topic(topic_id, topic_id)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", status="suspended"),
            make_queue_item("05_Study/B.md", "b", status="done", done_reason="archived"),
            make_queue_item("05_Study/C.md", "c", status="active"),
            make_queue_item("05_Study/D.md", "d", status="done", done_reason="graduated", graduated=True),
        ])
        self.write_state("D", title="D", stage="S4", started="2026-12-01T00:00:00.000Z", mastered="2026-12-02T00:00:00.000Z", graduated=True, graduated_at="2026-12-03T00:00:00.000Z")
        report = self._export()
        self.assertEqual([topic["topicId"] for topic in report["activeTopics"]], ["D", "C"])
        self.assertEqual(report["dormantTopicIds"], ["A", "B"])
        self.assertNotIn("C", report["dormantTopicIds"])
        self.assertNotIn("D", report["dormantTopicIds"])
        self.assertEqual(len(report["activeTopics"]), 2)

    def test_export_omits_stub_topics_entirely(self):
        self.topic("A", "雏形", status="雏形")
        self.topic("B", "生长")
        self.write_queue([make_queue_item("05_Study/A.md", "a"), make_queue_item("05_Study/B.md", "b")])
        report = self._export()
        self.assertEqual([topic["topicId"] for topic in report["activeTopics"]], ["B"])
        self.assertNotIn("A", report["dormantTopicIds"])
        self.assertEqual(len(report["dormantTopicIds"]), 0)
        self.assertEqual(len(report["activeTopics"]), 1)

    def test_export_ignores_active_guide_items_and_non_study_paths(self):
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# G\n", encoding="utf-8")
        self.write_queue([make_queue_item("07_Resource/G.md", "g", source_kind="guide", block_id="B", guide_point_kind="base")])
        report = self._export()
        self.assertEqual(report["activeTopics"], [])
        self.assertEqual(report["dormantTopicIds"], [])
        self.assertEqual(report["schemaVersion"], 2)
        self.assertEqual(report["releaseMinLevel"], 1)

    def test_export_output_flag_writes_same_json_payload(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=7)])
        output = self.root / "priorities.json"
        report = self.run_json(self.base_args("export-priorities", "--output", str(output)))
        written = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(written, report)
        self.assertEqual(written["schemaVersion"], 2)
        self.assertEqual(written["activeTopics"][0]["topicId"], "T1")
        self.assertEqual(written["releaseMinLevel"], 1)
        self.assertEqual(written["sourceDeck"], "orca-ir-queue")
        self.assertTrue(output.is_file())


class TestStateMigration(SocraticIrTestCase):
    def legacy(self, **extra):
        value = {
            "schemaVersion": 3,
            "topicId": "T1",
            "relPath": "05_Study/T1.md",
            "title": "测试课题",
            "stage": "S2",
            "graduated": False,
            "graduatedAt": None,
            "updatedAt": "2026-12-10T08:00:00+08:00",
            "lastSessionAt": "2026-12-05T08:00:00+08:00",
            "subskills": [
                {
                    "id": "SS1",
                    "h2": "主张甲",
                    "level": 3,
                    "readAt": "2026-12-01T08:00:00+08:00",
                    "lastCheckedAt": "2026-12-03T08:00:00+08:00",
                    "misconceptions": ["把相关当因果", "忽略边界"],
                    "nextProbe": "请举一个反例",
                    "deferred": False,
                },
                {
                    "id": "SS2",
                    "h2": "主张乙",
                    "level": 1,
                    "readAt": "2026-12-02T08:00:00+08:00",
                    "lastCheckedAt": None,
                    "misconceptions": [],
                    "nextProbe": "",
                    "deferred": True,
                },
            ],
        }
        value.update(extra)
        return value

    def test_convert_v3_emits_exact_v4_schema(self):
        state = si.convert_state_to_v4(self.legacy())
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["schemaVersion"], 4)
        self.assertEqual(state["topicId"], "T1")
        self.assertEqual(state["relPath"], "05_Study/T1.md")
        self.assertEqual(state["title"], "测试课题")
        self.assertEqual(state["stage"], "S2")
        self.assertFalse(state["graduated"])
        self.assertNotIn("subskills", state)

    def test_convert_v3_preserves_earliest_start_candidate(self):
        state = si.convert_state_to_v4(self.legacy())
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(state["updatedAt"], "2026-12-10T00:00:00.000Z")
        self.assertIsNone(state["masteredAt"])
        self.assertIsNone(state["graduatedAt"])
        self.assertIn("resume from:", state["savedState"])
        self.assertEqual(state["savedState"].count("resume from:"), 1)

    def test_convert_v3_uses_last_session_when_no_read_timestamp(self):
        raw = self.legacy()
        raw["lastSessionAt"] = "2026-11-20T08:00:00+08:00"
        for sub in raw["subskills"]:
            sub["readAt"] = None
            sub["lastCheckedAt"] = "2026-12-04T08:00:00+08:00"
        state = si.convert_state_to_v4(raw)
        self.assertEqual(state["startedAt"], "2026-11-20T00:00:00.000Z")
        self.assertEqual(state["schemaVersion"], 4)
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(state["graduated"], False)
        self.assertEqual(state["updatedAt"], "2026-12-10T00:00:00.000Z")

    def test_convert_v3_ignores_invalid_timestamp_candidates(self):
        raw = self.legacy(lastSessionAt="2027-02-31T00:00:00Z")
        raw["subskills"][0]["readAt"] = "not-a-date"
        raw["subskills"][0]["lastCheckedAt"] = "   "
        raw["subskills"][1]["readAt"] = "2026-12-02T08:00:00+08:00"
        state = si.convert_state_to_v4(raw)
        self.assertEqual(state["startedAt"], "2026-12-02T00:00:00.000Z")
        self.assertEqual(state["schemaVersion"], 4)
        self.assertFalse(state["graduated"])
        self.assertIsNone(state["masteredAt"])
        self.assertIn("主张甲", state["savedState"])
        self.assertIn("主张乙", state["savedState"])

    def test_generated_saved_state_contains_levels_misconceptions_and_next_probe(self):
        state = si.convert_state_to_v4(self.legacy())
        saved = state["savedState"]
        self.assertTrue(saved.startswith("resume from:\n"))
        self.assertIn("Topic: 测试课题", saved)
        self.assertIn("主张甲", saved)
        self.assertIn("L3", saved)
        self.assertIn("把相关当因果", saved)
        self.assertIn("忽略边界", saved)
        self.assertIn("请举一个反例", saved)
        self.assertIn("covered", saved)
        self.assertIn("deferred", saved)

    def test_generated_saved_state_handles_missing_or_malformed_notes(self):
        raw = self.legacy()
        raw["subskills"][0]["misconceptions"] = "单条误解"
        raw["subskills"][0]["nextProbe"] = None
        raw["subskills"][1]["misconceptions"] = ["", 12, None]
        raw["subskills"][1]["nextProbe"] = "下一探针"
        saved = si.convert_state_to_v4(raw)["savedState"]
        self.assertIn("单条误解", saved)
        self.assertIn("下一探针", saved)
        self.assertIn("主张乙", saved)
        self.assertIn("L1", saved)
        self.assertIn("resume from:", saved)
        self.assertNotIn("None", saved)

    def test_convert_v3_preserves_existing_saved_state_verbatim(self):
        raw = self.legacy(savedState="resume from:\nTopic: hand written\n")
        state = si.convert_state_to_v4(raw)
        self.assertEqual(state["savedState"], "resume from:\nTopic: hand written\n")
        self.assertNotIn("把相关当因果", state["savedState"])
        self.assertEqual(state["schemaVersion"], 4)
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertFalse(state["graduated"])

    def test_convert_v3_all_mastered_non_graduated_enters_s3(self):
        raw = self.legacy(stage="S2")
        for sub in raw["subskills"]:
            sub["level"] = 4
            sub["passedAt"] = "2026-12-08T08:00:00+08:00"
        state = si.convert_state_to_v4(raw)
        self.assertEqual(state["stage"], "S3")
        self.assertFalse(state["graduated"])
        self.assertEqual(state["masteredAt"], "2026-12-08T00:00:00.000Z")
        self.assertIsNone(state["graduatedAt"])
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")

    def test_convert_v3_graduated_enters_s4(self):
        raw = self.legacy(stage="S3", graduated=True, graduatedAt="2026-12-11T08:00:00+08:00")
        for sub in raw["subskills"]:
            sub["level"] = 5
            sub["passedAt"] = "2026-12-09T08:00:00+08:00"
        state = si.convert_state_to_v4(raw)
        self.assertEqual(state["stage"], "S4")
        self.assertTrue(state["graduated"])
        self.assertEqual(state["graduatedAt"], "2026-12-11T00:00:00.000Z")
        self.assertEqual(state["masteredAt"], "2026-12-09T00:00:00.000Z")
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))

    def test_convert_v3_graduated_without_timestamp_uses_updated_at(self):
        raw = self.legacy(stage="S4", graduated=True, graduatedAt=None)
        state = si.convert_state_to_v4(raw)
        self.assertTrue(state["graduated"])
        self.assertEqual(state["stage"], "S4")
        self.assertEqual(state["graduatedAt"], "2026-12-10T00:00:00.000Z")
        self.assertIsNone(state["masteredAt"])
        self.assertEqual(state["savedState"].count("resume from:"), 1)

    def test_convert_v3_already_v4_is_validated_and_idempotent(self):
        original = self.v4_state(started="2026-12-01T00:00:00.000Z", saved="keep")
        converted = si.convert_state_to_v4(original)
        converted_again = si.convert_state_to_v4(converted)
        self.assertEqual(converted, original)
        self.assertEqual(set(converted), set(si.STATE_V4_KEYS))
        self.assertEqual(converted["schemaVersion"], 4)
        self.assertEqual(converted["savedState"], "keep")
        self.assertEqual(converted_again, original)

    def test_convert_rejects_missing_required_or_traversal_fields(self):
        raw = self.legacy()
        raw.pop("topicId")
        with self.assertRaises(ValueError):
            si.convert_state_to_v4(raw)
        with self.assertRaises(ValueError):
            si.convert_state_to_v4(self.legacy(relPath="../outside.md"))
        with self.assertRaises(ValueError):
            si.convert_state_to_v4(self.legacy(title="  "))
        with self.assertRaises(ValueError):
            si.convert_state_to_v4([])
        with self.assertRaises(ValueError):
            si.convert_state_to_v4(self.legacy(schemaVersion=True))

    def test_migrate_state_dry_run_reports_writes_without_touching_disk(self):
        self.topic()
        legacy_path = self.write_raw_state("T1", self.legacy())
        before = legacy_path.read_bytes()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="旧标题", priority=8)])
        report = self.run_json(self.base_args("migrate-state", "--dry-run", "--sync-queue"))
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["unchangedCount"], 0)
        self.assertEqual(report["errorCount"], 0)
        self.assertTrue(report["commit"]["dryRun"])
        self.assertEqual(report["commit"]["wouldWriteStateCount"], 1)
        self.assertEqual(legacy_path.read_bytes(), before)
        self.assertEqual(self.read_queue()["items"][0]["title"], "旧标题")
        self.assertEqual(self.read_queue()["items"][0]["priority"], 8)

    def test_migrate_state_writes_v4_and_syncs_queue_title_without_priority_patch(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="旧标题", priority=9)])
        report = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        state = json.loads(self.state_path().read_text(encoding="utf-8"))
        item = self.read_queue()["items"][0]
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["errorCount"], 0)
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(item["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual([entry["op"] for entry in ops], ["update"])
        self.assertEqual(ops[0]["patch"], {"title": "[S2 · 进行中] 测试课题"})

    def test_migrate_state_without_sync_flag_changes_only_state(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="原队列", priority=7)])
        report = self.run_json(self.base_args("migrate-state"))
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["queueUpdatedCount"], 0)
        self.assertEqual(self.read_queue()["items"][0]["title"], "原队列")
        self.assertEqual(self.read_queue()["items"][0]["priority"], 7)
        self.assertEqual(self.calls(), [])
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["schemaVersion"], 4)

    def test_migrate_state_syncs_unstarted_s3_and_graduated_titles(self):
        for topic_id in ("A", "B", "C"):
            self.topic(topic_id, topic_id)
        self.write_raw_state("A", self.legacy(topicId="A", relPath="05_Study/A.md", title="A", subskills=[]))
        raw_b = self.legacy(topicId="B", relPath="05_Study/B.md", title="B", stage="S3")
        for sub in raw_b["subskills"]:
            sub["level"] = 4
            sub["passedAt"] = "2026-12-08T08:00:00+08:00"
        self.write_raw_state("B", raw_b)
        raw_c = self.legacy(topicId="C", relPath="05_Study/C.md", title="C", stage="S3", graduated=True)
        self.write_raw_state("C", raw_c)
        self.write_queue([
            make_queue_item("05_Study/A.md", "a", title="old-a"),
            make_queue_item("05_Study/B.md", "b", title="old-b"),
            make_queue_item("05_Study/C.md", "c", title="old-c", status="done", done_reason="graduated", graduated=True),
        ])
        report = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        titles = {item["id"]: item["title"] for item in self.read_queue()["items"]}
        self.assertEqual(report["migratedCount"], 3)
        self.assertEqual(report["queueUpdatedCount"], 3)
        self.assertEqual(titles["a"], "[S2 · 进行中] A")
        self.assertEqual(titles["b"], "[S3 · 待压测] B")
        self.assertEqual(titles["c"], "[常青已毕业] C")
        self.assertEqual({item["deferCount"] for item in self.read_queue()["items"]}, {0})

    def test_migrate_state_second_run_is_idempotent(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="旧标题")])
        first = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        state_before = self.state_path().read_bytes()
        second = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        self.assertEqual(first["migratedCount"], 1)
        self.assertEqual(second["migratedCount"], 0)
        self.assertEqual(second["unchangedCount"], 1)
        self.assertEqual(second["queueUpdatedCount"], 0)
        self.assertEqual(second["errorCount"], 0)
        self.assertEqual(self.state_path().read_bytes(), state_before)
        queue_ops = [op for call in self.calls() for op in call.get("ops") or []]
        self.assertEqual(len(queue_ops), first["queueUpdatedCount"])

    def test_migrate_state_bad_entries_do_not_abort_good_entries(self):
        self.topic("GOOD", "好题")
        self.write_raw_state("GOOD", self.legacy(topicId="GOOD", relPath="05_Study/GOOD.md", title="好题"))
        bad = self.state_dir / "socratic-state" / "BROKEN.json"
        bad.write_text("{not-json", encoding="utf-8")
        self.write_raw_state("MISSING", {"schemaVersion": 3, "topicId": "MISSING"})
        report = self.run_json(self.base_args("migrate-state"))
        self.assertEqual(report["scannedCount"], 3)
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["errorCount"], 2)
        self.assertEqual({entry["topicId"] for entry in report["errors"]}, {"BROKEN", "MISSING"})
        self.assertTrue(self.state_path("GOOD").is_file())
        self.assertEqual(json.loads(self.state_path("GOOD").read_text(encoding="utf-8"))["schemaVersion"], 4)
        self.assertEqual(bad.read_text(encoding="utf-8"), "{not-json")
        self.assertEqual(json.loads(self.state_path("MISSING").read_text(encoding="utf-8"))["schemaVersion"], 3)

    def test_migrate_state_symlink_file_is_an_error_and_target_untouched(self):
        self.topic()
        outside = self.root / "outside-legacy.json"
        outside.write_text(json.dumps(self.legacy()), encoding="utf-8")
        link = self.state_path()
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside)
        report = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        self.assertEqual(report["scannedCount"], 0)
        self.assertEqual(report["migratedCount"], 0)
        self.assertEqual(report["errorCount"], 1)
        self.assertIn("symlink", report["errors"][0]["error"].lower())
        self.assertEqual(json.loads(outside.read_text(encoding="utf-8"))["schemaVersion"], 3)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.calls(), [])

    def test_migrate_state_queue_update_preserves_suspended_status(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="暂停题", status="suspended", priority=8)])
        self.run_json(self.base_args("migrate-state", "--sync-queue"))
        item = self.read_queue()["items"][0]
        self.assertEqual(item["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(item["status"], "suspended")
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 0)
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(ops[0]["patch"], {"title": "[S2 · 进行中] 测试课题"})

    def test_migrate_state_without_queue_item_still_writes_state(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        report = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["queueUpdatedCount"], 0)
        self.assertEqual(report["queueMissingTopicIds"], ["T1"])
        self.assertEqual(json.loads(self.state_path().read_text(encoding="utf-8"))["schemaVersion"], 4)
        self.assertEqual([call for call in self.calls() if call["argv"][0] == "sync-batch"], [])
        self.assertEqual(report["errorCount"], 0)

    def test_migrate_state_queue_title_already_current_is_noop(self):
        self.topic()
        self.write_raw_state("T1", self.legacy())
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", title="[S2 · 进行中] 测试课题", priority=6)])
        report = self.run_json(self.base_args("migrate-state", "--sync-queue"))
        self.assertEqual(report["migratedCount"], 1)
        self.assertEqual(report["queueUpdatedCount"], 0)
        self.assertEqual(report["errorCount"], 0)
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 进行中] 测试课题")
        self.assertEqual(self.read_queue()["items"][0]["priority"], 6)
        self.assertEqual([call for call in self.calls() if call["argv"][0] == "sync-batch"], [])

    def test_migrate_state_v4_missing_field_is_reported_not_overwritten(self):
        self.topic()
        broken = self.v4_state()
        broken.pop("updatedAt")
        path = self.write_raw_state("T1", broken)
        before = path.read_bytes()
        report = self.run_json(self.base_args("migrate-state"))
        self.assertEqual(report["migratedCount"], 0)
        self.assertEqual(report["unchangedCount"], 0)
        self.assertEqual(report["errorCount"], 1)
        self.assertIn("updatedAt", report["errors"][0]["error"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.calls(), [])


class TestSiblingWritesAndSplit(SocraticIrTestCase):
    NOW = "2026-12-20T06:30:00.000Z"

    def test_set_priority_explicit_uses_update_without_touching_state(self):
        self.topic()
        self.write_state(started="2026-12-01T00:00:00.000Z", saved="keep")
        before = self.state_path().read_bytes()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=4)])
        report = self.run_json(self.base_args("set-priority", "--topic", "T1", "--priority", "9"))
        item = self.read_queue()["items"][0]
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(report["priorityBefore"], 4)
        self.assertEqual(report["priorityAfter"], 9)
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual([entry["op"] for entry in ops], ["update"])
        self.assertEqual(ops[0]["patch"], {"priority": 9})
        self.assertEqual(self.state_path().read_bytes(), before)

    def test_set_priority_auto_derives_area_and_preserves_queue_semantics(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=2)])
        report = self.run_json(self.base_args("set-priority", "--topic", "T1", "--auto"))
        item = self.read_queue()["items"][0]
        self.assertTrue(report["auto"])
        self.assertEqual(report["priorityAfter"], 5)
        self.assertEqual(item["priority"], 5)
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["nextReviewAt"], "2026-12-20T04:00:00.000Z")

    def test_set_priority_rejects_out_of_range_and_missing_item(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1", priority=4)])
        low = self.run_cli(self.base_args("set-priority", "--topic", "T1", "--priority", "0"))
        high = self.run_cli(self.base_args("set-priority", "--topic", "T1", "--priority", "11"))
        self.assertNotEqual(low[0], 0)
        self.assertNotEqual(high[0], 0)
        self.assertEqual(self.read_queue()["items"][0]["priority"], 4)
        self.assertIn("1", (low[1] + low[2]) + (high[1] + high[2]))
        self.assertEqual(self.calls(), [])

    def test_set_priority_dry_run_and_duplicate_guard(self):
        self.topic()
        self.write_queue([make_queue_item("05_Study/T1.md", "a", priority=4), make_queue_item("05_Study/T1.md", "b", priority=4)])
        duplicate = self.run_cli(self.base_args("set-priority", "--topic", "T1", "--priority", "8"))
        self.assertNotEqual(duplicate[0], 0)
        self.assertIn("duplicate", (duplicate[1] + duplicate[2]).lower())
        self.assertEqual({item["priority"] for item in self.read_queue()["items"]}, {4})
        self.write_queue([make_queue_item("05_Study/T1.md", "a", priority=4)])
        dry = self.run_json(self.base_args("set-priority", "--topic", "T1", "--priority", "8", "--dry-run"))
        self.assertEqual(self.read_queue()["items"][0]["priority"], 4)
        self.assertTrue(dry["commit"]["dryRun"])
        self.assertEqual(dry["priorityAfter"], 8)
        self.assertEqual(dry["commit"]["ranOpsCount"], 0)

    def test_prune_stubs_removes_queue_item_and_orphan_state(self):
        self.topic("STUB", "雏形", status="雏形")
        self.write_state("STUB")
        self.write_queue([make_queue_item("05_Study/STUB.md", "stub")])
        report = self.run_json(self.base_args("prune-stubs"))
        self.assertEqual(report["removedCount"], 1)
        self.assertEqual(report["stateDeletedCount"], 1)
        self.assertEqual(self.read_queue()["items"], [])
        self.assertFalse(self.state_path("STUB").exists())
        self.assertEqual(report["remainingCount"], 0)
        ops = [entry for call in self.calls() for entry in call.get("ops") or []]
        self.assertEqual(ops[0]["op"], "remove")

    def test_prune_stubs_dry_run_keeps_queue_and_state(self):
        self.topic("STUB", "雏形", status="雏形")
        self.write_state("STUB")
        self.write_queue([make_queue_item("05_Study/STUB.md", "stub")])
        report = self.run_json(self.base_args("prune-stubs", "--dry-run"))
        self.assertEqual(report["removedCount"], 1)
        self.assertEqual(report["stateDeletedCount"], 0)
        self.assertEqual(report["commit"]["wouldDeleteStateCount"], 1)
        self.assertEqual(len(self.read_queue()["items"]), 1)
        self.assertTrue(self.state_path("STUB").is_file())
        self.assertTrue(report["commit"]["dryRun"])

    def test_prune_stubs_noop_and_symlink_escape_do_not_crash(self):
        self.topic("REAL", "真实")
        self.write_queue([make_queue_item("05_Study/REAL.md", "real")])
        report = self.run_json(self.base_args("prune-stubs"))
        self.assertEqual(report["removedCount"], 0)
        self.assertEqual(report["remainingCount"], 1)
        self.assertEqual([call for call in self.calls() if call["argv"][0] == "sync-batch"], [])
        outside = self.root / "outside-stub.md"
        outside.write_text(topic_markdown("外部", status="雏形"), encoding="utf-8")
        (self.vault / "05_Study/escape.md").symlink_to(outside)
        self.write_queue([make_queue_item("05_Study/escape.md", "escape")])
        escaped = self.run_json(self.base_args("prune-stubs"))
        self.assertEqual(escaped["removedCount"], 0)
        self.assertEqual(escaped["invalidCount"], 1)
        self.assertEqual(len(self.read_queue()["items"]), 1)
        self.assertEqual(outside.read_text(encoding="utf-8"), topic_markdown("外部", status="雏形"))

    def test_dedupe_prefers_latest_review_then_priority_then_creation(self):
        self.topic("A", "A")
        first = make_queue_item("05_Study/A.md", "old", priority=9)
        second = make_queue_item("05_Study/A.md", "reviewed", priority=2)
        second["lastReviewedAt"] = "2026-12-19T00:00:00.000Z"
        self.write_queue([first, second])
        report = self.run_json(self.base_args("dedupe"))
        self.assertEqual(report["removedCount"], 1)
        self.assertEqual(report["groups"][0]["keeperId"], "reviewed")
        self.assertEqual(report["groups"][0]["removedIds"], ["old"])
        self.assertEqual([item["id"] for item in self.read_queue()["items"]], ["reviewed"])
        self.assertEqual(report["groups"][0]["count"], 2)

    def test_dedupe_tie_breaks_priority_and_earliest_creation(self):
        self.topic("A", "A")
        first = make_queue_item("05_Study/A.md", "early", priority=3)
        second = make_queue_item("05_Study/A.md", "strong", priority=8)
        second["createdAt"] = "2026-12-02T00:00:00.000Z"
        third = make_queue_item("05_Study/A.md", "later", priority=8)
        third["createdAt"] = "2026-12-03T00:00:00.000Z"
        self.write_queue([first, second, third])
        report = self.run_json(self.base_args("dedupe"))
        self.assertEqual(report["groups"][0]["keeperId"], "strong")
        self.assertEqual(report["groups"][0]["removedIds"], ["early", "later"])
        self.assertEqual(report["removedCount"], 2)
        self.assertEqual([item["id"] for item in self.read_queue()["items"]], ["strong"])
        self.assertEqual(report["groups"][0]["keeperIndex"], 1)

    def test_dedupe_dry_run_noop_and_non_study_isolation(self):
        self.topic("A", "A")
        (self.vault / "07_Resource").mkdir()
        (self.vault / "07_Resource/G.md").write_text("# G\n", encoding="utf-8")
        items = [
            make_queue_item("05_Study/A.md", "a1"),
            make_queue_item("05_Study/A.md", "a2"),
            make_queue_item("07_Resource/G.md", "g1", source_kind="guide", block_id="B1", guide_point_kind="base"),
        ]
        self.write_queue(items)
        dry = self.run_json(self.base_args("dedupe", "--dry-run"))
        self.assertEqual(dry["removedCount"], 1)
        self.assertEqual(len(self.read_queue()["items"]), 3)
        applied = self.run_json(self.base_args("dedupe"))
        self.assertEqual(applied["removedCount"], 1)
        self.assertEqual([item["id"] for item in self.read_queue()["items"]], ["a1", "g1"])
        noop = self.run_json(self.base_args("dedupe"))
        self.assertEqual(noop["removedCount"], 0)
        self.assertEqual(noop["groups"], [])
        self.assertEqual(len(self.read_queue()["items"]), 2)

    def test_queue_commit_failure_leaves_new_state_untouched(self):
        self.topic()
        self.write_state(started="2026-12-01T00:00:00.000Z", saved="before")
        before = self.state_path().read_bytes()
        self.write_queue([make_queue_item("05_Study/T1.md", "study-1")])
        with mock.patch.dict(os.environ, {"FAKE_ORCA_FAIL_CMD": "sync-batch"}, clear=False):
            code, out, err = self.run_cli(self.base_args("record", "--topic", "T1", "--saved-state-file", str(self.text_file()), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("injected", out + err)
        self.assertEqual(self.state_path().read_bytes(), before)
        self.assertEqual(self.read_queue()["items"][0]["title"], "T1")
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 0)

    def _split_manifest(self, targets=("C1", "C2"), source="SRC") -> Path:
        path = self.root / "split.json"
        path.write_text(json.dumps({
            "schemaVersion": 1,
            "sourceTopic": source,
            "targetTopics": list(targets),
            "h2Moves": [],
            "ownerApprovalRef": "approval-1",
        }), encoding="utf-8")
        return path

    def test_migrate_split_inherits_parent_started_at_to_prevent_anki_regression(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        parent_start = "2026-12-01T00:00:00.000Z"
        self.write_state("SRC", title="父题", started=parent_start)
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=8)])
        manifest = self._split_manifest(targets=("C1",), source="SRC")
        with mock.patch.object(si, "utc_now_iso", return_value=self.NOW):
            report = self.run_json(self.base_args("migrate-split", "--manifest", str(manifest), "--today", "2026-12-20"))
        state = json.loads(self.state_path("C1").read_text(encoding="utf-8"))
        item = next(item for item in self.read_queue()["items"] if item["sourcePath"] == "05_Study/C1.md")
        self.assertEqual(state["startedAt"], parent_start)
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(state["savedState"], None)
        self.assertEqual(set(state), set(si.STATE_V4_KEYS))
        self.assertEqual(item["title"], "[S2 · 进行中] 子题")
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["status"], "active")
        self.assertEqual(report["sourceResolvedId"], "SRC")

    def test_migrate_split_keeps_earlier_existing_target_start(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        self.write_state("SRC", title="父题", started="2026-12-05T00:00:00.000Z")
        self.write_state("C1", title="子题", started="2026-12-01T00:00:00.000Z", saved="child")
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=8), make_queue_item("05_Study/C1.md", "child", priority=4)])
        report = self.run_json(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",))), "--today", "2026-12-20"))
        state = json.loads(self.state_path("C1").read_text(encoding="utf-8"))
        item = next(item for item in self.read_queue()["items"] if item["id"] == "child")
        self.assertEqual(state["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(state["savedState"], "child")
        self.assertEqual(item["priority"], 4)
        self.assertEqual(item["title"], "[S2 · 进行中] 子题")
        self.assertEqual(report["migratedTopics"][0]["startedInherited"], False)
        self.assertEqual(report["migratedTopics"][0]["preservedExistingState"], True)

    def test_migrate_split_preserves_child_s3_and_graduation(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        self.write_state("SRC", title="父题", started="2026-12-05T00:00:00.000Z")
        self.write_state("C1", title="子题", stage="S3", started="2026-12-01T00:00:00.000Z", mastered="2026-12-10T00:00:00.000Z", saved="stress")
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=8), make_queue_item("05_Study/C1.md", "child", priority=7)])
        report = self.run_json(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",), source="SRC")), "--today", "2026-12-20"))
        state = json.loads(self.state_path("C1").read_text(encoding="utf-8"))
        item = next(item for item in self.read_queue()["items"] if item["id"] == "child")
        self.assertEqual(state["stage"], "S3")
        self.assertEqual(state["masteredAt"], "2026-12-10T00:00:00.000Z")
        self.assertEqual(state["savedState"], "stress")
        self.assertEqual(item["title"], "[S3 · 待压测] 子题")
        self.assertEqual(item["priority"], 7)
        self.assertEqual(report["migratedTopics"][0]["stage"], "S3")

    def test_migrate_split_accepts_legacy_parent_state_without_leaving_v3(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        legacy = self._legacy_started_state("SRC")
        self.write_raw_state("SRC", legacy)
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=6)])
        self.run_json(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",))), "--today", "2026-12-20"))
        child = json.loads(self.state_path("C1").read_text(encoding="utf-8"))
        self.assertEqual(child["schemaVersion"], 4)
        self.assertEqual(child["startedAt"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(set(child), set(si.STATE_V4_KEYS))
        self.assertEqual(json.loads(self.state_path("SRC").read_text(encoding="utf-8"))["schemaVersion"], 3)
        item = next(item for item in self.read_queue()["items"] if item["sourcePath"] == "05_Study/C1.md")
        self.assertEqual(item["title"], "[S2 · 进行中] 子题")

    def _legacy_started_state(self, topic_id):
        return {
            "schemaVersion": 3,
            "topicId": topic_id,
            "relPath": f"05_Study/{topic_id}.md",
            "title": topic_id,
            "stage": "S2",
            "lastSessionAt": "2026-12-01T08:00:00+08:00",
            "graduated": False,
            "subskills": [],
        }

    def test_migrate_split_missing_target_queue_item_creates_it_with_priority_floor(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        self.write_state("SRC", title="父题", started="2026-12-01T00:00:00.000Z")
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=9)])
        self.run_json(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",))), "--today", "2026-12-20"))
        item = next(item for item in self.read_queue()["items"] if item["sourcePath"] == "05_Study/C1.md")
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["title"], "[S2 · 进行中] 子题")
        self.assertEqual(item["intervalDays"], 2)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["topicId"], "C1")

    def test_migrate_split_dry_run_writes_nothing(self):
        self.topic("SRC", "父题")
        self.topic("C1", "子题")
        self.write_state("SRC", title="父题", started="2026-12-01T00:00:00.000Z")
        self.write_queue([make_queue_item("05_Study/SRC.md", "src", priority=8)])
        before = self.queue_path.read_bytes()
        report = self.run_json(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",))), "--today", "2026-12-20", "--dry-run"))
        self.assertFalse(self.state_path("C1").exists())
        self.assertEqual(self.queue_path.read_bytes(), before)
        self.assertTrue(report["commit"]["dryRun"])
        self.assertEqual(report["commit"]["wouldWriteStateCount"], 1)
        self.assertEqual(report["commit"]["wouldRunOpsCount"], 1)

    def test_migrate_split_invalid_manifest_rejected_before_writes(self):
        self.topic("SRC", "父题")
        self.write_state("SRC", title="父题", started="2026-12-01T00:00:00.000Z")
        manifest = self.root / "bad-split.json"
        manifest.write_text(json.dumps({"schemaVersion": 2, "sourceTopic": "", "targetTopics": []}), encoding="utf-8")
        code, out, err = self.run_cli(self.base_args("migrate-split", "--manifest", str(manifest), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("schema", (out + err).lower())
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.state_path("C1").exists())
        with self.assertRaises(ValueError):
            si.validate_split_manifest({"schemaVersion": True})
        with self.assertRaises(ValueError):
            si.validate_split_manifest({"schemaVersion": 1, "sourceTopic": "SRC", "targetTopics": []})

    def test_migrate_split_rejects_symlink_target_escape(self):
        self.topic("SRC", "父题")
        self.write_state("SRC", title="父题", started="2026-12-01T00:00:00.000Z")
        outside = self.root / "outside-child.md"
        outside.write_text(topic_markdown("外部"), encoding="utf-8")
        (self.vault / "05_Study/C1.md").symlink_to(outside)
        code, out, err = self.run_cli(self.base_args("migrate-split", "--manifest", str(self._split_manifest(targets=("C1",))), "--today", "2026-12-20"))
        self.assertNotEqual(code, 0)
        self.assertIn("escape", (out + err).lower())
        self.assertEqual(outside.read_text(encoding="utf-8"), topic_markdown("外部"))
        self.assertFalse(self.state_path("C1").exists())
        self.assertEqual(self.calls(), [])


class TestOrcaCliAdapter(SocraticIrTestCase):
    def test_resolve_cli_prefers_environment_python_or_node_based_on_extension(self):
        python_bin = self.root / "custom-cli"
        node_bin = self.root / "custom-cli.js"
        empty_home = self.root / "empty-home"
        empty_home.mkdir()
        path_bin = self.root / "path-orca-ir-queue"
        path_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        path_bin.chmod(0o755)
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(python_bin)}, clear=False):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), [str(python_bin)])
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(node_bin)}, clear=False):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["node", str(node_bin)])
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": ""}, clear=False), mock.patch.object(Path, "home", return_value=empty_home), mock.patch("shutil.which", return_value=str(path_bin)):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), [str(path_bin)])

    def test_resolve_cli_uses_home_local_bin_then_path_then_developer_fallback(self):
        home = self.root / "fake-home"
        local = home / ".local" / "bin" / "orca-ir-queue"
        local.parent.mkdir(parents=True)
        local.write_text("#!/bin/sh\n", encoding="utf-8")
        local.chmod(0o755)
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": ""}, clear=False), mock.patch.object(Path, "home", return_value=home):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), [str(local)])
        local.unlink()
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": ""}, clear=False), mock.patch.object(Path, "home", return_value=home), mock.patch("shutil.which", return_value="/usr/local/bin/orca-ir-queue"):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["/usr/local/bin/orca-ir-queue"])
        fallback = home / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
        fallback.parent.mkdir(parents=True)
        fallback.write_text("// js\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": ""}, clear=False), mock.patch.object(Path, "home", return_value=home), mock.patch("shutil.which", return_value=None):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["node", str(fallback)])

    def test_resolve_cli_missing_raises_structured_error(self):
        home = self.root / "empty-home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": ""}, clear=False), mock.patch.object(Path, "home", return_value=home), mock.patch("shutil.which", return_value=None):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.resolve_orca_ir_queue_cmd()
        self.assertEqual(caught.exception.code, "ORCA_IR_QUEUE_NOT_FOUND")
        self.assertIn("orca-ir-queue", caught.exception.message)
        self.assertIn("ORCA_IR_QUEUE_BIN", caught.exception.message)
        self.assertEqual(str(caught.exception).split("]")[0], "[ORCA_IR_QUEUE_NOT_FOUND")

    def test_run_orca_cli_timeout_is_explicit_and_structured(self):
        with mock.patch.dict(os.environ, {"FAKE_ORCA_SLEEP_SEC": "0.25"}, clear=False):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir, timeout=0.03)
        self.assertEqual(caught.exception.code, "CLI_TIMEOUT")
        self.assertIn("0.03", caught.exception.message)
        self.assertIn("list", caught.exception.message)
        self.assertEqual(caught.exception.__class__, si.OrcaIrQueueError)

    def test_run_orca_cli_nonzero_uses_structured_stderr(self):
        with mock.patch.dict(os.environ, {"FAKE_ORCA_FAIL_CMD": "list"}, clear=False):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir)
        self.assertEqual(caught.exception.code, "INJECTED")
        self.assertEqual(caught.exception.message, "injected")
        self.assertIn("[INJECTED]", str(caught.exception))
        self.assertIsInstance(caught.exception, RuntimeError)

    def test_run_orca_cli_bad_json_and_non_object_are_errors(self):
        with mock.patch.dict(os.environ, {"FAKE_ORCA_BAD_JSON": "1"}, clear=False):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir)
        self.assertEqual(caught.exception.code, "CLI_BAD_JSON")
        self.assertIn("Invalid JSON", caught.exception.message)
        completed = mock.Mock(returncode=0, stdout="[]", stderr="")
        with mock.patch("socratic_ir.subprocess.run", return_value=completed):
            with self.assertRaises(si.OrcaIrQueueError) as non_object:
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir)
        self.assertEqual(non_object.exception.code, "CLI_BAD_JSON")
        self.assertIn("object", non_object.exception.message)

    def test_run_orca_cli_oserror_is_wrapped(self):
        with mock.patch("socratic_ir.subprocess.run", side_effect=OSError("cannot execute")):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir)
        self.assertEqual(caught.exception.code, "CLI_OS_ERROR")
        self.assertIn("cannot execute", caught.exception.message)
        self.assertEqual(len(caught.exception.args), 1)
        self.assertIsInstance(caught.exception.__cause__, OSError)

    def test_run_orca_cli_empty_stdout_is_success_and_ok_false_is_error(self):
        empty = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch("socratic_ir.subprocess.run", return_value=empty) as runner:
            self.assertEqual(si.run_orca_cli(["update"], state_dir=self.state_dir), {"ok": True})
        self.assertEqual(runner.call_args.kwargs["timeout"], si.DEFAULT_CLI_TIMEOUT)
        failed = mock.Mock(returncode=0, stdout=json.dumps({"ok": False, "code": "NOPE", "error": "bad"}), stderr="")
        with mock.patch("socratic_ir.subprocess.run", return_value=failed):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.run_orca_cli(["list"], state_dir=self.state_dir)
        self.assertEqual(caught.exception.code, "NOPE")
        self.assertEqual(caught.exception.message, "bad")

    def test_list_queue_items_passes_state_dir_filters_and_validates_list(self):
        self.write_queue([make_queue_item("05_Study/T1.md", "s1")])
        items = si.list_queue_items(self.state_dir, source_kind="study", status="all")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "s1")
        call = self.calls()[-1]
        self.assertEqual(call["argv"][0], "list")
        self.assertIn("--status", call["argv"])
        self.assertIn("study", call["argv"])
        bad = mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "items": {}}), stderr="")
        with mock.patch("socratic_ir.subprocess.run", return_value=bad):
            with self.assertRaises(si.OrcaIrQueueError) as caught:
                si.list_queue_items(self.state_dir)
        self.assertEqual(caught.exception.code, "CLI_BAD_JSON")
        self.assertIn("items", caught.exception.message)

    def test_run_orca_sync_batch_empty_is_noop_and_nonempty_uses_spec_dry_run(self):
        self.assertEqual(si.run_orca_sync_batch([], state_dir=self.state_dir), {"ok": True, "dryRun": False, "results": []})
        self.assertEqual(self.calls(), [])
        self.write_queue([make_queue_item("05_Study/T1.md", "s1", title="before")])
        result = si.run_orca_sync_batch([{"op": "update", "id": "s1", "patch": {"title": "after"}}], state_dir=self.state_dir, dry_run=True)
        self.assertTrue(result["dryRun"])
        self.assertEqual(self.read_queue()["items"][0]["title"], "before")
        call = self.calls()[-1]
        self.assertEqual(call["argv"][0], "sync-batch")
        self.assertIn("--dry-run", call["argv"])
        self.assertEqual(call["ops"][0]["patch"]["title"], "after")


class TestRemovedCommands(SocraticIrTestCase):
    def test_pick_command_is_removed(self):
        with self.assertRaises(SystemExit) as caught:
            si.build_parser().parse_args(["pick", "--count", "3"])
        self.assertEqual(caught.exception.code, 2)

    def test_triage_command_is_removed(self):
        with self.assertRaises(SystemExit) as caught:
            si.build_parser().parse_args(["triage", "--topic", "T1"])
        self.assertEqual(caught.exception.code, 2)

    def test_record_batch_command_is_removed(self):
        with self.assertRaises(SystemExit) as caught:
            si.build_parser().parse_args(["record-batch", "--input", "batch.json"])
        self.assertEqual(caught.exception.code, 2)

    def test_sync_h2_command_is_removed(self):
        with self.assertRaises(SystemExit) as caught:
            si.build_parser().parse_args(["sync-h2", "--topic", "T1"])
        self.assertEqual(caught.exception.code, 2)

    def test_migrate_state_is_registered_with_controls(self):
        args = si.build_parser().parse_args(["migrate-state", "--dry-run", "--sync-queue"])
        self.assertEqual(args.command, "migrate-state")
        self.assertTrue(args.dry_run)
        self.assertTrue(args.sync_queue)
        parsed = si.build_parser().parse_args(["record", "--topic", "T1", "--saved-state-file", "state.txt", "--mastered", "--days", "7"])
        self.assertEqual(parsed.command, "record")
        self.assertTrue(parsed.mastered)
        self.assertEqual(parsed.days, 7)
        self.assertEqual(parsed.saved_state_file, "state.txt")


class TestR2Regressions(SocraticIrTestCase):
    def _assert_priorities_schema_v2_contract(self, payload):
        iso_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$")
        topic_id_re = re.compile(r"^[A-Za-z0-9_.-]+$")
        uuid_re = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")

        self.assertIsInstance(payload, dict)
        self.assertIs(type(payload["schemaVersion"]), int)
        self.assertEqual(payload["schemaVersion"], 2)
        self.assertIs(type(payload["releaseMinLevel"]), int)
        self.assertEqual(payload["releaseMinLevel"], 1)
        self.assertEqual(payload["sourceDeck"], "orca-ir-queue")
        self.assertIsInstance(payload["generatedAt"], str)
        self.assertRegex(payload["generatedAt"], iso_re)
        self.assertIsInstance(payload["activeTopics"], list)
        self.assertIsInstance(payload["dormantTopicIds"], list)
        for dormant_id in payload["dormantTopicIds"]:
            self.assertIsInstance(dormant_id, str)
            self.assertRegex(dormant_id, topic_id_re)

        release_min_level = payload["releaseMinLevel"]
        seen_topic_ids = set()
        for row in payload["activeTopics"]:
            self.assertIsInstance(row, dict)
            topic_id = row["topicId"]
            self.assertIsInstance(topic_id, str)
            self.assertRegex(topic_id, topic_id_re)
            self.assertNotIn(topic_id, seen_topic_ids)
            seen_topic_ids.add(topic_id)

            priority_score = row["priorityScore"]
            self.assertNotIsInstance(priority_score, bool)
            self.assertIsInstance(priority_score, (int, float))

            business_priority = row["businessPriority"]
            self.assertIs(type(business_priority), int)
            self.assertGreaterEqual(business_priority, 1)
            self.assertLessEqual(business_priority, 10)

            self.assertIs(type(row["graduated"]), bool)

            latest_released_at = row["latestReleasedAt"]
            self.assertIn(
                latest_released_at is None or (isinstance(latest_released_at, str) and bool(iso_re.match(latest_released_at))),
                (True,),
            )

            released_note_ids = row["releasedNoteIds"]
            self.assertIsInstance(released_note_ids, list)
            self.assertEqual(len(released_note_ids), len(set(released_note_ids)))
            for note_id in released_note_ids:
                self.assertIsInstance(note_id, str)
                self.assertRegex(note_id, uuid_re)

            released_h2s = row["releasedH2s"]
            unreleased_h2s = row["unreleasedH2s"]
            self.assertIsInstance(released_h2s, list)
            self.assertIsInstance(unreleased_h2s, list)
            for h2_row in released_h2s:
                self.assertIsInstance(h2_row, dict)
                self.assertIsInstance(h2_row["id"], str)
                self.assertIsInstance(h2_row["h2"], str)
                self.assertIs(type(h2_row["level"]), int)
                self.assertGreaterEqual(h2_row["level"], release_min_level)
                self.assertIsInstance(h2_row["noteIds"], list)
                for note_id in h2_row["noteIds"]:
                    self.assertIsInstance(note_id, str)
                    self.assertRegex(note_id, uuid_re)
            for h2_row in unreleased_h2s:
                self.assertIsInstance(h2_row, dict)
                self.assertIsInstance(h2_row["id"], str)
                self.assertIsInstance(h2_row["h2"], str)
                self.assertIs(type(h2_row["level"]), int)
                self.assertLess(h2_row["level"], release_min_level)
                self.assertIsInstance(h2_row["noteIds"], list)
                for note_id in h2_row["noteIds"]:
                    self.assertIsInstance(note_id, str)
                    self.assertRegex(note_id, uuid_re)
        return payload

    def test_valid_topic_id_allows_internal_space_and_rejects_controls(self):
        self.assertEqual(si._valid_topic_id("S26Q4_055 综合母题"), "S26Q4_055 综合母题")
        for bad in (
            "",
            "   ",
            " S26Q4_055",
            "S26Q4_055 ",
            "S26Q4_055\n母题",
            "S26Q4_055\r母题",
            "S26Q4_055\t母题",
            "S26Q4_055\x00母题",
            "a/b",
            "a\\b",
            ".",
            "..",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                si._valid_topic_id(bad)

    def test_spaced_topic_full_lifecycle_and_export(self):
        topic_id = "S26Q4_055 综合母题"
        self.topic(topic_id, "综合母题")
        self.write_queue([make_queue_item(f"05_Study/{topic_id}.md", "iq_space", priority=7)])

        q_rep = self.run_json(self.base_args("queue", "--today", "2027-01-01"))
        self.assertEqual([item["topicId"] for item in q_rep["items"]], [topic_id])

        d_rep = self.run_json(self.base_args("due", "--as-of", "2027-01-01"))
        self.assertEqual([item["topicId"] for item in d_rep["items"]], [topic_id])

        self.run_json(self.base_args("init", "--topic", topic_id))
        st_rep = self.run_json(self.base_args("status", "--topic", topic_id))
        self.assertEqual(st_rep["topicId"], topic_id)
        self.assertTrue(st_rep["state"]["initialized"])

        saved = self.text_file("resume from:\nTopic: 综合母题\n", name="spaced.txt")
        rec_rep = self.run_json(
            self.base_args("record", "--topic", topic_id, "--saved-state-file", str(saved), "--today", "2027-01-01")
        )
        self.assertEqual(rec_rep["state"]["stage"], "S2")
        self.assertIsNotNone(rec_rep["state"]["startedAt"])

        mas_rep = self.run_json(
            self.base_args("record", "--topic", topic_id, "--mastered", "--today", "2027-01-01")
        )
        self.assertEqual(mas_rep["state"]["stage"], "S3")

        grad_rep = self.run_json(self.base_args("graduate", "--topic", topic_id))
        self.assertTrue(grad_rep["graduated"])

        mig_rep = self.run_json(self.base_args("migrate-state", "--dry-run"))
        self.assertEqual(mig_rep["errorCount"], 0)
        self.assertEqual(mig_rep["unchangedCount"], 1)

        # Prefix resolution in migrate-split
        self.assertEqual(si.resolve_split_topic_selector("S26Q4_055", self.vault)[0], topic_id)
        child_id = "S26Q4_056 子题"
        self.topic(child_id, "子题")
        manifest = self.root / "split-manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "sourceTopic": "S26Q4_055",
                    "targetTopics": [child_id],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        split_rep = self.run_json(self.base_args("migrate-split", "--manifest", str(manifest), "--today", "2027-01-01"))
        self.assertEqual(split_rep["sourceResolvedId"], topic_id)
        self.assertEqual(split_rep["migratedTopics"][0]["topicId"], child_id)
        self.assertTrue(split_rep["migratedTopics"][0]["startedInherited"])

        # export-priorities releases both graduated spaced parent and inherited child
        exp_rep = self.run_json(self.base_args("export-priorities"))
        by_id = {row["topicId"]: row for row in exp_rep["activeTopics"]}
        self.assertIn(topic_id, by_id)
        self.assertTrue(by_id[topic_id]["graduated"])
        self.assertEqual(len(by_id[topic_id]["releasedH2s"]), 2)
        self.assertEqual(by_id[topic_id]["unreleasedH2s"], [])

    def test_sync_ir_priorities_accepts_ascii_export(self):
        self.topic("S26Q4_055", "ASCII课题")
        self.write_queue([make_queue_item("05_Study/S26Q4_055.md", "iq_ascii", priority=7, graduated=True, status="done", done_reason="graduated")])
        exp_rep = self.run_json(self.base_args("export-priorities"))
        validated = self._assert_priorities_schema_v2_contract(exp_rep)
        self.assertEqual(len(validated["activeTopics"]), 1)
        row = validated["activeTopics"][0]
        self.assertEqual(row["topicId"], "S26Q4_055")
        self.assertEqual(row["businessPriority"], 7)
        self.assertTrue(row["graduated"])
        self.assertEqual(len(row["releasedH2s"]), 2)
        self.assertEqual(row["unreleasedH2s"], [])

    def test_resolve_split_selector_blocks_traversal_and_allows_abs_path(self):
        topic_path = self.topic("S26Q4_055 综合母题", "综合母题")
        self.assertEqual(si.resolve_split_topic_selector(str(topic_path), self.vault)[0], "S26Q4_055 综合母题")
        for bad in ("../outside", "./../outside", "05_Study/../../outside", "/etc/passwd", "../S26Q4_055"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                si.resolve_split_topic_selector(bad, self.vault)
        dangling = self.vault / "05_Study" / "dangling.md"
        dangling.symlink_to(self.root / "nonexistent-target.md")
        with self.assertRaises(ValueError):
            si.resolve_split_topic_selector("dangling", self.vault)
        with mock.patch("socratic_ir.os.lstat", side_effect=OSError("boom")):
            with self.assertRaises(ValueError):
                si.safe_resolve_under(self.vault, "05_Study/S26Q4_055 综合母题.md")

    def test_resolve_external_path_relative_and_atomic_write_single_name(self):
        orig_cwd = os.getcwd()
        try:
            sub = self.root / "subdir"
            sub.mkdir()
            os.chdir(sub)
            resolved = si.resolve_external_path("../vault")
            self.assertEqual(resolved, self.vault.resolve())
            si.atomic_write_json(Path("out.json"), {"ok": True})
            self.assertEqual(json.loads((sub / "out.json").read_text(encoding="utf-8")), {"ok": True})
        finally:
            os.chdir(orig_cwd)

    def test_guide_multi_point_not_duplicate_and_inactive_rows_do_not_pollute(self):
        guide_dir = self.vault / "07_Resource" / "Personal"
        guide_dir.mkdir(parents=True)
        (guide_dir / "G1.md").write_text("---\nstatus: active\n---\n# Guide 1\n", encoding="utf-8")
        self.topic("S1", "Study 1")
        self.write_queue(
            [
                make_queue_item("07_Resource/Personal/G1.md", "g1", source_kind="guide", block_id="IR-1", title="卡点1"),
                make_queue_item("07_Resource/Personal/G1.md", "g2", source_kind="guide", block_id="IR-2", title="卡点2"),
                make_queue_item("05_Study/S1.md", "s_active", source_kind="study", status="active"),
                make_queue_item("05_Study/S1.md", "s_done", source_kind="study", status="done"),
            ]
        )
        rep = self.run_json(self.base_args("queue", "--today", "2027-01-01"))
        by_point = {item["pointId"]: item for item in rep["items"]}
        self.assertFalse(by_point["g1"]["duplicate"])
        self.assertFalse(by_point["g2"]["duplicate"])
        self.assertFalse(by_point["s_active"]["duplicate"])
        self.assertEqual(rep["duplicates"], [])

    def test_export_graduated_queue_item_without_state_releases_all_h2s(self):
        self.topic("G_NOSTATE", "无状态毕业课题")
        item_with_ts = make_queue_item(
            "05_Study/G_NOSTATE.md",
            "iq_g1",
            status="done",
            graduated=True,
            done_reason="graduated",
        )
        item_with_ts["updatedAt"] = "2026-12-25T06:00:00.000Z"
        self.topic("G_NOTS", "无时间毕业课题")
        item_no_ts = make_queue_item(
            "05_Study/G_NOTS.md",
            "iq_g2",
            status="done",
            graduated=True,
            done_reason="graduated",
        )
        item_no_ts["updatedAt"] = None
        item_no_ts["lastReviewedAt"] = None
        self.write_queue([item_with_ts, item_no_ts])
        exp_rep = self.run_json(self.base_args("export-priorities"))
        validated = self._assert_priorities_schema_v2_contract(exp_rep)
        by_id = {row["topicId"]: row for row in validated["activeTopics"]}
        self.assertEqual(len(by_id["G_NOSTATE"]["releasedH2s"]), 2)
        self.assertEqual(by_id["G_NOSTATE"]["unreleasedH2s"], [])
        self.assertEqual(by_id["G_NOSTATE"]["latestReleasedAt"], "2026-12-25T06:00:00.000Z")
        self.assertEqual(len(by_id["G_NOTS"]["releasedH2s"]), 2)
        self.assertEqual(by_id["G_NOTS"]["unreleasedH2s"], [])
        self.assertIsNone(by_id["G_NOTS"]["latestReleasedAt"])
        self.assertEqual(len(validated["activeTopics"]), 2)

    def test_convert_state_to_v4_retains_legacy_progress_timestamps(self):
        base = {"schemaVersion": 2, "topicId": "L1", "relPath": "05_Study/L1.md", "title": "旧课题"}
        s_passed = si.convert_state_to_v4({**base, "subskills": [{"id": "SS1", "h2": "甲", "level": 4, "passedAt": "2026-10-01T00:00:00Z"}]})
        self.assertEqual(s_passed["startedAt"], "2026-10-01T00:00:00.000Z")
        s_date = si.convert_state_to_v4({**base, "subskills": [{"id": "SS1", "h2": "甲", "level": 2, "lastCheckedDate": "2026-10-02"}]})
        self.assertIsNotNone(s_date["startedAt"])
        s_upd = si.convert_state_to_v4({**base, "updatedAt": "2026-10-03T12:00:00Z", "subskills": [{"id": "SS1", "h2": "甲", "level": 1}]})
        self.assertEqual(s_upd["startedAt"], "2026-10-03T12:00:00.000Z")

    def test_migrate_split_inherits_parent_graduated_at_when_started_missing(self):
        self.topic("PARENT", "父课题")
        self.topic("CHILD", "子课题")
        self.write_state("PARENT", stage="S4", graduated=True, graduated_at="2026-11-15T00:00:00.000Z", started=None)
        self.write_queue([make_queue_item("05_Study/PARENT.md", "iq_p", status="done", graduated=True, done_reason="graduated")])
        manifest = self.root / "split-grad.json"
        manifest.write_text(json.dumps({"schemaVersion": 1, "sourceTopic": "PARENT", "targetTopics": ["CHILD"]}), encoding="utf-8")
        rep = self.run_json(self.base_args("migrate-split", "--manifest", str(manifest), "--today", "2027-01-01"))
        self.assertEqual(rep["migratedTopics"][0]["startedAt"], "2026-11-15T00:00:00.000Z")
        self.assertTrue(rep["migratedTopics"][0]["startedInherited"])

    def test_cmd_record_refreshes_title_and_rejects_terminal_queue_without_state(self):
        self.topic("RENAMED", "新标题")
        self.write_queue([make_queue_item("05_Study/RENAMED.md", "iq_r", title="[待开练] 旧标题")])
        self.write_state("RENAMED", title="旧标题")
        rep = self.run_json(self.base_args("record", "--topic", "RENAMED", "--today", "2027-01-01"))
        self.assertIn("新标题", rep["pointUpdate"]["titleAfter"])

        self.topic("DONE_NOSTATE", "终态课题")
        self.write_queue([make_queue_item("05_Study/DONE_NOSTATE.md", "iq_d", status="done", graduated=True, done_reason="graduated")])
        code, _, _ = self.run_cli(self.base_args("record", "--topic", "DONE_NOSTATE", "--today", "2027-01-01"))
        self.assertNotEqual(code, 0)

    def test_dst_offsets_and_local_midnight_boundary(self):
        import time

        self.assertTrue(hasattr(time, "tzset"), "time.tzset not available on this platform")
        old_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/New_York"
            time.tzset()
            # Spring forward: 2027-03-14 EST (-05:00) -> 2027-03-15 EDT (-04:00)
            self.assertEqual(si.date_key_to_iso("2027-03-14"), "2027-03-14T05:00:00.000Z")
            self.assertEqual(si.date_key_to_iso("2027-03-15"), "2027-03-15T04:00:00.000Z")
            self.assertEqual(si.iso_to_local_date_key("2027-03-15T03:59:59.000Z"), "2027-03-14")
            self.assertEqual(si.iso_to_local_date_key("2027-03-15T04:00:00.000Z"), "2027-03-15")
            self.assertTrue(si.is_review_due_on_date("2027-03-15T03:59:59.000Z", "2027-03-14"))
            self.assertFalse(si.is_review_due_on_date("2027-03-15T04:00:00.000Z", "2027-03-14"))
            # Fall back: 2027-11-07 EDT (-04:00) -> 2027-11-08 EST (-05:00)
            self.assertEqual(si.date_key_to_iso("2027-11-07"), "2027-11-07T04:00:00.000Z")
            self.assertEqual(si.date_key_to_iso("2027-11-08"), "2027-11-08T05:00:00.000Z")
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()


if __name__ == "__main__":
    unittest.main()
