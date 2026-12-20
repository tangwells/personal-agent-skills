#!/usr/bin/env python3
"""Unit tests for ob-glossary/scripts/glossary_tool.py."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import glossary_tool as gt


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class GlossaryToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name)
        self._build_clean_vault()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_clean_vault(self) -> None:
        write_text(
            self.vault / "03_Area" / "A08" / "A08.md",
            """---
type: area
area_id: A08
status: active
tags:
  - doing
aliases:
  - "#Area/设施规划"
glossary: "[[07_Resource/术语/areas/A08/GLOSSARY|A08 术语库]]"
---
# 领域描述
- **领域名称**：(name:: 设施规划)

# 领域资料
````tabs
tab: 术语库
[[07_Resource/术语/areas/A08/GLOSSARY|A08 术语库]]
````
""",
        )

        write_text(
            self.vault / "04_Project" / "P26_3.md",
            """---
tags:
  - doing
  - Area/设施规划
aliases:
  - "#Project/双面桌自动布局"
glossary: "[[07_Resource/术语/projects/P26_3/GLOSSARY|P26_3 术语库]]"
---
# 描述
- 名称：(name:: 双面桌车间自动布局)

# 资料
````tabs
tab: 术语库
[[07_Resource/术语/projects/P26_3/GLOSSARY|P26_3 术语库]]
[[07_Resource/术语/areas/A08/GLOSSARY|A08 术语库]]
````
""",
        )

        write_text(
            self.vault / "04_Project" / "P26_4.md",
            """---
tags:
  - doing
  - Area/设施规划
aliases:
  - "#Project/多排走廊布局"
glossary: "[[07_Resource/术语/projects/P26_4/GLOSSARY|P26_4 术语库]]"
---
# 描述
- 名称：(name:: 多排走廊布局优化)

# 资料
````tabs
tab: 术语库
[[07_Resource/术语/projects/P26_4/GLOSSARY|P26_4 术语库]]
````
""",
        )

        write_text(
            self.vault / "07_Resource" / "术语" / "GLOSSARY-MAP.md",
            """# Glossary Map

## Contexts

### Areas（领域）
- [A08 设施规划](./areas/A08/GLOSSARY.md): 设施规划通用术语

### Projects（项目）
- [P26_3 双面桌车间自动布局](./projects/P26_3/GLOSSARY.md): 双面桌项目术语
- [P26_4 多排走廊布局优化](./projects/P26_4/GLOSSARY.md): 多排走廊项目术语

## Relationships
- **A08 设施规划 → P26_3 双面桌车间自动布局**: 继承布局单元并细化
- **A08 设施规划 → P26_4 多排走廊布局优化**: 继承走廊与布局单元
""",
        )

        write_text(
            self.vault / "07_Resource" / "术语" / "areas" / "A08" / "GLOSSARY.md",
            """---
type: glossary
level: area
target: "[[A08]]"
target_name: 设施规划
status: active
updated: 2026-12-05
aliases:
  - A08 术语库
---
# 设施规划

设施布局优化通用术语边界。

## Language

**布局单元**（department / facility unit）:
设施布局优化问题中的不可分割排布对象。
_Avoid_: 部门、科室（在设施布局建模语境下易与组织行政部门混淆）

**主通道**:
车间内用于主干物料搬运的走廊。
_Avoid_: 过道泛指
""",
        )

        write_text(
            self.vault / "07_Resource" / "术语" / "projects" / "P26_3" / "GLOSSARY.md",
            """---
type: glossary
level: project
target: "[[P26_3]]"
target_name: 双面桌车间自动布局
area:
  - "[[A08]]"
status: active
updated: 2026-12-06
aliases:
  - P26_3 术语库
---
# P26_3 双面桌车间自动布局

双面桌建模术语。

## Language

**布局单元（物理工位）**:
双面桌上不可分割的最小占桌排布实体。
_Avoid_: 机台（泛指时）

**跨桌传递**:
沿桌宽方向跨越同一排双面桌两侧的传递。
_Avoid_: 跨桌（易与跨桌接缝混淆）

**跨通道**:
跨越相邻两排双面桌之间过道的传递。
_Avoid_: 与「跨桌传递」混称
""",
        )

        write_text(
            self.vault / "07_Resource" / "术语" / "projects" / "P26_4" / "GLOSSARY.md",
            """---
type: glossary
level: project
target: "[[P26_4]]"
target_name: 多排走廊布局优化
area:
  - "[[A08]]"
status: active
updated: 2026-12-10
aliases:
  - P26_4 术语库
---
# P26_4 多排走廊布局优化

多排走廊建模术语。

## Language

**双走廊排布**:
包含两条平行主通道的多行排布形态。
_Avoid_: 两排布局
""",
        )

    def _run_json(self, fn, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fn(*args)
        return rc, json.loads(buf.getvalue())

    def test_verify_clean_vault_passes(self) -> None:
        rc, data = self._run_json(gt.cmd_verify, self.vault, None, True)
        self.assertEqual(rc, 0)
        self.assertTrue(data["ok"])
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["warnings"], [])

    def test_lookup_project_inherits_and_overrides_area(self) -> None:
        rc, data = self._run_json(gt.cmd_lookup, self.vault, "P26_3", True)
        self.assertEqual(rc, 0)
        self.assertEqual(data["target"]["parent_areas"], ["A08"])
        origins = {t["term"]: t["effective_origin"] for t in data["effective_terms"]}
        self.assertEqual(origins["布局单元（物理工位）"], "project:P26_3")
        self.assertEqual(origins["布局单元"], "area:A08 (overridden by P26_3)")
        self.assertEqual(origins["主通道"], "area:A08 (inherited)")
        # Sibling project reference included
        sib_ids = [r["id"] for r in data["related_project_glossaries"]]
        self.assertEqual(sib_ids, ["P26_4"])
        # Narrative avoid ("与「跨桌传递」混称") must NOT pollute avoid_map with canonical term
        self.assertNotIn("跨桌传递", data["avoid_map"])
        self.assertIn("跨桌", data["avoid_map"])

    def test_lookup_by_area_tag(self) -> None:
        rc, data = self._run_json(gt.cmd_lookup, self.vault, "Area/设施规划", True)
        self.assertEqual(rc, 0)
        self.assertEqual(data["target"]["id"], "A08")
        self.assertEqual(data["target"]["child_projects"], ["P26_3", "P26_4"])

    def test_verify_accepts_legacy_embed(self) -> None:
        note = self.vault / "04_Project" / "P26_3.md"
        note.write_text(
            note.read_text(encoding="utf-8").replace(
                "\n[[07_Resource/术语/projects/P26_3/GLOSSARY", "\n![[07_Resource/术语/projects/P26_3/GLOSSARY"
            ),
            encoding="utf-8",
        )
        rc, data = self._run_json(gt.cmd_verify, self.vault, "P26_3", True)
        self.assertFalse(any("Missing live link" in e["message"] for e in data["errors"]))

    def test_verify_detects_missing_link(self) -> None:
        note = self.vault / "04_Project" / "P26_3.md"
        note.write_text(
            note.read_text(encoding="utf-8").replace(
                "\n[[07_Resource/术语/projects/P26_3/GLOSSARY|P26_3 术语库]]", ""
            ),
            encoding="utf-8",
        )
        rc, data = self._run_json(gt.cmd_verify, self.vault, "P26_3", True)
        self.assertEqual(rc, 1)
        self.assertTrue(any("Missing live link" in e["message"] for e in data["errors"]))

    def test_verify_detects_commented_out_link(self) -> None:
        write_text(
            self.vault / "03_Area" / "A08" / "A08.md",
            """---
type: area
area_id: A08
status: active
aliases:
  - "#Area/设施规划"
glossary: "[[07_Resource/术语/areas/A08/GLOSSARY|A08 术语库]]"
---
# 领域资料
````tabs
tab: 术语库
<!-- 首次建立术语库时回填：[[07_Resource/术语/areas/A08/GLOSSARY|A08 术语库]] -->
````
""",
        )
        rc, data = self._run_json(gt.cmd_verify, self.vault, "A08", True)
        self.assertEqual(rc, 1)
        self.assertTrue(any("commented out" in e["message"] for e in data["errors"]))

    def test_verify_detects_avoid_collision_and_missing_map(self) -> None:
        write_text(
            self.vault / "07_Resource" / "术语" / "projects" / "P26_3" / "GLOSSARY.md",
            """---
type: glossary
level: project
target: "[[P26_3]]"
target_name: 双面桌车间自动布局
status: active
updated: 2026-12-06
---
# P26_3

## Language

**跨桌传递**:
沿桌宽方向传递。
_Avoid_: 跨桌

**跨桌**:
自相冲突的重复定义。
_Avoid_: 跳桌
""",
        )
        # Remove P26_3 from GLOSSARY-MAP.md
        write_text(
            self.vault / "07_Resource" / "术语" / "GLOSSARY-MAP.md",
            """# Glossary Map
### Areas（领域）
- [A08 设施规划](./areas/A08/GLOSSARY.md): ok
### Projects（项目）
- [P26_4 多排走廊布局优化](./projects/P26_4/GLOSSARY.md): ok
## Relationships
- **A08 → P26_4**: ok
""",
        )
        rc, data = self._run_json(gt.cmd_verify, self.vault, "P26_3", True)
        self.assertEqual(rc, 1)
        msgs = [e["message"] for e in data["errors"]]
        self.assertTrue(any("collides with `_Avoid_`" in m for m in msgs))
        self.assertTrue(any("Not registered in 07_Resource/术语/GLOSSARY-MAP.md" in m for m in msgs))

    def test_index_returns_counts(self) -> None:
        rc, data = self._run_json(gt.cmd_index, self.vault, True)
        self.assertEqual(rc, 0)
        self.assertEqual(data["glossary_count"], 3)
        a08 = next(a for a in data["areas"] if a["id"] == "A08")
        self.assertEqual(a08["term_count"], 2)


if __name__ == "__main__":
    unittest.main()
