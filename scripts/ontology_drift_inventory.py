#!/usr/bin/env python3
"""fd-open-data ontology drift inventory (read-only).

Reconciles the closed vocabulary (fd-open-data-protocol) against what the 167
industry sources (fd-industry-data/spiders/*/manifest.yaml) actually declare:

  * entity_type usage vs the closed entity_types vocabulary
  * concept codes used vs the concept families
  * relation_types declared-but-unused (relationship declarations in sources)

Outputs a JSON + markdown diff. Read-only; changes nothing. This is P1.1 of
change reconcile-fd-open-data-ontology: the ground truth the drift rulings and
additive vocabulary growth are derived from.

Lives in the vocabulary repo so CI can run it; reads the sibling
fd-industry-data manifests by default.

Usage:
    python3 scripts/ontology_drift_inventory.py [--spiders-dir DIR] [--out DIR]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # fd-open-data-protocol repo
PROTO = ROOT / "fd_open_data_protocol" / "vocabulary"
SPIDERS = ROOT.parent / "fd-industry-data" / "spiders"


def _ids(path: Path) -> list[str]:
    """Entry ids from a vocabulary YAML (lightweight, no pyyaml dependency)."""
    out: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*-\s+id:\s*(\S+)", line)
        if m:
            out.append(m.group(1).strip('"\''))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spiders-dir", default=str(SPIDERS),
                    help="dir of <src>/manifest.yaml (default: ../fd-industry-data/spiders)")
    ap.add_argument("--vocab-dir", default=str(PROTO), help="vocabulary YAML dir")
    ap.add_argument("--out", default=str(ROOT / "drift-out"))
    args = ap.parse_args(argv)

    proto = Path(args.vocab_dir)
    spiders = Path(args.spiders_dir)
    entity_types = set(_ids(proto / "entity_types.yaml"))
    relation_types = set(_ids(proto / "relation_types.yaml"))
    families = set(_ids(proto / "concepts.yaml"))

    manifests = sorted(glob.glob(str(spiders / "*" / "manifest.yaml")))
    et_use: Counter = Counter()
    et_sources: defaultdict = defaultdict(set)
    concept_use: Counter = Counter()
    concept_sources: defaultdict = defaultdict(set)
    rel_blocks = 0

    for f in manifests:
        t = Path(f).read_text(encoding="utf-8")
        src = Path(f).parent.name
        for et in re.findall(r"entity_type:\s*([a-z_]+)", t):
            et_use[et] += 1
            et_sources[et].add(src)
        for c in re.findall(r"concept:\s*([A-Za-z0-9_.]+)", t):
            concept_use[c] += 1
            concept_sources[c].add(src)
        if re.search(r"^entity_definitions:|^relationships:|^\s+relations:", t, re.M):
            rel_blocks += 1

    used_et = set(et_use)
    used_concepts = set(concept_use)
    et_drift = sorted(used_et - entity_types)
    et_unused = sorted(entity_types - used_et)
    concept_drift = sorted(used_concepts - families)
    concept_unused = sorted(families - used_concepts)

    report = {
        "generated_from": {"manifests": len(manifests), "protocol_vocab": str(proto)},
        "declared": {
            "entity_types": len(entity_types),
            "relation_types": len(relation_types),
            "concept_families": len(families),
        },
        "used": {
            "entity_types": len(used_et),
            "concepts": len(used_concepts),
        },
        "entity_type_drift": [{"type": e, "uses": et_use[e], "sources": sorted(et_sources[e])} for e in et_drift],
        "entity_type_unused": et_unused,
        "concept_drift": [{"code": c, "uses": concept_use[c], "sources": sorted(concept_sources[c])} for c in concept_drift],
        "concept_unused_families": concept_unused,
        "relation_types_declared": sorted(relation_types),
        "sources_declaring_relationships": rel_blocks,
        "summary": {
            "entity_type_outside_vocab": len(et_drift),
            "entity_type_never_used": len(et_unused),
            "concepts_outside_families": len(concept_drift),
            "families_never_used": len(concept_unused),
            "sources_with_relationships": rel_blocks,
        },
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "drift.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    md = [
        "# fd-open-data ontology drift inventory",
        "",
        f"_manifests={len(manifests)} · declared entity_types={len(entity_types)} relation_types={len(relation_types)} concept_families={len(families)}_",
        "",
        "## Summary",
        f"- entity_type outside vocab: **{len(et_drift)}** (used types {len(used_et)})",
        f"- entity_type never used: {len(et_unused)}",
        f"- concepts outside families: **{len(concept_drift)}** (used concepts {len(used_concepts)})",
        f"- families never used: {len(concept_unused)}",
        f"- sources declaring relationships: **{rel_blocks}**",
        "",
        "## entity_type drift (used but not in closed vocab)",
        "",
        "| type | #uses | #sources |",
        "|---|---|---|",
    ]
    for e in sorted(et_drift, key=lambda x: -et_use[x]):
        md.append(f"| {e} | {et_use[e]} | {len(et_sources[e])} |")
    md += ["", "## concepts used but not a family (top 30 by uses)", "", "| code | #uses |", "|---|---|"]
    for c in sorted(concept_drift, key=lambda x: -concept_use[x])[:30]:
        md.append(f"| {c} | {concept_use[c]} |")
    if len(concept_drift) > 30:
        md.append(f"| … +{len(concept_drift)-30} more | |")
    md += ["", "## families declared but never used", ", ".join(concept_unused) or "(none)", "",
           "## relation_types declared but no source declares relationships", ", ".join(sorted(relation_types))]
    (out / "drift.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(json.dumps(report["summary"], ensure_ascii=False))
    print("wrote", out / "drift.json", "and", out / "drift.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
