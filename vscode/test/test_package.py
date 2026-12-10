from pathlib import Path
import importlib.util
import json
import shutil
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

EXT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_vsix", EXT / "scripts/package_vsix.py")
packer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packer)


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "repository"
        for filename in packer.EXTENSION_FILES:
            new = self.project / "vscode" / filename
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(EXT / filename, new)
        self.compiler = self.project / "rs.py"
        self.compiler.write_text("print('fixture')\n", encoding="utf8")

    def test_contains_relocatable_compiler_and_valid_manifest(self):
        core = self.project / "rs_core"
        core.mkdir()
        (core / "types.py").write_text("# compiler package module\n", encoding="utf8")
        (core / "scratch.txt").write_text("not an asset", encoding="utf8")
        out = self.root / "first.vsix"
        next_out = self.root / "another.vsix"
        packer.package_extension(self.project, out)
        packer.package_extension(self.project, next_out)
        self.assertEqual(out.read_bytes(), next_out.read_bytes())
        with ZipFile(out) as archive:
            files = set(archive.namelist())
            self.assertEqual(files, {"extension/" + x for x in packer.EXTENSION_FILES} | {
                "extension.vsixmanifest", "[Content_Types].xml",
                "extension/rs.py", "extension/rs_core/types.py"
            })
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("extension/rs.py"), self.compiler.read_bytes())
            manifest = ElementTree.fromstring(archive.read("extension.vsixmanifest"))
            ns = {"v": packer.VSX_NS}
            package = json.loads(archive.read("extension/package.json"))
            identity = manifest.find("v:Metadata/v:Identity", ns)
            self.assertEqual(identity.attrib["Id"], package["name"])
            self.assertEqual(identity.attrib["Version"], package["version"])
            properties = {p.attrib["Id"]: p.attrib["Value"] for p in manifest.findall("v:Metadata/v:Properties/v:Property", ns)}
            self.assertEqual(properties["Microsoft.VisualStudio.Code.PreRelease"], "true")
            for asset in manifest.findall("v:Assets/v:Asset", ns):
                self.assertIn(asset.attrib["Path"], files)
            ElementTree.fromstring(archive.read("[Content_Types].xml"))
        with self.assertRaises(FileExistsError):
            packer.package_extension(self.project, out)

    def test_requires_bundled_compiler(self):
        self.compiler.unlink()
        with self.assertRaisesRegex(ValueError, r"rs\.py"):
            packer.package_extension(self.project, self.root / "missing.vsix")

    def test_refuses_symlink_to_outside_source_tree(self):
        self.compiler.unlink()
        other = self.root / "outside"
        other.write_text("must not be read", encoding="utf8")
        try:
            self.compiler.symlink_to(other)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaisesRegex(ValueError, "symlink"):
            packer.package_extension(self.project, self.root / "bad.vsix")


if __name__ == "__main__":
    unittest.main()
