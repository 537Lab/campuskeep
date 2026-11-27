"""Offline icon packaging checks; no compiler, native launch or scheduled install."""
import plistlib
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build_native
import install


class AppIconTests(unittest.TestCase):
    def test_favicon_is_the_same_valid_vector_design(self):
        source = ROOT / "macos/Assets/CampusKeep.svg"
        self.assertEqual(source.read_bytes(), (ROOT / "src/web/favicon.svg").read_bytes())
        svg = ET.fromstring(source.read_bytes())
        self.assertEqual(svg.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertEqual(svg.attrib["viewBox"], "0 0 1024 1024")
        self.assertIsNone(svg.find("{http://www.w3.org/2000/svg}image"))

    def test_icns_has_valid_chunk_boundaries_and_retina_representations(self):
        data = (ROOT / "macos/Assets/CampusKeep.icns").read_bytes()
        self.assertEqual(data[:4], b"icns")
        self.assertEqual(struct.unpack(">I", data[4:8])[0], len(data))
        position, tags = 8, set()
        while position < len(data):
            self.assertGreaterEqual(len(data) - position, 8)
            tag, size = data[position:position + 4], struct.unpack(">I", data[position + 4:position + 8])[0]
            self.assertGreaterEqual(size, 8)
            self.assertLessEqual(position + size, len(data))
            tags.add(tag)
            position += size
        self.assertEqual(position, len(data))
        self.assertTrue({b"ic07", b"ic08", b"ic09", b"ic10"}.issubset(tags))

    def compiler_and_signer(self, seen):
        def run(command, **kwargs):
            if command[:2] == ["xcrun", "swiftc"]:
                Path(command[command.index("-o") + 1]).write_bytes(b"isolated synthetic executable")
            elif command[0] == "/usr/bin/codesign":
                bundle = Path(command[-1])
                metadata = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
                self.assertEqual(metadata["CFBundleIconFile"], "CampusKeep.icns")
                self.assertEqual((bundle / "Contents/Resources/CampusKeep.icns").read_bytes(),
                                 (ROOT / "macos/Assets/CampusKeep.icns").read_bytes())
                seen.append(command)
            else:
                self.fail("Unexpected subprocess: " + str(command))
        return run

    def test_build_copies_the_declared_icon_before_signing_and_into_output(self):
        with tempfile.TemporaryDirectory(prefix="campuskeep-icon-test-") as temporary:
            output, seen = Path(temporary) / "CampusKeep.app", []
            with patch.object(build_native.sys, "platform", "darwin"), \
                    patch.object(build_native.subprocess, "run", side_effect=self.compiler_and_signer(seen)):
                self.assertEqual(build_native.build(output), output)
            self.assertEqual(len(seen), 2)
            self.assertIn("--sign", seen[0])
            self.assertIn("--verify", seen[1])
            self.assertEqual((output / "Contents/Resources/CampusKeep.icns").read_bytes(),
                             (ROOT / "macos/Assets/CampusKeep.icns").read_bytes())

    def test_failed_output_copy_restores_existing_bundle(self):
        with tempfile.TemporaryDirectory(prefix="campuskeep-icon-test-") as temporary:
            output, seen = Path(temporary) / "CampusKeep.app", []
            output.mkdir()
            (output / "previous.txt").write_text("previous bundle")
            def failed_copy(source, target):
                Path(target).mkdir()
                (Path(target) / "partial.txt").write_text("partial new bundle")
                raise OSError("synthetic output failure")
            with patch.object(build_native.sys, "platform", "darwin"), \
                    patch.object(build_native.subprocess, "run", side_effect=self.compiler_and_signer(seen)), \
                    patch.object(build_native.shutil, "copytree", side_effect=failed_copy):
                with self.assertRaisesRegex(OSError, "synthetic output failure"):
                    build_native.build(output)
            self.assertEqual((output / "previous.txt").read_text(), "previous bundle")
            self.assertFalse((output / "partial.txt").exists())
            self.assertFalse(output.with_name(output.name + ".previous").exists())

    def test_source_installer_preserves_both_favicon_formats(self):
        with tempfile.TemporaryDirectory(prefix="campuskeep-icon-install-test-") as temporary:
            base = Path(temporary) / "application"
            with patch.object(install, "user_home", return_value=Path(temporary) / "synthetic-home"), \
                    patch.object(install.subprocess, "run", side_effect=AssertionError("No service calls allowed")):
                install.install(base, "https://canvas.example.edu", register_jobs=False)
            for name in ("favicon.svg", "favicon.png"):
                self.assertEqual((base / "app/web" / name).read_bytes(), (ROOT / "src/web" / name).read_bytes())
            self.assertFalse((Path(temporary) / "synthetic-home").exists())


if __name__ == "__main__":
    unittest.main()
