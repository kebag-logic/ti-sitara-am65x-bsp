#!/usr/bin/env python3
"""Compare link sites and anchors of two token-stream gate versions (OLD_TOOLS, NEW_TOOLS) on DOCS_ROOT.

Usage: venv-python -B compare_sites_r5.py OLD_TOOLS NEW_TOOLS DOCS_ROOT
Prints each version's site count, the multiset difference of (document, line, target, problem), and anchor
differences. Both versions take (tokens, references), the API since the CommonMark parser was adopted.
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


def sites(tools):
    links, common = load(tools)
    found, anchors = collections.Counter(), {}
    for path in common.documents(root):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        for site in links.link_sites(*common.parse(text)):
            found[(rel,) + tuple(site)] += 1
        anchors[rel] = links.anchors(text)
    return found, anchors


old, old_anchors = sites(old_tools)
new, new_anchors = sites(new_tools)
print(f"old sites: {sum(old.values())}; new sites: {sum(new.values())}")
print("only old:", sorted((old - new).items()))
print("only new:", sorted((new - old).items()))
print("anchor differences:", {k: (sorted(old_anchors[k] - new_anchors[k]), sorted(new_anchors[k] - old_anchors[k]))
                              for k in old_anchors if old_anchors[k] != new_anchors.get(k)})
