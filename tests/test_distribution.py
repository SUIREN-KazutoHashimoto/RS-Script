"""Smoke tests through the public entry point and the bundled VS Code compiler."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]

def cli(script, *args):
    return subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True,
                          encoding="utf-8", timeout=10, check=False)

class DistributionTests(unittest.TestCase):
    def test_source_and_bytecode(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = ROOT / "examples" / "counter.rss"
            compiled = Path(tmp) / "counter.rsbc"
            check = cli(ROOT / "rs.py", "check", source, "--json")
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertEqual(json.loads(check.stdout), {"diagnostics": []})
            build = cli(ROOT / "rs.py", "compile", source, "-o", compiled)
            self.assertEqual(build.returncode, 0, build.stderr)
            for target in (source, compiled):
                run = cli(ROOT / "rs.py", "run", target)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout.strip(), "42")

    def test_compiler_from_unpacked_vsix_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="rs space ") as tmp:
            staging = Path(tmp)
            archive = staging / "sample.vsix"
            result = cli(ROOT / "vscode" / "scripts" / "package_vsix.py",
                         "--root", ROOT, "--out", archive)
            self.assertEqual(result.returncode, 0, result.stderr)
            with ZipFile(archive) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertTrue({"[Content_Types].xml", "extension.vsixmanifest",
                                 "extension/package.json", "extension/rs.py"} <= set(bundle.namelist()))
                bundle.extractall(staging)
            run = cli(staging / "extension" / "rs.py", "run", ROOT / "examples" / "counter.rss")
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.strip(), "42")
