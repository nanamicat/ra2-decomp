# SPDX-License-Identifier: MIT
"""Compile the resource templates and the player's artwork into a relocatable VC6 object."""
import csv
import struct
import subprocess
import tempfile
from pathlib import Path

import pefile

import coffgen
import implib
import paths
from verify_vtable import VerifyError


def resource_section(image):
    try:
        executable = pefile.PE(str(image), fast_load=True)
    except pefile.PEFormatError as exc:
        raise VerifyError(f"{image.name} is not a PE executable") from exc
    with executable as pe:
        for section in pe.sections:
            if section.Name.rstrip(b"\0") == b".rsrc":
                return section.get_data(), section.VirtualAddress
    raise VerifyError(f"{image.name} has no resource section")


def template_records(compiled):
    # RC.EXE starts a .res stream with an empty ordinal record. Preserve the
    # flags, language and record alignment of every compiled template.
    header = struct.pack("<IIHHHH16x", 0, 32, 0xffff, 0, 0xffff, 0)
    if not compiled.startswith(header):
        raise VerifyError("expected a Win32 .res header")
    pos = len(header)
    while pos < len(compiled):
        if len(compiled) - pos < 32:
            raise VerifyError("truncated resource record")
        size, head, ordinal_type, kind, ordinal_name, name = struct.unpack_from("<II4H", compiled, pos)
        end = (pos + head + size + 3) & ~3
        if head != 32 or ordinal_type != 0xffff or ordinal_name != 0xffff or end > len(compiled):
            raise VerifyError("invalid ordinal resource record")
        language = struct.unpack_from("<H", compiled, pos + 22)[0]
        yield (kind, name, language), compiled[pos:end]
        pos = end


def artwork_record(key, data):
    kind, name, language = key
    # Ordinal resource header, followed by its DWORD-aligned payload.
    return (struct.pack("<II4HIHHII", len(data), 32, 0xffff, kind, 0xffff, name,
                        0, 0x1030, language, 0, 0) + data + bytes(-len(data) % 4))


def merge_resources(compiled, artwork):
    import rsrc_pack

    version, templates = [], []
    seen = set(artwork)
    for key, record in template_records(compiled):
        if key[0] not in rsrc_pack.TEMPLATES or key in seen:
            raise VerifyError(f"unexpected or duplicate template {key}")
        seen.add(key)
        (version if key[0] == 16 else templates).append(record)
    icons = [artwork_record(k, v) for k, v in artwork.items() if k[0] in (3, 14)]
    cursors = [artwork_record(k, v) for k, v in artwork.items() if k[0] in (1, 12)]
    return compiled[:32] + b"".join(version + icons + templates + cursors)


def ordinal_layout(slots):
    """The digital release packs payloads in directory order on DWORD boundaries."""
    cursor = None
    for key in sorted(slots):
        offset, size = slots[key]
        if offset % 4 or (cursor is not None and offset != cursor):
            return False
        cursor = (offset + size + 3) & ~3
    return bool(slots)


def ordinal_object(raw):
    """Repack CVTRES's payload contribution, keeping all its DIR32NB relocations.

    The directory already lists type, ID and language in ascending order. Walk
    its data entries in that order and change only the payload labels and their
    alignment. The linker still supplies the RVA of every resource.
    """
    from coff import CoffObject

    obj = CoffObject(raw)
    try:
        directory, = (s for s in obj.sections if s.name == ".rsrc$01")
        data, = (s for s in obj.sections if s.name == ".rsrc$02")
    except ValueError as exc:
        raise VerifyError("expected two CVTRES resource contributions") from exc
    relocs = sorted(directory.relocs, key=lambda r: r.offset)
    first = len(directory.data) - 16 * len(relocs)
    if (not relocs or first < 0 or data.relocs or len(data.data) > 0x1000000
            or [r.offset for r in relocs] != list(range(first, len(directory.data), 16))):
        raise VerifyError("unexpected CVTRES data directory")
    result = bytearray(raw)
    symptr, = struct.unpack_from("<I", raw, 8)
    packed = bytearray()
    spans = []
    seen = set()
    for reloc in relocs:
        target = obj.by_index.get(reloc.symbol)
        addend, size = struct.unpack_from("<II", directory.data, reloc.offset)
        if (reloc.type != implib.DIR32NB or addend or not target or target.section != data.number
                or target.storage != coffgen.CLASS_STATIC or target.index in seen
                or target.name != f"$R{target.value:06X}" or target.value + size > len(data.data)):
            raise VerifyError("unexpected CVTRES payload reference")
        seen.add(target.index)
        spans.append((target.value, target.value + size))
        packed.extend(bytes(-len(packed) % 4))
        struct.pack_into("<8sI", result, symptr + 18 * target.index,
                         f"$R{len(packed):06X}".encode("ascii"), len(packed))
        packed.extend(data.data[target.value:target.value + size])
    if any(s.section == data.number and s.index not in seen and s.name != data.name for s in obj.symbols):
        raise VerifyError("unaccounted CVTRES payload symbol")
    cursor = 0
    for start, end in sorted(spans):
        if start != ((cursor + 7) & ~7) or any(data.data[cursor:start]):
            raise VerifyError("unexpected CVTRES payload alignment")
        cursor = end
    if len(data.data) != ((cursor + 7) & ~7) or any(data.data[cursor:]):
        raise VerifyError("unexpected CVTRES payload tail")
    offset, = struct.unpack_from("<I", raw, 20 + 40 * (data.number - 1) + 20)
    result[offset:offset + len(data.data)] = packed.ljust(len(data.data), b"\0")
    return coffgen.truncate_section(coffgen.set_alignment(result, data.number, 4), data.number, len(packed))


def build(image, out, *, retail_order=False):
    import link_diag
    import rsrc_pack

    raw, rva = resource_section(image)
    slots = rsrc_pack.leaves(raw, rva)
    rc = paths.ROOT / "src/resources/gamemd.rc"
    with rc.with_name("artwork_groups.csv").open(newline="") as manifest:
        groups = [(r["kind"], int(r["ordinal"]), int(r["language"])) for r in csv.DictReader(manifest)]
    assets = rsrc_pack.artwork(raw, slots, groups)
    if set(assets) != {k for k in slots if k[0] in (1, 3, 12, 14)}:
        raise VerifyError("unaccounted icon or cursor in artwork source")
    _, env = link_diag.toolenv()
    wp = link_diag.wine_path
    obj = out / "game_resources.obj"
    with tempfile.TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        env.update(TMP=wp(work), TEMP=wp(work))
        subprocess.run(["wine", str(paths.BIN / "RC.EXE"), "/i", wp(paths.VC6 / "INCLUDE"),
                        "/fotemplates.res", wp(rc)], cwd=work, env=env, check=True)
        compiled = (work / "templates.res").read_bytes()
        (work / "game.res").write_bytes(merge_resources(compiled, assets))
        subprocess.run(["wine", str(paths.BIN / "CVTRES.EXE"), "/NOLOGO", "/MACHINE:IX86",
                        "/READONLY", "/OUT:game.obj", "game.res"], cwd=work, env=env, check=True)
        (work / "game.obj").replace(obj)
    if retail_order and ordinal_layout(slots):
        obj.write_bytes(ordinal_object(obj.read_bytes()))
    return obj
