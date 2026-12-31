# SPDX-License-Identifier: MIT
"""A native-link relocation audit with synthetic PE, map, object and placement files."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from test_verify_relocations import coff_obj, pe_image, DATA_VA, TEXT_VA
from test_verify_steam import measured_link
import verify_link_relocations as audit
from verify_relocations import VerifyError


def map_row(name, target=DATA_VA):
    return f" 0002:00000000       {name}   {target:08x}   x.obj\n"


class BindingTests(unittest.TestCase):
    def test_only_unique_publics_supplement_the_verifier(self):
        names = ("named", "named", "ambiguous", "??_C@_literal", "__real@x", "_$E10", "$L5", "__except_list")
        text = "".join(map_row(name) for name in names)
        text += map_row("ambiguous", DATA_VA + 4) + " Static symbols\n" + map_row("hidden")
        self.assertEqual(audit.public_addresses(text), {"named": DATA_VA})

    def test_multiple_providers_with_the_same_basename_cannot_supply_private_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / directory / "x.obj" for directory in ("a", "b")]
            for path in paths:
                path.parent.mkdir()
                path.write_bytes(coff_obj(bytes(4), [], [{"name": "private", "section": 2, "value": 0}]))
            placement = {"symbols": [[".data", DATA_VA, 4, "private", "global", "x.obj"]]}
            self.assertEqual(audit.local_addresses(placement, paths), {})
            self.assertEqual(audit.local_addresses(placement, paths[:1]), {("x.obj", "private"): DATA_VA})
            placement["symbols"].append([".data", DATA_VA + 4, 4, "private", "global", "x.obj"])
            self.assertEqual(audit.local_addresses(placement, paths[:1]), {})

    def test_baseline_compares_the_original_addend_and_target(self):
        row = dict(kind="REL32", offset=3, addend=-4, target=0x401234)
        site = audit.reference_site(TEXT_VA, row)
        self.assertEqual(site, "00401000 3/14/-4/401238")
        baseline = dict(version=1, exe=hashlib.sha256(b"exe").hexdigest(), sites=[site])
        audit.check_baseline({site}, baseline, b"exe")
        with self.assertRaisesRegex(VerifyError, "incompatible"):
            audit.check_baseline({site}, baseline, b"other")
        for other in ([], [site, site], [site.replace("-4", "0")], [site, "other"]):
            with self.subTest(other=other), self.assertRaisesRegex(VerifyError, "differs"):
                audit.check_baseline({site}, dict(baseline, sites=other), b"exe")


class FullAuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = p = Path(temp.name)
        image = pe_image(struct.pack("<Ii", DATA_VA, DATA_VA + 4 - TEXT_VA - 8))
        (p / "game.exe").write_bytes(image)
        (p / "a.obj").write_bytes(coff_obj(bytes(4), [(0, "public", 6)], [
            {"name": "_a", "section": 1, "value": 0}, {"name": "public", "section": 0, "value": 0}]))
        (p / "b.obj").write_bytes(coff_obj(bytes(4), [(0, "private", 0x14)], [
            {"name": "_b", "section": 1, "value": 0}, {"name": "private", "section": 2, "value": 4, "storage": 3}]))
        (p / "strict.map").write_text(map_row("public"))
        self.write("placement", {"symbols": [[".data", DATA_VA + 4, 4, "private", "global", "b.obj"]]})
        self.write("objects.json", dict(success=True, reconstructed_exports={"b.asm": ["_b"]},
                                       objects=[dict(source="src/a.cpp", object="a.obj"),
                                                dict(source="src/ra2asm/b.asm", object="b.obj")]))
        self.rows = [dict(tu="src/a.cpp", addr=hex(TEXT_VA), sym="_a", len="4", status="matched", pct=100),
                     dict(tu="src/ra2asm/b.asm", addr=hex(TEXT_VA + 4), sym="_b", len="4", status="matched")]
        self.write("manifest", self.rows)
        self.write("bindings", {})
        self.write("totals", {"_meta": {"sha256": hashlib.sha256(image).hexdigest()}})
        report = measured_link()
        report["layout"] = {"functions": 2, "exact": 2}
        self.write("report.json", report)
        mock = patch.multiple(audit.paths, MANIFEST=p / "manifest", BINDINGS=p / "bindings",
                              TOTALS=p / "totals", RETAIL=p / "game.exe")
        mock.start()
        self.addCleanup(mock.stop)

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data))

    def check(self):
        return audit.audit(self.root, self.root, self.root / "placement")

    def test_counts_both_kinds_without_promoting_reconstructions(self):
        self.assertEqual(self.check(), {"matched": {"functions": 1, "fields": 1},
                                        "reconstructed": {"functions": 1, "fields": 1}})
        self.rows[1]["pct"] = 100
        self.write("manifest", self.rows)
        with self.assertRaisesRegex(VerifyError, "manifest status"):
            self.check()

    def test_missing_or_duplicate_manifest_entries_fail(self):
        for rows in (self.rows[:1], [self.rows[0]] * 2):
            self.write("manifest", rows)
            with self.assertRaisesRegex(VerifyError, "exactly once"):
                self.check()

    def test_no_binding_from_an_unrelated_object(self):
        self.write("placement", {"symbols": [[".data", DATA_VA + 4, 4, "private", "global", "a.obj"]]})
        with self.assertRaisesRegex(VerifyError, "_b: target private"):
            self.check()

    def test_moved_target_and_conflicting_explicit_binding_both_fail(self):
        (self.root / "strict.map").write_text(map_row("public", DATA_VA + 8))
        with self.assertRaisesRegex(VerifyError, "public resolves to"):
            self.check()
        (self.root / "strict.map").write_text(map_row("public"))
        self.write("bindings", {"public": DATA_VA + 4})
        with self.assertRaisesRegex(VerifyError, "public resolves to"):
            self.check()


if __name__ == "__main__":
    unittest.main()
