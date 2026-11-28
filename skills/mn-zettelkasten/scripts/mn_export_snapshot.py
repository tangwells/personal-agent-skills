#!/usr/bin/env python3
"""Export MarginNote study set (default: 知识树) as an atomic offline JSON snapshot.

Runs mn_moc_index.py and mn_relation_index.py into a staging directory, validates
both JSON payloads, and atomically writes moc-index.json, relations.json, and
snapshot-meta.json into <vault>/.mn-snapshot (or --out). Never writes .md files.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent


def configure_utf8_stdio():
    """Ensure stdout/stderr use UTF-8 on Windows consoles without failing on mocks."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def obsidian_config_candidates():
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "obsidian" / "obsidian.json")
    candidates.append(Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json")
    candidates.append(Path.home() / ".config" / "obsidian" / "obsidian.json")
    return candidates


def resolve_vault(vault_arg=None):
    """Resolve target Obsidian vault directory cross-platform."""
    if vault_arg:
        vault = Path(vault_arg).expanduser().resolve()
        if not vault.is_dir():
            raise SystemExit(f"找不到指定的 Obsidian vault 目录：{vault}")
        return vault

    cwd = Path.cwd()
    if (cwd / ".obsidian").is_dir():
        return cwd.resolve()

    cfg_path = next((p for p in obsidian_config_candidates() if p.is_file()), None)
    if cfg_path is None:
        raise SystemExit(
            "未传 --vault 或 --out，当前目录也不是 vault，且找不到 Obsidian 配置文件；"
            "请通过 --vault 或 --out 指定路径。"
        )

    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"读取 {cfg_path} 失败：{exc}；请通过 --vault 或 --out 指定路径。")

    vaults = cfg.get("vaults") or {}
    if len(vaults) != 1:
        listed = ", ".join(
            str(info.get("path", "")) for info in vaults.values() if info.get("path")
        )
        raise SystemExit(
            f"检测到 {len(vaults)} 个 Obsidian vault（{listed or '无'}）；请用 --vault 或 --out 明确指定。"
        )

    vault_path = Path(next(iter(vaults.values())).get("path", "")).expanduser().resolve()
    if not vault_path.is_dir():
        raise SystemExit(f"Obsidian vault 路径不存在：{vault_path}")
    return vault_path


def run_index_script(script_name, study_set, out_dir):
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        raise SystemExit(f"找不到依赖脚本：{script_path}")

    cmd = [sys.executable, str(script_path), "--study-set", study_set, "--out", str(out_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SystemExit(f"执行 {script_name} 失败（退出码 {proc.returncode}）：{detail}")


def atomic_write_bytes(target_path, raw_bytes):
    target_path = Path(target_path)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=f".{target_path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_and_validate(moc_path, rel_path):
    if not moc_path.is_file():
        raise SystemExit(f"导出校验失败：缺少 {moc_path}")
    if not rel_path.is_file():
        raise SystemExit(f"导出校验失败：缺少 {rel_path}")

    try:
        moc_bytes = moc_path.read_bytes()
        moc_data = json.loads(moc_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"读取或解析 moc-index.json 失败：{exc}")

    try:
        rel_bytes = rel_path.read_bytes()
        rel_data = json.loads(rel_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"读取或解析 relations.json 失败：{exc}")

    if not isinstance(moc_data, dict) or not isinstance(moc_data.get("nodes"), list):
        raise SystemExit("导出校验失败：moc-index.json 缺少有效的 nodes 列表。")
    if not isinstance(rel_data, dict) or not isinstance(rel_data.get("relations"), list):
        raise SystemExit("导出校验失败：relations.json 缺少有效的 relations 列表。")

    return moc_data, rel_data, moc_bytes, rel_bytes


def export_snapshot(study_set, out_dir, runner=run_index_script):
    out_path = Path(out_dir)
    with tempfile.TemporaryDirectory(prefix="mn-snapshot-stage-") as tmpdir:
        stage_dir = Path(tmpdir)
        runner("mn_moc_index.py", study_set, stage_dir)
        runner("mn_relation_index.py", study_set, stage_dir)

        moc_data, rel_data, moc_bytes, rel_bytes = load_and_validate(
            stage_dir / "moc-index.json",
            stage_dir / "relations.json",
        )

    nodes = moc_data["nodes"]
    relations = rel_data["relations"]
    top_root_count = sum(
        1
        for n in nodes
        if n.get("parent") is None and (n.get("title") or "").strip().lower() != "inbox"
    )
    exported_at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    meta = {
        "schemaVersion": 1,
        "studySet": moc_data.get("studySet") or study_set,
        "topicid": moc_data.get("topicid") or rel_data.get("topicid") or "",
        "exportedAt": exported_at,
        "nodeCount": len(nodes),
        "topRootCount": top_root_count,
        "relationCount": len(relations),
        "files": ["moc-index.json", "relations.json"],
    }
    meta_bytes = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    out_path.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(out_path / "moc-index.json", moc_bytes)
    atomic_write_bytes(out_path / "relations.json", rel_bytes)
    atomic_write_bytes(out_path / "snapshot-meta.json", meta_bytes)

    total_bytes = len(moc_bytes) + len(rel_bytes) + len(meta_bytes)
    return meta, total_bytes


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="将 MarginNote 学习集（默认：知识树）导出为原子离线 JSON 快照。"
    )
    parser.add_argument("--study-set", default="知识树", help="MarginNote 学习集名称（默认：知识树）")
    parser.add_argument("--vault", help="Obsidian vault 根目录路径（自动定位 <vault>/.mn-snapshot）")
    parser.add_argument("--out", help="显式指定快照输出目录（默认：<vault>/.mn-snapshot）")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只解析并打印目标输出目录与学习集，不连接 MarginNote 或写入文件",
    )
    args = parser.parse_args(argv)

    if args.out:
        out_dir = Path(args.out).expanduser().resolve()
    else:
        vault = resolve_vault(args.vault)
        out_dir = vault / ".mn-snapshot"

    if args.dry_run:
        print(f"[dry-run] 学习集：{args.study_set} -> 输出目录：{out_dir}")
        return 0

    meta, total_bytes = export_snapshot(args.study_set, out_dir)
    size_kb = total_bytes / 1024.0
    print(
        f"导出完成：{out_dir} | 学习集：{meta['studySet']} | 时间：{meta['exportedAt']} | "
        f"顶层根 {meta['topRootCount']} / 总节点 {meta['nodeCount']} / 关系 {meta['relationCount']} | "
        f"合计 {size_kb:.1f} KB"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
