# SPDX-License-Identifier: MIT
"""Test interleaving a single MASM contribution with native grouped code."""

import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coff import CoffObject
from coffgen import (ALIGN, CLASS_STATIC, DT_FUNCTION, ObjectWriter, REL_DIR32, REL_REL32, SCN_LNK_COMDAT,
                     SCN_CNT_INITIALIZED_DATA, SCN_MEM_READ, SCN_MEM_WRITE, read_symbols)
from place_reconstructed import Object, insert_between_comdats, insert_routine, place


def grouped_code(first=b"\xc3", *, comdat=False, lines=False):
    writer = ObjectWriter()
    code = first.ljust(16, b"\xcc") + b"\xe8\0\0\0\0\xc3"
    writer.add_code_comdat(["_first", "_after"], len(code), fill=code, relocs=[(17, "_asm", REL_REL32)])
    obj = bytearray(writer.build())
    symbol_offset = struct.unpack_from("<I", obj, 8)[0]
    after = next(r[0] for r in read_symbols(obj) if r[1] == "_after")
    struct.pack_into("<I", obj, symbol_offset + 18 * after + 8, 16)
    if not comdat:
        flags = struct.unpack_from("<I", obj, 56)[0]
        struct.pack_into("<I", obj, 56, flags & ~SCN_LNK_COMDAT)
        obj[symbol_offset + 32] = 0
    if lines:
        # A line symbol record, then one source line at _after's code offset.
        line_table = struct.pack("<IHIH", after, 0, 16, 9)
        auxiliary = struct.pack("<IIIIH", 0, 6, symbol_offset, 0, 0)
        obj[symbol_offset + after * 18 + 17] = 1
        at = symbol_offset + (after + 1) * 18
        obj[at:at] = auxiliary
        obj[symbol_offset:symbol_offset] = line_table
        struct.pack_into("<I", obj, 8, symbol_offset + len(line_table))
        struct.pack_into("<I", obj, 12, 6)
        struct.pack_into("<I", obj, 48, symbol_offset)
        struct.pack_into("<H", obj, 54, 2)
        # The trailing reference's symbol index moves when the auxiliary is added.
        reloc_pointer = struct.unpack_from("<I", obj, 44)[0]
        index = struct.unpack_from("<I", obj, reloc_pointer + 4)[0]
        struct.pack_into("<I", obj, reloc_pointer + 4, index + 1)
        struct.pack_into("<H", obj, symbol_offset + len(line_table) + 18 + 6, 2)
    return bytes(obj)


def assembly(*, writable=False, pointer=False):
    writer = ObjectWriter()
    code = b"\xa1\0\0\0\0\xe8\0\0\0\0\xc3"
    writer.add_code_comdat(["_asm"], len(code), align=4, fill=code,
                          relocs=[(1, "_private_data", REL_DIR32), (6, "_long_external_name", REL_REL32)])
    section = ".data" if writable else ".rdata"
    flags = SCN_CNT_INITIALIZED_DATA | SCN_MEM_READ | ALIGN[4]
    if writable:
        flags |= SCN_MEM_WRITE
    payload = bytes(4) if pointer else b"DATA"
    fixups = [(0, "_long_external_name", REL_DIR32)] if pointer else ()
    writer.sections.append((section, flags, payload, ["_private_data"], False, fixups))
    output = bytearray(writer.build())
    symbol_offset = struct.unpack_from("<I", output, 8)[0]
    data = next(x for x in read_symbols(output) if x[1] == "_private_data")
    struct.pack_into("<HB", output, symbol_offset + 18 * data[0] + 14, 0, CLASS_STATIC)
    return bytes(output)


class PlaceReconstructedTests(unittest.TestCase):
    def comdat_fixture(self, *, code=b"\x33\xc0\xc3", fill=b"\x90", defined=False, extra=False):
        writer = ObjectWriter()
        writer.add_code_comdat(["_first"], 16, fill=0x90)
        if extra:
            writer.add_code_comdat(["_other"], 16)
        writer.add_code_comdat(["_after"], 16)
        writer.sections.append((".debug$F", SCN_LNK_COMDAT | SCN_CNT_INITIALIZED_DATA | ALIGN[4],
                                b"frame", [], True, ()))
        writer.sections.append((".rdata", SCN_CNT_INITIALIZED_DATA | SCN_MEM_READ | ALIGN[4],
                                bytes(4), ["_vtable"], False, [(0, "_asm", REL_DIR32)]))
        if defined:
            writer.add_code_comdat(["_asm"], 16, fill=0x90)
        cpp = Object(writer.build())
        debug = cpp.section_definition(cpp.coff.sections[2 + extra])
        struct.pack_into("<HB", cpp.records[debug.index + 1], 12, 2 + extra, 5)
        struct.pack_into("<H", cpp.records[cpp.externals["_asm"].index], 14, DT_FUNCTION)
        asm = ObjectWriter()
        asm.add_code_comdat(["_asm"], 16, fill=code.ljust(16, fill))
        rows = [{"symbol": s, "address": va, "size": n} for s, va, n in (
            ("_first", 0x1000, 13), ("_asm", 0x1010, len(code)), ("_after", 0x1020, 15))]
        return cpp.build(), asm.build(), *rows

    def test_inserts_whole_assembly_section_and_retains_both_cpp_bodies_and_frame(self):
        fixture = self.comdat_fixture()
        original = Object(fixture[0])
        expected = b"\x33\xc0\xc3".ljust(16, b"\x90")

        def read_retail(address, extent):
            self.assertEqual((address, extent), (0x1010, 16))
            return expected

        result = Object(insert_between_comdats(*fixture, read_retail))
        self.assertEqual(result.data, [original.data[0], expected, *original.data[1:]])
        self.assertFalse(result.coff.sections[1].flags & SCN_LNK_COMDAT)
        self.assertEqual(result.externals["_asm"].index, original.externals["_asm"].index)
        self.assertEqual(result.externals["_asm"].section, 2)
        self.assertEqual(result.externals["_after"].section, 3)
        self.assertEqual(result.relocations[-1], original.relocations[-1])
        debug = result.section_definition(result.coff.sections[3])
        self.assertEqual(struct.unpack_from("<HB", result.records[debug.index + 1], 12), (3, 5))

    def test_does_not_replace_cpp_definition_or_guess_a_comdat_gap(self):
        for options in ({"defined": True}, {"extra": True}, {"fill": b"\xcc"}):
            with self.subTest(options=options):
                fixture = self.comdat_fixture(**options)
                body = Object(fixture[1]).data[0]
                self.assertIsNone(insert_between_comdats(*fixture, lambda *_: body))
        self.assertIsNone(insert_between_comdats(*self.comdat_fixture(), lambda *_: bytes(16)))


    def test_code_symbols_and_both_kinds_of_relocations_follow_the_move(self):
        source, donor = grouped_code(), assembly()
        result = CoffObject(insert_routine(source, donor, "_first", "_asm", "_after"))
        original_code = CoffObject(source).sections[0].data
        donor_code = CoffObject(donor).sections[0].data
        sections = result.sections
        self.assertEqual(sections[0].data, original_code[:16] + donor_code.ljust(16, b"\xcc") + original_code[16:])
        self.assertEqual(sections[1].data, b"DATA")
        symbols = {s.name: (s.section, s.value) for s in result.symbols}
        self.assertEqual(symbols["_first"], (1, 0))
        self.assertEqual(symbols["_asm"], (1, 16))
        self.assertEqual(symbols["_after"], (1, 32))
        self.assertEqual(symbols["_private_data"], (2, 0))
        self.assertEqual([(r.offset, result.by_index[r.symbol].name, r.type) for r in sections[0].relocs],
                         [(17, "_private_data", REL_DIR32), (22, "_long_external_name", REL_REL32),
                          (33, "_asm", REL_REL32)])

    def test_carries_private_masm_writable_data(self):
        result = CoffObject(insert_routine(grouped_code(), assembly(writable=True), "_first", "_asm", "_after"))
        data = result.sections[1]
        self.assertEqual((data.name, data.data), (".data", b"DATA"))
        self.assertTrue(data.flags & SCN_MEM_WRITE)
        private = result.by_index[result.sections[0].relocs[0].symbol]
        self.assertEqual((private.name, private.section, private.value), ("_private_data", 2, 0))

    def test_rejects_private_writable_data_with_an_internal_fixup(self):
        with self.assertRaisesRegex(ValueError, "unsupported reconstruction relocation target _private_data"):
            insert_routine(grouped_code(), assembly(writable=True, pointer=True), "_first", "_asm", "_after")

    def test_updates_line_addresses_and_function_auxiliary_file_pointer(self):
        combined = insert_routine(grouped_code(lines=True), assembly(), "_first", "_asm", "_after")
        line_location = struct.unpack_from("<I", combined, 48)[0]
        after = next(r[0] for r in read_symbols(combined) if r[1] == "_after")
        symbol_offset = struct.unpack_from("<I", combined, 8)[0]
        self.assertEqual(struct.unpack_from("<IHIH", combined, line_location), (after, 0, 32, 9))
        self.assertEqual(struct.unpack_from("<I", combined, symbol_offset + 18 * (after + 1) + 8)[0],
                         line_location)

    def test_leaves_comdat_code_to_the_linker(self):
        self.assertIsNone(insert_routine(grouped_code(comdat=True), assembly(), "_first", "_asm", "_after"))

    def test_rejects_an_unrelocated_branch_over_the_inserted_range(self):
        with self.assertRaisesRegex(ValueError, "unrelocated branch crosses"):
            insert_routine(grouped_code(first=b"\xeb\x0e"), assembly(), "_first", "_asm", "_after")

    def test_selects_neighbours_from_manifest_and_stages_without_modifying_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            objdir = root / "obj"
            cpp = objdir / "src/shape.obj"
            donor = objdir / "src/ra2asm/shape.obj"
            donor.parent.mkdir(parents=True)
            original, assembled = grouped_code(), assembly()
            cpp.write_bytes(original)
            donor.write_bytes(assembled)
            rows = [{"address": 0x1000, "source": "src/shape.cpp", "symbol": "_first"},
                    {"address": 0x1010, "source": "src/ra2asm/shape.asm", "symbol": "_asm"},
                    {"address": 0x1020, "source": "src/shape.cpp", "symbol": "_after"}]
            out = root / "link"
            staged = place([cpp, donor], objdir, out, list(reversed(rows)))
            self.assertEqual(staged, [out / "reconstructed/src/shape.obj"])
            self.assertEqual(cpp.read_bytes(), original)
            self.assertEqual(donor.read_bytes(), assembled)
            rows.append({"address": 0x1030, "source": rows[1]["source"], "symbol": "_other"})
            self.assertEqual(place([cpp, donor], objdir, out, rows), [cpp, donor])
