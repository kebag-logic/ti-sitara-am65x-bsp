"""Compare link sites and paragraph counts between the round 2 tools and the working-tree tools on the same guides.

Usage: python3 -B compare_sites.py OLD_TOOLS NEW_TOOLS REPO
"""
import importlib, sys
from pathlib import Path

def load(tools):
    for name in ("doc_common", "check_doc_links", "check_doc_style"):
        sys.modules.pop(name, None)
    sys.path.insert(0, tools)
    mods = [importlib.import_module(n) for n in ("doc_common", "check_doc_links", "check_doc_style")]
    sys.path.pop(0)
    return mods

repo = Path(sys.argv[3])
results = {}
for tag, tools in (("old", sys.argv[1]), ("new", sys.argv[2])):
    common, links, style = load(tools)
    sites, paras = {}, {}
    for path in common.documents(repo):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(repo).as_posix()
        sites[rel] = sorted((l, d or "", p or "") for l, d, p in links.link_sites(text))
        paras[rel] = [(l, style.words(b)) for l, b in style.blocks(text)]
        anchors = links.anchors(text)
        sites[rel + "#anchors"] = sorted(anchors)
    results[tag] = (sites, paras)

old_sites, old_paras = results["old"]
new_sites, new_paras = results["new"]
total_old = sum(len(v) for k, v in old_sites.items() if not k.endswith("#anchors"))
total_new = sum(len(v) for k, v in new_sites.items() if not k.endswith("#anchors"))
print(f"PARSER TOTAL link sites: old={total_old} new={total_new}")
for key in sorted(old_sites):
    if old_sites[key] != new_sites[key]:
        lost = set(old_sites[key]) - set(new_sites[key]); gained = set(new_sites[key]) - set(old_sites[key])
        print(f"DIFF {key}: lost={sorted(lost)} gained={sorted(gained)}")
pd = [k for k in old_paras if old_paras[k] != new_paras[k]]
print(f"paragraph segmentation differs in {len(pd)} documents")
for k in pd:
    o, n = old_paras[k], new_paras[k]
    print(f"  {k}: old max={max((c for _, c in o), default=0)} new max={max((c for _, c in n), default=0)} "
          f"old blocks={len(o)} new blocks={len(n)}")
    print("   only-old:", sorted(set(o) - set(n))[:8]); print("   only-new:", sorted(set(n) - set(o))[:8])
