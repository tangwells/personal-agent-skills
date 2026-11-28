#!/usr/bin/env python3
"""Remove the MarginNote "<nav class=mn-outline>" outline block from an .apkg.

The block is written into each note's Back field by the exporter (0.88+) and Bridge 0.92
has no switch for it, so we strip it deterministically from the package.
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile

NAV_RE = re.compile(r'<nav class="mn-outline".*?</nav>', re.S)
BACKUP_ROOT = os.path.join(os.getcwd(), "original-with-outline")


def strip_text(html):
    return NAV_RE.sub("", html)


def strip_apkg(apkg_path, backup=True):
    report = {"apkg": apkg_path, "removedChars": 0, "notesTouched": 0}
    original_bytes = os.path.getsize(apkg_path)
    if backup:
        os.makedirs(BACKUP_ROOT, exist_ok=True)
        target = os.path.join(BACKUP_ROOT, os.path.basename(os.path.dirname(apkg_path))
                              + "__" + os.path.basename(apkg_path))
        shutil.copy2(apkg_path, target)
        report["backup"] = target
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(apkg_path) as zf:
            names = zf.namelist()
            zf.extractall(tmp)
        db = os.path.join(tmp, "collection.anki2")
        con = sqlite3.connect(db)
        cur = con.cursor()
        for nid, flds in cur.execute("select id, flds from notes").fetchall():
            if "mn-outline" not in flds:
                continue
            parts = flds.split("\x1f")
            before = sum(len(p) for p in parts)
            parts = [strip_text(p) for p in parts]
            after = sum(len(p) for p in parts)
            cur.execute("update notes set flds=? where id=?", ("\x1f".join(parts), nid))
            report["removedChars"] += before - after
            report["notesTouched"] += 1
        con.commit()
        report["notesStillWithOutline"] = cur.execute(
            "select count(*) from notes where flds like '%mn-outline%'").fetchone()[0]
        report["noteCount"] = cur.execute("select count(*) from notes").fetchone()[0]
        report["cardCount"] = cur.execute("select count(*) from cards").fetchone()[0]
        con.close()
        tmp_apkg = apkg_path + ".tmp"
        with zipfile.ZipFile(tmp_apkg, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in names:
                zf.write(os.path.join(tmp, name), name)
        shutil.move(tmp_apkg, apkg_path)
    report["originalBytes"] = original_bytes
    report["newBytes"] = os.path.getsize(apkg_path)
    return report


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(json.dumps(strip_apkg(path), ensure_ascii=False, indent=1))
