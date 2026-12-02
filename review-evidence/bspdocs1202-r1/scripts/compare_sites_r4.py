#!/usr/bin/env python3
"""Compare link sites and anchors of the round 3 gate (OLD_TOOLS) and the round 4 gate (NEW_TOOLS) on DOCS_ROOT.

Usage: venv-python -B compare_sites_r4.py OLD_TOOLS NEW_TOOLS DOCS_ROOT
Prints per-parser site counts, the multiset difference of (document, target), and anchor-set differences.
"""
import collections, importlib, sys
from pathlib import Path

old_tools, new_tools, root = (Path(a).resolve() for a in sys.argv[1:4])

def load(tools):
    for name in ("doc_common", "check_doc_links"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(tools))
    try:
        return importlib.import_module("check_doc_links"), importlib.import_module("doc_common")
    finally:
        sys.path.remove(str(tools))

def sites(tools, new):
    links, common = load(tools)
    out, anchors = collections.Counter(), {}
    for path in common.documents(root):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        found = links.link_sites(*common.parse(text)) if new else links.link_sites(text)
        for _, target, problem in found:
            target = target if target is not None else problem
            out[(rel, "mailto:<redacted>" if target.startswith("mailto:") else target)] += 1
        anchors[rel] = links.anchors(text)
    return out, anchors

old, old_anchors = sites(old_tools, False)
new, new_anchors = sites(new_tools, True)
print(f"old sites: {sum(old.values())}; new sites: {sum(new.values())}")
print("only old:", sorted((old - new).items()))
print("only new:", sorted((new - old).items()))
diff = {k: (sorted(old_anchors[k] - new_anchors[k]), sorted(new_anchors[k] - old_anchors[k]))
        for k in old_anchors if old_anchors[k] != new_anchors[k]}
print("anchor differences (only old, only new):", diff)
