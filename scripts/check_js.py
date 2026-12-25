"""Проверка синтаксиса inline-JS в HTML-страницах (запускается в CI и локально).

Использование: python scripts/check_js.py
Требует установленный Node.js (команда ``node``).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_FILES = (
    "lira_beaty/admin/admin.html",
    "lira_beaty/web/static/index.html",
)
SCRIPT_RE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("node не найден в PATH", file=sys.stderr)
        return 1
    failed = False
    with tempfile.TemporaryDirectory(prefix="lira-js-") as tmp:
        for name in HTML_FILES:
            path = ROOT / name
            text = path.read_text(encoding="utf-8")
            scripts = SCRIPT_RE.findall(text)
            print(f"{name}: inline scripts: {len(scripts)}")
            for index, script in enumerate(scripts):
                target = Path(tmp) / f"{path.stem}_{index}.js"
                target.write_text(script, encoding="utf-8")
                result = subprocess.run(
                    [node, "--check", str(target)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                status = "ok" if result.returncode == 0 else "error"
                print(f"  script {index}: {status}")
                if result.returncode != 0:
                    failed = True
                    print((result.stderr or result.stdout).strip(), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
