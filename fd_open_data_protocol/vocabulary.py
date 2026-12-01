"""Versioned semantic vocabulary: loader + structural validator.

The vocabulary is the publishable semantic core of the protocol — machine
readable YAML shipped in ``fd_open_data_protocol/vocabulary/`` covering entity
types, concept families, qualifiers, units, relation types and event types,
plus external crosswalk assertions under ``crosswalks/``.

Every entry carries a stable, versionless URI
(``https://schema.finddata.tech/<kind>/<Id>``). URIs are never reassigned and
entries are never deleted: retirement is a ``superseded_by`` pointer.

Usage::

    from fd_open_data_protocol.vocabulary import load_vocabulary

    vocab = load_vocabulary()                     # shipped files
    vocab = load_vocabulary("/path/to/vocabulary")  # explicit directory
    vocab.get("concept", "GDP").uri
    vocab.entity_type_ids()

``validate_vocabulary(dir)`` returns a list of human-readable problems instead
of raising, for CLI/reporting use.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

import yaml

SCHEMA_BASE_URI = "https://schema.finddata.tech"

# Registry kind -> shipped filename. The kind is also the URI path segment.
FILES: dict[str, str] = {
    "entity-type": "entity_types.yaml",
    "concept": "concepts.yaml",
    "qualifier": "qualifiers.yaml",
    "unit": "units.yaml",
    "relation-type": "relation_types.yaml",
    "event-type": "event_types.yaml",
}

# SKOS mapping properties: skos:exactMatch / closeMatch / broadMatch /
# narrowMatch / relatedMatch. Shared with consumers so crosswalk ingestion and
# recording agree on the allowed set.
RELATION_TYPES: tuple[str, ...] = ("exact", "close", "broader", "narrower", "related")

_REQUIRED_ENTRY_FIELDS = ("id", "label_en", "label_zh")
_ISO4217 = re.compile(r"^[A-Z]{3}$")


class VocabularyError(ValueError):
    """Raised when a vocabulary file set fails structural validation."""


def build_uri(kind: str, entry_id: str) -> str:
    """Return the stable URI for a vocabulary entry.

    The construction rule is owned by the shared ontology kernel: a second
    implementation is how two systems end up describing one concept with two
    URIs. The fallback is byte-identical and exists only so this library installs
    and runs where the workspace kernel is not present — it is not a second
    definition, and the additive-release tests pin the two to agree.
    """
    kernel_uri_for = _kernel_uri_for()
    if kernel_uri_for is not None:
        return kernel_uri_for(kind, entry_id)
    return f"{SCHEMA_BASE_URI}/{kind}/{entry_id}"


def _kernel_uri_for():
    """The kernel's ``uri_for`` when it is importable, else ``None``.

    The kernel is deliberately not a hard dependency: this library is installed
    by services that never touch the workspace, and adding an unresolvable
    dependency would break their installs (the same failure as adding a
    third-party dep to a sys.path-imported package).
    """
    try:
        from fd_ontology_kernel.vocab import uri_for
    except ModuleNotFoundError:
        return None
    return uri_for


def default_vocabulary_dir() -> Path:
    """The vocabulary directory shipped inside the installed package."""
    return Path(__file__).resolve().parent / "vocabulary"


@dataclass(frozen=True)
class VocabularyEntry:
    """One vocabulary entry, with its stable URI and kind-specific fields."""

    kind: str
    id: str
    label_en: str
    label_zh: str = ""
    description: Optional[str] = None
    superseded_by: Optional[str] = None
    fields: dict[str, Any] = field(default_factory=dict)

    @property
    def uri(self) -> str:
        return build_uri(self.kind, self.id)

    @property
    def deprecated(self) -> bool:
        return bool(self.superseded_by)

    def get(self, key: str, default: Any = None) -> Any:
        return self.fields.get(key, default)


@dataclass(frozen=True)
class SeededVariable:
    """A Variable identity a concept family declares as initial seed content."""

    family_id: str
    code: str
    entity_type: str
    measure: str
    unit: str
    frequency: str


@dataclass
class VocabularyRegistry:
    """A loaded vocabulary file set."""

    version: str
    entries: dict[str, list[VocabularyEntry]]
    mappings: list[dict[str, Any]]
    source_dir: Optional[Path] = None

    def kind(self, kind: str) -> list[VocabularyEntry]:
        """Entries of one kind (``concept``, ``unit``, ...)."""
        return list(self.entries.get(kind, []))

    def get(self, kind: str, entry_id: str) -> Optional[VocabularyEntry]:
        """One entry by id, or None."""
        for e in self.entries.get(kind, []):
            if e.id == entry_id:
                return e
        return None

    def ids(self, kind: str) -> list[str]:
        return [e.id for e in self.entries.get(kind, [])]

    def entity_type_ids(self) -> tuple[str, ...]:
        return tuple(self.ids("entity-type"))

    def concept_families(self) -> list[VocabularyEntry]:
        return self.kind("concept")

    def seeded_variables(self) -> list[SeededVariable]:
        """Every Variable identity declared under a family's ``variables:`` block."""
        out: list[SeededVariable] = []
        for e in self.kind("concept"):
            for v in e.get("variables") or []:
                out.append(SeededVariable(
                    family_id=e.id,
                    code=v.get("code", ""),
                    entity_type=v.get("entity_type", ""),
                    measure=v.get("measure") or "",
                    unit=v.get("unit") or "",
                    frequency=v.get("frequency") or "unknown",
                ))
        return out


# --- validation -------------------------------------------------------------

def _read_yaml(path: Path, errors: list[str]) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError) as e:  # noqa: BLE001 - surfaced verbatim
        errors.append(f"{path.name}: cannot read/parse: {e}")
        return None


def _validate_entries(filename: str, entries: Any, errors: list[str]) -> list[dict]:
    """Validate the entry list of one registry file. Returns the valid entries."""
    if not isinstance(entries, list):
        errors.append(f"{filename}: 'entries' must be a list")
        return []

    valid: list[dict] = []
    seen: dict[str, int] = {}
    for i, entry in enumerate(entries):
        where = f"{filename}[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{where}: entry must be a mapping")
            continue
        ok = True
        for key in _REQUIRED_ENTRY_FIELDS:
            val = entry.get(key)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{where}: missing required field '{key}'")
                ok = False
        eid = entry.get("id")
        if isinstance(eid, str) and eid.strip():
            if eid in seen:
                errors.append(
                    f"{filename}: duplicate id '{eid}' (entries {seen[eid]} and {i})"
                )
            else:
                seen[eid] = i
        pattern = entry.get("pattern")
        if pattern is not None:
            try:
                matched = re.fullmatch(str(pattern), str(eid))
            except re.error as e:
                errors.append(f"{where}: invalid 'pattern' regex: {e}")
                matched = True
            if not matched:
                errors.append(f"{where}: id '{eid}' does not match pattern '{pattern}'")
        iso = entry.get("iso4217")
        if iso is not None and not _ISO4217.match(str(iso)):
            errors.append(f"{where}: 'iso4217' must be a 3-letter alpha code, got '{iso}'")
        variables = entry.get("variables")
        if variables is not None:
            if not isinstance(variables, list):
                errors.append(f"{where}: 'variables' must be a list")
            else:
                for j, v in enumerate(variables):
                    if not isinstance(v, dict):
                        errors.append(f"{where}.variables[{j}]: must be a mapping")
                    elif not v.get("code"):
                        errors.append(f"{where}.variables[{j}]: missing required field 'code'")
        if ok:
            valid.append(entry)

    # superseded_by pointers must resolve within the same registry.
    ids = set(seen)
    for entry in valid:
        target = entry.get("superseded_by")
        if target and target not in ids:
            errors.append(
                f"{filename}: '{entry.get('id')}' has superseded_by '{target}' "
                f"which is not an entry in this file"
            )
    return valid


def _validate_mappings(filename: str, mappings: Any, errors: list[str]) -> None:
    if not isinstance(mappings, list):
        errors.append(f"{filename}: 'mappings' must be a list")
        return
    for i, m in enumerate(mappings):
        where = f"{filename}[{i}]"
        if not isinstance(m, dict):
            errors.append(f"{where}: mapping must be a mapping")
            continue
        for key in ("code", "entity_type", "vocabulary", "term", "relation"):
            if not m.get(key):
                errors.append(f"{where}: missing required field '{key}'")
        relation = m.get("relation")
        if relation and relation not in RELATION_TYPES:
            errors.append(
                f"{where}: unknown relation '{relation}'; "
                f"expected one of {', '.join(RELATION_TYPES)}"
            )
        confidence = m.get("confidence")
        if confidence is not None and not (isinstance(confidence, (int, float))
                                           and 0.0 <= float(confidence) <= 1.0):
            errors.append(f"{where}: 'confidence' must be between 0 and 1, got '{confidence}'")


def validate_vocabulary(dir: Optional[Union[str, Path]] = None) -> list[str]:
    """Return structural problems with a vocabulary directory (empty list = valid)."""
    d = Path(dir) if dir is not None else default_vocabulary_dir()
    errors: list[str] = []
    if not d.is_dir():
        return [f"{d}: vocabulary directory not found"]

    versions: list[tuple[str, str]] = []
    entity_type_ids: set[str] = set()
    entity_types_loaded = False
    relation_refs: list[tuple[Any, str, Any]] = []

    for filename in FILES.values():
        path = d / filename
        if not path.exists():
            errors.append(f"{filename}: missing vocabulary file")
            continue
        data = _read_yaml(path, errors)
        if data is None:
            continue
        if not isinstance(data, dict):
            errors.append(f"{filename}: expected a mapping at the top level")
            continue
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            errors.append(f"{filename}: missing required top-level 'version'")
        else:
            versions.append((filename, version))
        if "entries" not in data:
            errors.append(f"{filename}: missing required top-level 'entries'")
        else:
            _validate_entries(filename, data["entries"], errors)
            if isinstance(data["entries"], list):
                if filename == FILES["entity-type"]:
                    entity_types_loaded = True
                    for e in data["entries"]:
                        if isinstance(e, dict) and isinstance(e.get("id"), str):
                            entity_type_ids.add(e["id"])
                elif filename == FILES["relation-type"]:
                    # Collect domain/range refs to cross-check after all files load.
                    for e in data["entries"]:
                        if isinstance(e, dict):
                            rid = e.get("id")
                            for key in ("source_types", "target_types"):
                                for t in (e.get(key) or []):
                                    relation_refs.append((rid, key, t))

    # Cross-set referential integrity: a relation's declared domain/range must
    # name entity types that actually exist. These fields "describe, do not
    # restrict" (see relation_types.yaml), so this only catches typos/dangling
    # names — it does not constrain what a source may declare. Skipped when the
    # entity_types file itself failed to load (empty set would be a false alarm).
    if entity_types_loaded:
        for rid, key, t in relation_refs:
            if isinstance(t, str) and t not in entity_type_ids:
                errors.append(
                    f"relation_types.yaml: relation {rid!r} {key} names unknown "
                    f"entity type {t!r}"
                )

    cw_dir = d / "crosswalks"
    if cw_dir.is_dir():
        for path in sorted(cw_dir.glob("*.yaml")):
            data = _read_yaml(path, errors)
            if data is None:
                continue
            if not isinstance(data, dict):
                errors.append(f"{path.name}: expected a mapping at the top level")
                continue
            version = data.get("version")
            if not isinstance(version, str) or not version.strip():
                errors.append(f"{path.name}: missing required top-level 'version'")
            else:
                versions.append((path.name, version))
            if "mappings" not in data:
                errors.append(f"{path.name}: missing required top-level 'mappings'")
            else:
                _validate_mappings(path.name, data["mappings"], errors)

    if versions:
        first_file, first_version = versions[0]
        for filename, version in versions[1:]:
            if version != first_version:
                errors.append(
                    f"{filename}: version '{version}' disagrees with "
                    f"{first_file} version '{first_version}'"
                )
    return errors


# --- loading ----------------------------------------------------------------

def load_vocabulary(
    dir: Optional[Union[str, Path]] = None,
    *,
    baseline: Optional[Union[str, Path]] = None,
) -> VocabularyRegistry:
    """Load and validate the vocabulary, raising ``VocabularyError`` if invalid.

    ``baseline`` names the previous release's directory. When given, the release
    must be **additive** relative to it: removing an entry, dropping a whole file's
    kind, or changing an entry's id is refused (retirement belongs in
    ``superseded_by``). A first release has nothing to compare with, so the
    default is no comparison.
    """
    registry = _load_registry(dir)
    if baseline is not None:
        _assert_additive(registry, _load_registry(baseline))
    return registry


def assert_additive(
    current_dir: Optional[Union[str, Path]],
    baseline_dir: Optional[Union[str, Path]],
) -> None:
    """Raise ``VocabularyError`` unless ``current_dir`` only adds to ``baseline_dir``."""
    _assert_additive(_load_registry(current_dir), _load_registry(baseline_dir))


def to_kernel_vocabulary(registry: VocabularyRegistry):
    """Project this registry onto the kernel's closed-vocabulary shape.

    One set per file kind, with the entry ids as the closed values — which is
    exactly what the kernel needs to answer "is this value allowed" and "did a
    release remove something".
    """
    from fd_ontology_kernel.vocab import Entry, Vocabulary, VocabularySet

    sets = {}
    for kind, entries in registry.entries.items():
        values = tuple(entry.id for entry in entries)
        sets[kind] = VocabularySet(
            name=kind,
            values=values,
            entries={
                entry.id: Entry(
                    id=entry.id,
                    set_name=kind,
                    label_en=entry.label_en,
                    label_zh=entry.label_zh,
                    description=entry.description,
                    superseded_by=entry.superseded_by,
                )
                for entry in entries
            },
        )
    return Vocabulary(release=registry.version, sets=sets)


def _assert_additive(current: VocabularyRegistry, baseline: VocabularyRegistry) -> None:
    try:
        from fd_ontology_kernel.errors import VocabEntryRemoved
        from fd_ontology_kernel.vocab import assert_additive as kernel_assert_additive
    except ModuleNotFoundError as exc:  # pragma: no cover - kernel is present here
        raise VocabularyError(
            "the additive-release check needs fd-ontology-kernel installed"
        ) from exc

    try:
        kernel_assert_additive(
            to_kernel_vocabulary(baseline), to_kernel_vocabulary(current)
        )
    except VocabEntryRemoved as exc:
        raise VocabularyError(
            f"vocabulary release {current.version!r} is not additive: {exc}"
        ) from exc


def _load_registry(dir: Optional[Union[str, Path]] = None) -> VocabularyRegistry:
    """Load and validate without any release comparison (the historical behavior)."""
    errors = validate_vocabulary(dir)
    if errors:
        raise VocabularyError(
            "invalid vocabulary: " + "; ".join(errors)
        )

    d = Path(dir) if dir is not None else default_vocabulary_dir()
    entries: dict[str, list[VocabularyEntry]] = {}
    version = ""

    for kind, filename in FILES.items():
        data = yaml.safe_load((d / filename).read_text(encoding="utf-8"))
        version = version or data["version"]
        loaded: list[VocabularyEntry] = []
        for raw in data["entries"]:
            extra = {
                k: v for k, v in raw.items()
                if k not in ("id", "label_en", "label_zh", "description", "superseded_by")
            }
            loaded.append(VocabularyEntry(
                kind=kind,
                id=raw["id"],
                label_en=raw["label_en"],
                label_zh=raw["label_zh"],
                description=raw.get("description"),
                superseded_by=raw.get("superseded_by"),
                fields=extra,
            ))
        entries[kind] = loaded

    mappings: list[dict[str, Any]] = []
    cw_dir = d / "crosswalks"
    if cw_dir.is_dir():
        for path in sorted(cw_dir.glob("*.yaml")):
            mappings.extend(yaml.safe_load(path.read_text(encoding="utf-8"))["mappings"])

    return VocabularyRegistry(
        version=version, entries=entries, mappings=mappings, source_dir=d,
    )


# --- cross-layer alignment ---------------------------------------------------
#
# The six vocabulary files above are pinned by golden digests: their content is
# what every published release means, and changing a byte would invalidate work
# that has already shipped. Alignment declarations are a different kind of
# statement — "this word here and that word there point at one thing" — so they
# live in their own directory and are read by a separate entry point. Nothing
# here feeds back into `load_vocabulary`, so no digest moves.

def load_alignment(name: str = "foundation", dir: Optional[Union[str, Path]] = None) -> dict:
    """Read one cross-layer alignment declaration.

    Returns ``{"target": {...}, "alignments": {from: {to, note}}}``, or an empty
    mapping when the file does not exist. **Absent is not an error**: an older
    checkout that predates the alignment file is still a valid vocabulary, and
    refusing to load it would turn an optional declaration into a hard
    dependency.
    """
    base = Path(dir) if dir is not None else Path(__file__).resolve().parent / "vocabulary"
    path = base / "alignment" / f"{name}.yaml"
    if not path.exists():
        return {"target": {}, "alignments": {}}
    body = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = body.get("alignments") or []
    if not isinstance(entries, list):
        raise VocabularyError(
            f"alignment {path}: 'alignments' must be a list of {{from, to}} entries"
        )
    out: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("from") or not entry.get("to"):
            raise VocabularyError(
                f"alignment {path}: every entry needs non-empty 'from' and 'to'"
            )
        out[str(entry["from"])] = {
            "to": str(entry["to"]),
            "note": entry.get("note", ""),
        }
    return {"target": body.get("target") or {}, "alignments": out}
