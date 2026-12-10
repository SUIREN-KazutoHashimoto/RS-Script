#!/usr/bin/env python3
"""Create the relocatable RS Script extension VSIX without npm or network access."""

import argparse
import json
from pathlib import Path, PurePosixPath
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_STORED, ZipFile, ZipInfo

VSX_NS = "http://schemas.microsoft.com/developer/vsx-schema/2011"
OPC_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
EXTENSION_FILES = (
    "README.md",
    "package.json",
    "extension.js",
    "language-configuration.json",
    "syntaxes/rs.tmLanguage.json",
)
MIME_TYPES = {
    ".js": "application/javascript",
    ".json": "application/json",
    ".md": "text/markdown",
    ".py": "text/x-python",
    ".vsixmanifest": "text/xml",
}


def xml(element):
    return tostring(element, encoding="utf-8", xml_declaration=True)


def manifest(package):
    package_manifest = Element("PackageManifest", {"Version": "2.0.0", "xmlns": VSX_NS})
    metadata = SubElement(package_manifest, "Metadata")
    SubElement(
        metadata,
        "Identity",
        Id=package["name"],
        Version=package["version"],
        Publisher=package["publisher"],
        Language="en-US",
    )
    SubElement(metadata, "DisplayName").text = package["displayName"]
    SubElement(metadata, "Description").text = package["description"]
    SubElement(metadata, "Tags").text = "rs-script,language"
    SubElement(metadata, "Categories").text = ",".join(package["categories"])
    SubElement(metadata, "GalleryFlags").text = "Public"
    properties = SubElement(metadata, "Properties")
    for key, value in (
        ("Engine", package["engines"]["vscode"]),
        ("ExtensionKind", ",".join(package["extensionKind"])),
        ("PreRelease", "true"),
    ):
        SubElement(properties, "Property", Id="Microsoft.VisualStudio.Code." + key, Value=value)
    installation = SubElement(package_manifest, "Installation")
    SubElement(installation, "InstallationTarget", Id="Microsoft.VisualStudio.Code")
    SubElement(package_manifest, "Dependencies")
    assets = SubElement(package_manifest, "Assets")
    for kind, asset in (
        ("Microsoft.VisualStudio.Code.Manifest", "extension/package.json"),
        ("Microsoft.VisualStudio.Services.Content.Details", "extension/README.md"),
    ):
        SubElement(assets, "Asset", Type=kind, Path=asset, Addressable="true")
    return xml(package_manifest)


def content_types(files):
    types = Element("Types", xmlns=OPC_NS)
    for suffix in sorted({PurePosixPath(file).suffix for file in files}):
        SubElement(types, "Default", Extension=suffix, ContentType=MIME_TYPES[suffix])
    return xml(types)


def source_bytes(root, relative):
    source = root
    for component in PurePosixPath(relative).parts:
        source = source / component
        if source.is_symlink():
            raise ValueError(f"Cannot package a symlink: {relative}")
    if not source.is_file() or not source.resolve().is_relative_to(root):
        raise ValueError(f"Expected regular project file: {relative}")
    return source.read_bytes()


def collect(root):
    files = {
        "extension/" + name: source_bytes(root, "vscode/" + name)
        for name in EXTENSION_FILES
    }
    files["extension/rs.py"] = source_bytes(root, "rs.py")
    core = root / "rs_core"
    if core.is_symlink():
        raise ValueError("Cannot package a symlink: rs_core")
    if core.is_dir():
        for source in sorted(core.rglob("*.py")):
            name = source.relative_to(root).as_posix()
            if any(part.startswith(".") or part == "__pycache__" for part in PurePosixPath(name).parts):
                continue
            files["extension/" + name] = source_bytes(root, name)
    package = json.loads(files["extension/package.json"])
    files["extension.vsixmanifest"] = manifest(package)
    files["[Content_Types].xml"] = content_types(files)
    return files


def package_extension(root, output):
    files = collect(root.resolve(strict=True))
    if output.suffix.lower() != ".vsix":
        raise ValueError("Output must be a .vsix file")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", compression=ZIP_STORED) as archive:
        for filename, data in sorted(files.items()):
            entry = ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", required=True, type=Path, help="Repository root containing rs.py and vscode/")
    cli.add_argument("--out", required=True, type=Path, help="Path of a new VSIX file")
    args = cli.parse_args()
    try:
        package_extension(args.root, args.out)
    except (OSError, ValueError) as error:
        cli.exit(1, f"{error}\n")
    print(args.out)


if __name__ == "__main__":
    main()
