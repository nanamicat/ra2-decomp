# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path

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
