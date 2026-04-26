from __future__ import annotations

from pathlib import Path
import sys


def _ensure_src_on_path() -> None:
    root = Path(__file__).resolve().parent
    src = root / "src"
    src_str = str(src)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)


def main() -> None:
    _ensure_src_on_path()
    from lisa_voice.__main__ import main as package_main

    package_main()


if __name__ == "__main__":
    main()
