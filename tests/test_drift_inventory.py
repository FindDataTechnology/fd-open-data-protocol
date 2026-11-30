"""Pure test for scripts/ontology_drift_inventory.py on fixture dirs (no DB)."""

import importlib.util
import json
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ontology_drift_inventory.py"


def _load():
    spec = importlib.util.spec_from_file_location("drift_inventory", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_drift_both_directions_and_null(tmp_path):
    vocab = tmp_path / "vocab"
    vocab.mkdir()
    (vocab / "entity_types.yaml").write_text(
        "entity_types:\n  - id: organization\n  - id: person\n", encoding="utf-8")
    (vocab / "relation_types.yaml").write_text(
        "relation_types:\n  - id: owns\n", encoding="utf-8")
    (vocab / "concepts.yaml").write_text(
        "families:\n  - id: wage\n", encoding="utf-8")

    spiders = tmp_path / "spiders"
    (spiders / "src_a").mkdir(parents=True)
    (spiders / "src_a" / "manifest.yaml").write_text(
        "entity_type: organization\nentity_type: ghost\nconcept: wage.monthly\n"
        "relationships: []\n", encoding="utf-8")
    (spiders / "src_b").mkdir()
    (spiders / "src_b" / "manifest.yaml").write_text(
        "entity_type: person\nconcept: ghost.code\n", encoding="utf-8")

    out = tmp_path / "out"
    mod = _load()
    rc = mod.main(["--spiders-dir", str(spiders), "--vocab-dir", str(vocab), "--out", str(out)])
    assert rc == 0

    rep = json.loads((out / "drift.json").read_text(encoding="utf-8"))
    s = rep["summary"]
    assert s["entity_type_outside_vocab"] == 1        # ghost
    assert [d["type"] for d in rep["entity_type_drift"]] == ["ghost"]
    assert s["entity_type_never_used"] == 0           # organization/person both used
    assert [d["code"] for d in rep["concept_drift"]] == ["ghost.code", "wage.monthly"]
    assert s["concepts_outside_families"] == 2   # exact-id match: point codes are outside
    # null relation declarations handled: only src_a declares a block
    assert s["sources_with_relationships"] == 1
