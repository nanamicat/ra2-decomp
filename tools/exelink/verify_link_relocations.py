#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check every function's COFF relocations after a native link at the original addresses.

Use the objects from build.py, before the native passes. The link provides addresses
for public names and the placement inventory identifies object-local data. The
optional checkall baseline is compared only after all targets have been checked.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

import data_layout
import paths
import verify_relocations as vr
from verify_steam import check_layout


def public_addresses(text):
    """Use unambiguous LINK publics only. Local callbacks and pooled literals have their own rules."""
    public = text.partition("Static symbols")[0]
    found = defaultdict(set)
    for line in public.splitlines():
        match = data_layout.MAP_ROW.match(line)
        if not match or not int(match[1], 16):
            continue
        name = match[3]
        if name.startswith(("$", "_$E")) or name == "__except_list" or vr.LITERAL.fullmatch(name):
            continue
        found[name].add(int(match[4], 16))
    return {name: next(iter(values)) for name, values in found.items() if len(values) == 1}


def local_addresses(placement, objects):
    """Key private data by object and name, ruling out collisions between equal basenames."""
    found = defaultdict(set)
    for _, va, _, name, kind, owner in placement["symbols"]:
        if kind in ("string", "float", "import", "initialiser") or data_layout.archive_name(owner) != "project":
            continue
        found[data_layout.owner_name(owner), name].add(va)
    counts = Counter(path.name.lower() for path in objects)
    providers = defaultdict(set)
    for path in objects:
        owner = path.name.lower()
        if counts[owner] > 1:
            _, sections, symbols, _ = vr.parse_coff(path)
            for symbol in symbols.values():
                if symbol["section"] in sections:
                    providers[owner, symbol["name"]].add(path)
    return {key: next(iter(values)) for key, values in found.items()
            if len(values) == 1 and (counts[key[0]] == 1 or len(providers[key]) == 1)}


def supplement(known, path, parsed, public, local):
    """Fill gaps in the existing TU bindings, keeping private definitions local."""
    _, sections, symbols, _ = parsed
    for sym in symbols.values():
        name = sym["name"]
        if name in known:
            continue
        key = (path.name.lower(), name)
        if sym["section"] in sections and key in local:
            known[name] = {local[key]}
        elif sym["storage_class"] == vr.IMAGE_SYM_CLASS_EXTERNAL and name in public:
            known[name] = {public[name]}


def reference_site(address, row):
    """The checkall format records the target before the signed COFF addend."""
    kind = vr.REL32 if row["kind"] == "REL32" else vr.DIR32
    addend = row["addend"]
    target = (row["target"] - addend) & vr.U32
    return f"{address:08X} {row['offset']:X}/{kind:X}/{addend}/{target:X}"


def check_baseline(sites, baseline, original):
    if (baseline["version"] != 1 or baseline["exe"] != hashlib.sha256(original).hexdigest()
            or not isinstance(baseline["sites"], list)):
        raise vr.VerifyError("incompatible reference baseline")
    expected = set(baseline["sites"])
    if len(expected) != len(baseline["sites"]) or sites != expected:
        raise vr.VerifyError(f"reference baseline differs: {len(expected - sites)} missing, "
                             f"{len(sites - expected)} extra, {len(baseline['sites']) - len(expected)} duplicates")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(objdir, link, placement, baseline=None):
    report = read_json(link / "report.json")
    check_layout(report)
    index = read_json(objdir / "objects.json")
    objects = {row["source"]: objdir / row["object"] for row in index["objects"]}
    if not index["success"] or len(objects) != len(index["objects"]):
        raise vr.VerifyError("incomplete or duplicate object inventory")
    manifest = read_json(paths.MANIFEST)
    addresses = {int(row["addr"], 16) for row in manifest}
    if len(addresses) != len(manifest) or len(manifest) != report["layout"]["functions"]:
        raise vr.VerifyError("manifest does not cover the link exactly once")
    by_source = defaultdict(list)
    for row in manifest:
        by_source[row["tu"]].append(row)
    public = public_addresses((link / "strict.map").read_text(encoding="latin-1"))
    local = local_addresses(read_json(placement), objects.values())
    central = read_json(paths.BINDINGS)
    pe, _, sections = vr.load_pe(paths.RETAIL, read_json(paths.TOTALS)["_meta"]["sha256"])
    sites = set()
    counts = {group: dict(functions=0, fields=0) for group in ("matched", "reconstructed")}
    for tu, rows in by_source.items():
        path = objects[tu]
        parsed = vr.parse_coff(path)
        known = vr.bindings(manifest, source_tu=tu, central=central)
        supplement(known, path, parsed, public, local)
        reconstructed = index.get("reconstructed_exports", {}).get(tu.removeprefix("src/ra2asm/"), ())
        for row in rows:
            name, address = row["sym"], int(row["addr"], 16)
            assembly = name in reconstructed
            expected_pct = None if assembly else 100
            if row["status"] != "matched" or row.get("pct") != expected_pct:
                raise vr.VerifyError(f"{tu}: unexpected manifest status for {name}, rerun prepare.py")
            try:
                fields = vr.verify_span(parsed, name, address, int(row["len"], 16), pe, sections, known)
            except vr.VerifyError as exc:
                raise vr.VerifyError(f"{tu} {address:#010x} {name}: {exc}") from exc
            group = counts["reconstructed" if assembly else "matched"]
            group["functions"] += 1
            group["fields"] += len(fields)
            if baseline is not None:
                sites.update(reference_site(address, field) for field in fields)
    if baseline is not None:
        check_baseline(sites, read_json(baseline), (paths.ROOT / "orig/gamemd.exe").read_bytes())
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--objdir", required=True, type=Path, help="build.py object inventory directory")
    parser.add_argument("--link", required=True, type=Path, help="native link directory with strict.map and report.json")
    parser.add_argument("--placement", required=True, type=Path, help="native_placement.py output for these objects")
    parser.add_argument("--baseline", type=Path, help="also compare every site with a checkall.py reference baseline")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        counts = audit(args.objdir, args.link, args.placement, args.baseline)
    except (OSError, KeyError, ValueError, vr.VerifyError) as exc:
        parser.exit(1, f"verify_link_relocations: {exc}\n")
    if args.json:
        print(json.dumps(counts, indent=2))
    else:
        for group, result in counts.items():
            print(f"{result['functions']} {group} functions: {result['fields']} relocation fields verified")
        if args.baseline:
            print("All sites match the reference baseline.")


if __name__ == "__main__":
    main()
