# SPDX-License-Identifier: MIT
"""Stage intermediate COFF images and track the project inputs selected for LINK."""

from collections import Counter


class ProjectInputs:
    """Track paths as passes replace objects, including in-memory intermediates.

    A directory listing can miss objects superseded by a later pass and include
    stale outputs from an earlier link. Only paths in the pipeline count.
    """

    def __init__(self, objdir, out, objects):
        self.objdir, self.out = objdir, out
        self.initial = Counter(objects)
        self.previous = self.initial
        self.passes = {}

    def label(self, path):
        if path.is_relative_to(self.objdir):
            return "obj/" + path.relative_to(self.objdir).as_posix()
        return "out/" + path.relative_to(self.out).as_posix()

    def record(self, name, objects):
        current = Counter(objects)
        self.passes[name] = {
            "removed": sorted(self.label(p) for p in (self.previous - current).elements()),
            "added": sorted(self.label(p) for p in (current - self.previous).elements()),
        }
        self.previous = current

    def report(self, objects, *, order_only):
        selected = Counter(objects)
        if order_only and self.initial != selected:
            raise ValueError("--order-only must preserve every indexed project object")
        return {"indexed": self.initial.total(), "direct": (self.initial & selected).total(),
                "linked": selected.total(), "order_only": order_only, "passes": self.passes}


def read_object(path, pending):
    if pending is not None and path in pending:
        return pending[path]
    return path.read_bytes()


def stage_object(path, data, pending):
    """Standalone passes write immediately. A batch only writes selected paths at the end."""
    if pending is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        pending[path] = data


def materialize(objects, pending):
    for path in objects:
        if path in pending:
            stage_object(path, pending.pop(path), None)
