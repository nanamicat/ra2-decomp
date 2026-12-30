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
from exebuild import build_of  # noqa: E402

DXGUID_SHA256 = "92944ec5d1d68779f907d9c95557a2e70d01bb32220c79aefb8b780174ebd492"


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


def verify(jobs):
    if build_of((paths.ROOT / "orig/gamemd.exe").read_bytes()) != "steam":
        raise ValueError("expected the Steam build in orig/gamemd.exe")
    sdk = paths.dxguid_override()
    if not sdk or hashlib.sha256(sdk.read_bytes()).hexdigest() != DXGUID_SHA256:
        raise ValueError("set RA2_DXGUID_LIB to DirectX Foundations 6.1 LIB/DXGUID.LIB")
    env = dict(os.environ, GAMEMD_BINARY=str(paths.RETAIL), RA2_DXGUID_LIB=str(sdk))

    def run(tool, *args):
        subprocess.run([sys.executable, HERE / tool, *args], cwd=paths.ROOT, env=env, check=True)

    # Select the exact same profile as build.py, even in a checkout with other builds.
    objdir, _ = build.grouped_profile(None, build.sources(), retail_text=True)
    out = paths.WORK / "steam"
    placement = out / "placement.json"
    run("build.py", "--retail-text", "--jobs", str(jobs))
    run("prepare.py", "--objdir", objdir)
    run("native_placement.py", "--objdir", objdir, "--out", placement)
    run("link_diag.py", "--strict", "--retail-link", "--opt", "NOREF",
        "--placement", placement, "--objdir", objdir, "--out", out)
    run("compare_image.py", out / "strict.exe", "--native-debug", "--json", out / "sections.json")
    check_layout(json.loads((out / "report.json").read_text(encoding="utf-8")))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        verify(args.jobs)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"verify_steam: {exc}\n")
    print("Steam layout verified. Mapped sections match outside the validated LINK debug directory.")


if __name__ == "__main__":
    main()
