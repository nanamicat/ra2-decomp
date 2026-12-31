# SPDX-License-Identifier: MIT
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_steam  # noqa: E402


def measured_link():
    return {
        "unresolved_total": 0, "duplicate_definitions": 0,
        "layout": {"exact": 5, "functions": 5},
        "data_layout": {
            "project_data_without_original_address": {},
            "sections": {name: {"start": [va, va], "known": 2, "exact": 2}
                         for name, va in ((".rdata", 0x402000), (".data", 0x403000), (".bss", 0x403100))},
            "file_backed_gaps": {name: {"bytes": 16, "unexplained_bytes": 0} for name in (".rdata", ".data")},
            "zero_fill_without_source": {".rdata": 0, ".data": 3},
            "bss_storage": {"input_alignment_bytes": 3, "unexplained_bytes": 0},
            "vtable_targets": {"matching": 2, "slots": 2},
            "initialisers": {"original_slots": 2, "exact_slot": 2, "linked_slots": 2},
            "imports": {"slot_exact": 2, "functions": 2},
            "import_thunks": {"exact": 2, "known": 2},
        },
    }


class SteamArtworkTests(unittest.TestCase):
    def test_unknown_artwork_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "gamemd.exe"
            image.write_bytes(b"unknown build")
            with self.assertRaisesRegex(ValueError, "cd-artwork"):
                verify_steam.cd_reference(image)

    def test_only_patched_cd_supplies_comparison_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "gamemd.exe"
            image.write_bytes(b"CD")
            digest = hashlib.sha256(b"CD").hexdigest()
            with patch.object(verify_steam, "CD_1000_SHA256", digest):
                self.assertIsNone(verify_steam.cd_reference(image))
            with patch.object(verify_steam.retail_cd, "RETAIL_SHA256", digest):
                self.assertEqual(verify_steam.cd_reference(image), b"CD")

    def test_steam_checks_still_run_before_the_optional_cd_link(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            artwork = work / "disc/gamemd.exe"
            for name in ("steam", "steam-cd"):
                (work / name).mkdir()
                (work / name / "report.json").write_text(json.dumps(measured_link()))
            (work / "steam-cd/gamemd-cd-1001.exe").write_bytes(b"patched")
            for image, reference in ((None, None), (artwork, None), (artwork, b"patched")):
                with self.subTest(image=image, reference=reference):
                    run = Mock()
                    verify_steam.verify_links(run, work / "obj", work, image, reference)
                    commands = [call.args for call in run.call_args_list]
                    expected = ["native_placement.py", "link_diag.py", "compare_image.py"]
                    if image:
                        expected.extend(["link_diag.py", "retail_cd.py"])
                    expected.append("verify_link_relocations.py")
                    self.assertEqual([cmd[0] for cmd in commands], expected)
                    self.assertEqual(commands[-1][1:], ("--objdir", work / "obj", "--link", work / "steam",
                                                       "--placement", work / "steam/placement.json"))
                    self.assertNotIn("--artwork-from", commands[1])
                    if image:
                        steam, cd, finish = commands[1], commands[3], commands[4]
                        self.assertEqual(steam[:steam.index("--out")], cd[:cd.index("--out")])
                        self.assertEqual(cd[-2:], ("--artwork-from", artwork))
                        self.assertEqual(finish[1:3], ("--native", work / "steam-cd/strict.exe"))
                        self.assertEqual(finish[3:], ("--compare", artwork) if reference else ())
            with self.assertRaisesRegex(ValueError, "differs"):
                verify_steam.verify_links(Mock(), work / "obj", work, artwork, b"different")
            report = dict(measured_link(), unresolved_total=1)
            (work / "steam-cd/report.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "unresolved"):
                verify_steam.verify_links(Mock(), work / "obj", work, artwork, None)


class SteamLayoutTests(unittest.TestCase):
    def test_explained_gaps_are_allowed(self):
        verify_steam.check_layout(measured_link())

    def test_missing_measurements_or_unknown_storage_fail(self):
        report = measured_link()
        data = report["data_layout"]
        for row, field, bad in (
                (report, "data_layout", None),
                (report, "unresolved_total", 1),
                (report, "duplicate_definitions", 1),
                (report["layout"], "exact", 4),
                (data, "project_data_without_original_address", {".rdata": 1}),
                (data["sections"][".rdata"], "exact", 1),
                (data["sections"][".data"], "start", [0x403000, 0x404000]),
                (data["sections"][".bss"], "known", 0),
                (data["file_backed_gaps"][".data"], "unexplained_bytes", 1),
                (data["file_backed_gaps"][".rdata"], "unexplained_bytes", 1),
                (data["zero_fill_without_source"], ".rdata", 1),
                (data["bss_storage"], "unexplained_bytes", 3),
                (data["vtable_targets"], "matching", 1),
                (data["initialisers"], "linked_slots", 3),
                (data["initialisers"], "exact_slot", 1),
                (data["imports"], "slot_exact", 1),
                (data["import_thunks"], "exact", 1)):
            with self.subTest(field=field):
                original = row[field]
                row[field] = bad
                with self.assertRaises(ValueError):
                    verify_steam.check_layout(report)
                row[field] = original


if __name__ == "__main__":
    unittest.main()
