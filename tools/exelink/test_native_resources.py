# SPDX-License-Identifier: MIT
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
import unittest

import coffgen
import hybrid
import implib
import link_diag
import native_resources as native
import paths
import rsrc_pack
from coff import CoffObject
from verify_vtable import VerifyError


class NativeResourceTests(unittest.TestCase):
    def test_ordinal_layout_requires_sorted_dword_packed_payloads(self):
        a, b = (4, 1, 1033), (5, 1, 1033)
        self.assertTrue(native.ordinal_layout({b: (104, 9), a: (100, 3)}))
        for invalid in [{}, {b: (100, 3), a: (104, 9)}, {a: (100, 3), b: (108, 9)}, {a: (101, 3)}]:
            self.assertFalse(native.ordinal_layout(invalid))

    @staticmethod
    def cvtres(*, kind=implib.DIR32NB, addend=0, padding=b"\0", size=3):
        directory = struct.pack("<8I", addend, size, 0, 0, 0, 6, 0, 0)
        relocs = [(16, "$R000000", implib.DIR32NB), (0, "$R000008", kind)]
        data = b"second" + padding * 2 + b"one" + b"\0" * 5
        return hybrid.write_object([(".rsrc$01", hybrid.DATA_FLAGS, directory, len(directory), relocs),
                                    (".rsrc$02", hybrid.DATA_FLAGS, data, len(data))],
                                   {"$R000000": (2, 0), "$R000008": (2, 8)})

    def test_ordinal_object_keeps_the_resource_rvas_relocatable(self):
        source = self.cvtres()
        packed = native.ordinal_object(source)
        self.assertEqual(coffgen.section_alignment(packed, 2), 4)
        obj = CoffObject(packed)
        directory, data = obj.sections
        self.assertEqual(directory, CoffObject(source).sections[0])
        self.assertEqual(data.data, b"one\0second")
        self.assertEqual({r.offset: obj.by_index[r.symbol].value for r in directory.relocs}, {0: 0, 16: 4})

    def test_ordinal_object_rejects_unexpected_relocations_lengths_and_alignment(self):
        for case in (dict(kind=coffgen.REL_DIR32), dict(addend=1), dict(size=9), dict(padding=b"x")):
            with self.subTest(case=case), self.assertRaises(VerifyError):
                native.ordinal_object(self.cvtres(**case))

    def test_cd_record_order_keeps_compiled_headers_and_resource_languages(self):
        header = struct.pack("<IIHHHH16x", 0, 32, 65535, 0, 65535, 0)
        keys = [(16, 1, 1033), (3, 1, 1033), (14, 20, 1033),
                (5, 24, 1033), (5, 24, 1031), (4, 1, 1033), (1, 1, 1033), (12, 99, 1033)]
        records = {k: native.artwork_record(k, bytes([i]) * (i + 1)) for i, k in enumerate(keys)}
        changed = bytearray(records[keys[3]])
        struct.pack_into("<H", changed, 20, 0x30)
        records[keys[3]] = bytes(changed)
        templates = header + b"".join(records[k] for k in keys if k[0] in (16, 5, 4))
        art = {k: bytes([i]) * (i + 1) for i, k in enumerate(keys) if k[0] in (1, 3, 12, 14)}
        self.assertEqual(native.merge_resources(templates, art), header + b"".join(records.values()))
        for invalid in (templates[:-1], templates + records[keys[3]], templates[32:]):
            with self.assertRaises(VerifyError):
                native.merge_resources(invalid, art)

    @unittest.skipUnless(shutil.which("wine") and (paths.BIN / "RC.EXE").is_file()
                         and (paths.ROOT / "orig/gamemd.exe").is_file(), "requires VC6, Wine and game artwork")
    def test_linker_relocates_every_resource(self):
        for retail_order in (False, True):
            with self.subTest(retail_order=retail_order):
                self.check_resource_bases(retail_order)

    def check_resource_bases(self, retail_order):
        reference = paths.ROOT / "orig/gamemd.exe"
        raw, base = native.resource_section(reference)
        expected = rsrc_pack.leaves(raw, base)
        _, env = link_diag.toolenv()
        bases = set()
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            obj = native.build(reference, work, retail_order=retail_order)
            for alignment in (4096, 65536):
                image = work / f"resources-{alignment}.dll"
                subprocess.run(["wine", str(paths.BIN / "LINK.EXE"), "/DLL", "/NOENTRY", "/FIXED",
                                "/NOLOGO", "/MACHINE:IX86", f"/ALIGN:{alignment}",
                                "/OUT:" + link_diag.wine_path(image), link_diag.wine_path(obj)],
                               cwd=work, env=env, check=True, capture_output=True)
                section, rva = native.resource_section(image)
                bases.add(rva)
                actual = rsrc_pack.leaves(section, rva)
                self.assertEqual(actual.keys(), expected.keys())
                if retail_order and native.ordinal_layout(expected):
                    self.assertEqual(actual, expected)
                for key, (start, length) in actual.items():
                    off, size = expected[key]
                    self.assertEqual(section[start:start+length], raw[off:off+size], key)
        self.assertEqual(len(bases), 2)
