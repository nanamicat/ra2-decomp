#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the native retail profile and verify layout and mapped bytes with a Steam input."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import build  # noqa: E402
import paths  # noqa: E402
import retail_cd  # noqa: E402
from exebuild import build_of  # noqa: E402

DXGUID_SHA256 = "92944ec5d1d68779f907d9c95557a2e70d01bb32220c79aefb8b780174ebd492"
# English YR1 INSTALL/GAMEMD.EXE. Its icon and cursor images survived the 1.001 patch.
CD_1000_SHA256 = "3c27d0a397939dc3f4be5ada526129923fbcf38bc20f43b4be1107da959c23a5"


def check_layout(report):
    """Reject missing placements even if LINK happened to emit the right bytes."""
    def exact(label, row, actual, expected):
        if not row[expected] or row[actual] != row[expected]:
            raise ValueError(f"{label}: {row[actual]} of {row[expected]}")

    if report["unresolved_total"] or report["duplicate_definitions"]:
        raise ValueError("unresolved or duplicate symbols")
    exact("function addresses", report["layout"], "exact", "functions")
    data = report.get("data_layout")
    if not data:
        raise ValueError("no data placement measurement")
    if data["project_data_without_original_address"]:
        raise ValueError("unbound project data")
    for name in (".rdata", ".data", ".bss"):
        section = data["sections"][name]
        original, linked = section["start"]
        if not original or original != linked:
            raise ValueError(f"{name} moved")
        exact(name, section, "exact", "known")
    for name in (".rdata", ".data"):
        if data["file_backed_gaps"][name]["unexplained_bytes"]:
            raise ValueError(f"unexplained file bytes in {name}")
    if data["zero_fill_without_source"][".rdata"] or data["bss_storage"]["unexplained_bytes"]:
        raise ValueError("unexplained virtual storage")
    exact("vtable targets", data["vtable_targets"], "matching", "slots")
    exact("initialiser positions", data["initialisers"], "exact_slot", "original_slots")
    exact("initialiser count", data["initialisers"], "linked_slots", "original_slots")
    exact("import slots", data["imports"], "slot_exact", "functions")
    exact("import thunks", data["import_thunks"], "exact", "known")


def cd_reference(artwork):
    """Only a patched CD can be used as the whole-file comparison reference."""
    data = artwork.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest == retail_cd.RETAIL_SHA256:
        return data
    if digest == CD_1000_SHA256:
        return None
    raise ValueError("expected the English CD 1.000 or retail 1.001 gamemd.exe for --cd-artwork")


def verify(jobs, cd_artwork=None):
    if build_of((paths.ROOT / "orig/gamemd.exe").read_bytes()) != "steam":
        raise ValueError("expected the Steam build in orig/gamemd.exe")
    sdk = paths.dxguid_override()
    if not sdk or hashlib.sha256(sdk.read_bytes()).hexdigest() != DXGUID_SHA256:
        raise ValueError("set RA2_DXGUID_LIB to DirectX Foundations 6.1 LIB/DXGUID.LIB")
    reference = None
    if cd_artwork is not None:
        cd_artwork = cd_artwork.resolve()
        reference = cd_reference(cd_artwork)
    env = dict(os.environ, GAMEMD_BINARY=str(paths.RETAIL), RA2_DXGUID_LIB=str(sdk))

    def run(tool, *args):
        subprocess.run([sys.executable, HERE / tool, *args], cwd=paths.ROOT, env=env, check=True)

    # Select the exact same profile as build.py, even in a checkout with other builds.
    objdir, _ = build.grouped_profile(None, build.sources(), retail_text=True)
    run("build.py", "--retail-text", "--jobs", str(jobs))
    run("prepare.py", "--objdir", objdir)
    verify_links(run, objdir, paths.WORK, cd_artwork, reference)


def verify_links(run, objdir, work, cd_artwork, reference):
    """Build both links from the same objects and placement evidence."""
    out = work / "steam"
    placement = out / "placement.json"
    run("native_placement.py", "--objdir", objdir, "--out", placement)
    link_args = ("--strict", "--retail-link", "--opt", "NOREF",
                 "--placement", placement, "--objdir", objdir)
    run("link_diag.py", *link_args, "--out", out)
    run("compare_image.py", out / "strict.exe", "--native-debug", "--json", out / "sections.json")
    check_layout(json.loads((out / "report.json").read_text(encoding="utf-8")))

    if cd_artwork is not None:
        cd = work / "steam-cd"
        run("link_diag.py", *link_args, "--out", cd, "--artwork-from", cd_artwork)
        check_layout(json.loads((cd / "report.json").read_text(encoding="utf-8")))
        compare = ("--compare", cd_artwork) if reference is not None else ()
        run("retail_cd.py", "--native", cd / "strict.exe", *compare)
        if reference is not None and (cd / "gamemd-cd-1001.exe").read_bytes() != reference:
            raise ValueError("CD 1.001 output differs from the supplied executable")
    run("verify_link_relocations.py", "--objdir", objdir, "--link", out, "--placement", placement)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--cd-artwork", type=Path, metavar="GAMEMD.EXE",
                        help="also verify the CD 1.001 SHA-256 using icon and cursor data from CD 1.000 or 1.001")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        verify(args.jobs, args.cd_artwork)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"verify_steam: {exc}\n")
    print("Steam layout verified. Mapped sections match outside the validated LINK debug directory.")
    if args.cd_artwork is not None:
        print("Exact CD 1.001 image verified with the same Steam object set.")


if __name__ == "__main__":
    main()
