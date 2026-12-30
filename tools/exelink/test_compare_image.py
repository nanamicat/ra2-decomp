#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""compare_image: bytes by origin."""

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_image  # noqa: E402
import retail_cd  # noqa: E402

from test_retail_cd import native_debug_image
from test_verify_vtable import pe_image


class SectionComparison(unittest.TestCase):
    def test_native_debug_reports_raw_differences_and_rejects_every_other_change(self):
        image = bytearray(native_debug_image(0x2000))
        original = bytearray(image[:0x2000])
        struct.pack_into("<I", original, 0x98 + 96 + 6 * 8 + 4, 28)
        original[0x1008:0x105c] = retail_cd.debug_descriptors()
        retail = compare_image.hybrid.Retail.__new__(compare_image.hybrid.Retail)
        retail.pe = original
        retail.by_name = {".rdata": (0x401000, 0x1000, 0x1000, 0x1000)}
        retail.sections = [(".rdata", *retail.by_name[".rdata"])]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, GAMEMD_BINARY="ref"), \
                patch.object(compare_image.hybrid, "Retail", return_value=retail):
            binary = Path(tmp) / "native.exe"
            report = Path(tmp) / "sections.json"
            binary.with_name("placement.json").write_text('{"pieces": []}')
            args = [str(binary), "--json", str(report)]
            binary.write_bytes(image)
            self.assertEqual(compare_image.main(args), 1)
            args.append("--native-debug")
            for pos in (None, 0x1007, 0x105c, 0x1fff):
                changed = image.copy()
                if pos is not None:
                    changed[pos] ^= 1
                binary.write_bytes(changed)
                self.assertEqual(compare_image.main(args), int(pos is not None))
                result = json.loads(report.read_text())
                self.assertFalse(result["identical"])
                self.assertIsNone(result["origins"])
                debug = result["native_debug"]
                self.assertEqual(debug["sections_match_except_debug"], pos is None)
                self.assertEqual(debug["diff_bytes_outside_debug"], int(pos is not None))
                self.assertEqual(debug["diff_bytes"] + int(pos is not None), result["sections"][".rdata"]["diff_bytes"])
            for pos in (0x1008, 0x1008 + 28 + 24, 0x2000):
                changed = image.copy()
                changed[pos] ^= 1
                binary.write_bytes(changed)
                self.assertEqual(compare_image.main(args), 1)
                self.assertIn("invalid native debug", json.loads(report.read_text())["error"])
            original[0x105b] ^= 1
            binary.write_bytes(image)
            self.assertEqual(compare_image.main(args), 1)
            self.assertIn("unexpected stripped debug", json.loads(report.read_text())["error"])

    def test_reports_incomplete_or_misplaced_image_and_refreshes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "linked.exe"
            report = Path(tmp) / "report.json"
            original = pe_image()
            retail = SimpleNamespace(pe=original, by_name={".rdata": (0x401000, 8, 0x200, 8)},
                                     fill=lambda va, size: original[0x200:0x200 + size])
            missing = bytearray(original)
            struct.pack_into("<H", missing, 0x86, 0)
            moved = bytearray(original)
            struct.pack_into("<I", moved, 0x178 + 12, 0x2000)
            short = bytearray(original)
            struct.pack_into("<I", short, 0x178 + 16, 4)
            empty = bytearray(original)
            struct.pack_into("<I", empty, 0x178 + 8, 0)
            (binary.parent / "placement.json").write_text('{"pieces": []}')
            with patch.object(compare_image.hybrid, "Retail", return_value=retail), patch.dict(os.environ, GAMEMD_BINARY="ref"):
                for data, expected in [(original, 0), (original[:-1], 1), (missing, 1), (moved, 1), (short, 1), (empty, 1)]:
                    with self.subTest(size=len(data), expected=expected):
                        binary.write_bytes(data)
                        self.assertEqual(compare_image.main([str(binary), "--json", str(report)]), expected)
                        self.assertEqual(json.loads(report.read_text())["identical"], expected == 0)

    def test_loader_fields_checked_independently_of_section_bytes(self):
        good = bytearray(pe_image())
        opt = 0x98
        struct.pack_into("<I", good, opt + 92, 16)
        for index in (1, 2, 12):
            struct.pack_into("<II", good, opt + 96 + 8 * index, 0x1000, 8)
        retail = SimpleNamespace(pe=good, by_name={".rdata": (0x401000, 8, 0x200, 8)},
                                 fill=lambda va, size: good[0x200:0x200 + size])
        for off, fmt, value, message in (
                (opt + 16, "I", 0x1234, "entry point"), (opt + 68, "H", 3, "subsystem"),
                (0x84, "H", 0x8664, "machine"), (0x178 + 36, "I", 0xe0000040, "permissions"),
                (opt + 56, "I", 0x1000, "image size"),
                (opt + 136, "I", 0x1000, "base relocation directory"),
                (opt + 168, "I", 0x1000, "TLS directory"),
                (opt + 176, "I", 0x1000, "load configuration directory"),
                (opt + 200, "I", 0x1000, "delay import directory"),
                (opt + 104, "I", 0, "import directory"), (opt + 116, "I", 0, "resource directory"),
                (opt + 192, "I", 0, "import address table"), (opt + 92, "I", 12, "import address table"),
                (opt + 92, "I", 17, "exceeds optional header")):
            with self.subTest(field=message, offset=off):
                image = bytearray(good)
                struct.pack_into("<" + fmt, image, off, value)
                with self.assertRaisesRegex(compare_image.VerifyError, message):
                    compare_image.compare(image, retail)
        linked = bytearray(good)
        struct.pack_into("<I", linked, 0x88, 12345)  # independent link timestamp
        self.assertEqual(compare_image.compare(linked, retail)[".rdata"]["diff_bytes"], 0)

    def test_implicit_zero_tail_matches_explicit_zeroes(self):
        image = bytearray(pe_image(targets=(123, 0)))
        struct.pack_into("<I", image, 0x178 + 16, 4)
        retail = SimpleNamespace(pe=image, by_name={".rdata": (0x401000, 8, 0x200, 8)},
                                 fill=lambda va, size: image[0x200:0x200 + size])
        self.assertEqual(compare_image.compare(image, retail)[".rdata"]["diff_bytes"], 0)


class OriginCounts(unittest.TestCase):
    def test_pieces_count_by_origin_and_unclaimed_file_and_virtual_bytes_are_distinct(self):
        sections = [(".text", 0x1000, 0x100, bytes(0x100)), (".data", 0x2000, 0x80, bytes(0x40))]
        pieces = [[".text", 0x1000, 0x20, "project", "a"], [".text", 0x1040, 0x10, "library", "b"],
                  [".data", 0x2030, 0x20, "project", "c"]]
        c = compare_image.origin_counts(sections, pieces)
        self.assertEqual(c[".text"], {"vsize": 0x100, "file": 0x100, "project": 0x20, "library": 0x10, "retail": 0xD0})
        # The definition straddles the file boundary, 16 bytes on each side.
        self.assertEqual(c[".data"]["project"], 0x20)
        self.assertEqual(c[".data"]["retail"], 0x30)
        self.assertEqual(c[".data"]["zero_fill"], 0x30)

    def test_a_piece_outside_the_section_is_clipped(self):
        c = compare_image.origin_counts([(".text", 0x1000, 0x10, bytes(0x10))], [[".text", 0x1008, 0x100, "project", "a"]])
        self.assertEqual(c[".text"]["project"], 8)


if __name__ == "__main__":
    unittest.main()
