"""Build deterministic local bundles for the checked-out RS-Script alpha."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"

def main() -> None:
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"0\.1\.0-alpha\.[1-9][0-9]*", version):
        raise SystemExit("VERSION must identify an RS-Script 0.1.0 alpha.")
    DIST.mkdir(exist_ok=True)
    archive = DIST / f"rs-script-{version}.zip"
    vsix = DIST / f"rs-script-vscode-{version}.vsix"
    scope = [ROOT / name for name in ("rs.py", "README.md", "VERSION", "CHANGELOG.md")]
    for subdir, suffixes in {
        "rs_core": {".py"},
        "docs": {".md"},
        "examples": {".rss"},
        "scripts": {".py"},
        "tests": {".py"},
        "vscode": {".py", ".js", ".json", ".md"},
    }.items():
        for path in (ROOT / subdir).rglob("*"):
            if path.is_file() and path.suffix in suffixes and not any(
                part.startswith(".") or part in ("node_modules", "__pycache__", "dist")
                for part in path.relative_to(ROOT).parts
            ):
                scope.append(path)
    with TemporaryDirectory(prefix="rs-package-", dir=DIST) as folder:
        stage = Path(folder)
        zip_stage, vsix_stage = stage / archive.name, stage / vsix.name
        with ZipFile(zip_stage, "w", compression=ZIP_DEFLATED, compresslevel=9) as z:
            for path in sorted(scope):
                if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                    raise SystemExit(f"Refusing unsafe path: {path.name}")
                name = path.relative_to(ROOT).as_posix()
                zi = ZipInfo(f"rs-script-{version}/{name}", (2026, 1, 1, 0, 0, 0))
                zi.create_system = 3
                zi.external_attr = 0o100644 << 16
                z.writestr(zi, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
        subprocess.run([sys.executable, str(ROOT / "vscode/scripts/package_vsix.py"),
                        "--root", str(ROOT), "--out", str(vsix_stage)], check=True)
        lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
                 for path in (zip_stage, vsix_stage)]
        checksums = stage / "SHA256SUMS.txt"
        checksums.write_bytes(("\n".join(lines) + "\n").encode("ascii"))
        zip_stage.replace(archive)
        vsix_stage.replace(vsix)
        checksums.replace(DIST / checksums.name)
    print("\n".join(lines))

if __name__ == "__main__":
    main()
