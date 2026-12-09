from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Final

import pytest
from seed_support import LICENSE_SHA256, README_SHA256, SEED_SHA256, SEEDED_LINE

from harbor.ids import stable_id
from harbor.ontograph_seed import Seed, SeedCounts, build_seed
from harbor.ontograph_seed_source import (
    ONTOGRAPH_SEED,
    SEED_SOURCE_IDS,
    SEED_SOURCES,
    SourceSnapshot,
    bundled_snapshot,
)
from harbor.ontology_contracts import PropertyAssertion

PACKAGE: Final = Path(__file__).resolve().parents[1] / "src" / "harbor"
SEED_DIR: Final = PACKAGE / "data" / "ontograph-seed"
EXPECTED_SOURCES: Final = [
    ("seed-cnb-surveillance", "CNB Surveillance"),
    ("seed-cnb-informant", "CNB Informant"),
    ("seed-ica", "ICA"),
    ("seed-mas-tip-off", "MAS Tip-off"),
    ("seed-spf", "SPF"),
    ("seed-interpol-red-notice", "Interpol Red Notice"),
    ("seed-osint", "OSINT"),
    ("seed-ontograph-seed", "Ontograph seed"),
    ("seed-text-cnb-intercept", "cnb-intercept"),
    ("seed-text-spf-surveillance", "spf-surveillance"),
    ("seed-text-mas-str", "mas-str"),
    ("seed-text-interpol-alert", "interpol-alert"),
    ("seed-text-cnb-informant", "cnb-informant"),
    ("seed-text-ica-intelligence", "ica-intelligence"),
    ("seed-text-forensic-report", "forensic-report"),
]


@pytest.fixture(scope="module")
def source() -> SourceSnapshot:
    return bundled_snapshot()


@pytest.fixture(scope="module")
def seed(source: SourceSnapshot) -> Seed:
    return build_seed(source)


def prefixed(counts: dict[str, int]) -> dict[str, int]:
    return {f"seed-{key}": value for key, value in counts.items()}


def kinds(
    source: SourceSnapshot, candidates: list[PropertyAssertion]
) -> dict[str, list[PropertyAssertion]]:
    attribute_ids = {str(r.values["id"]) for r in source.rows if r.table == "attribute_values"}
    copy_ids = {stable_id("ontograph-seed", "name", c.id) for c in candidates}
    found: dict[str, list[PropertyAssertion]] = {"attribute": [], "copy": [], "base": []}
    for candidate in candidates:
        if candidate.id in attribute_ids:
            found["attribute"].append(candidate)
        elif candidate.id in copy_ids:
            found["copy"].append(candidate)
        else:
            found["base"].append(candidate)
    return found


def test_the_vendored_seed_moved_byte_identical_with_its_license_and_readme() -> None:
    # Given the three vendored files at their new home
    digests = {
        name: sha256((SEED_DIR / name).read_bytes()).hexdigest()
        for name in ("seed-cloud.sql", "LICENSE", "README.md")
    }

    # When / Then their bytes are the pinned ones, and nothing remains under the old names
    assert digests == {
        "seed-cloud.sql": SEED_SHA256,
        "LICENSE": LICENSE_SHA256,
        "README.md": README_SHA256,
    }
    assert bundled_snapshot().sha256 == SEED_SHA256
    assert not (PACKAGE / "data" / "jade-dragon").exists()
    assert sorted(PACKAGE.glob("jade_*.py")) == []


def test_the_seed_maps_to_the_pinned_d13_counts(source: SourceSnapshot, seed: Seed) -> None:
    # Given the bundled snapshot, mapped
    ontology = seed.workspace.ontology
    assert ontology is not None

    # When its records are counted
    per_type = Counter(obj.type_id for obj in ontology.objects)
    found = kinds(source, ontology.assertions)
    evidence = [item.id for item in seed.workspace.evidence]
    texts = [i for i in evidence if i.startswith("JD-TEXT-")]
    rows = [i for i in evidence if i.startswith("JD-") and i not in texts and i != "JD-SNAPSHOT"]

    # Then they are D13's
    assert (len(ontology.object_types), len(ontology.link_types)) == (8, 17)
    assert dict(per_type) == {
        "person": 40,
        "organization": 10,
        "vehicle": 20,
        "account": 15,
        "phone": 30,
        "address": 20,
        "case_record": 5,
        "text": 25,
    }
    assert len(ontology.objects) == 165
    assert len(ontology.links) == 200
    assert len(ontology.assertions) == 1244
    assert len(found["attribute"]) == 407
    assert len(found["base"]) == 722
    assert len(found["copy"]) == 115
    assert len(evidence) == 815
    assert (evidence.count("JD-SNAPSHOT"), len(rows), len(texts)) == (1, 789, 25)
    assert seed.counts == SeedCounts(165, 200, 407, 1244, 815, 15)
    assert seed.counts.line() == SEEDED_LINE


def test_the_seed_uses_exactly_its_fifteen_sources(source: SourceSnapshot, seed: Seed) -> None:
    # Given the mapped seed
    ontology = seed.workspace.ontology
    assert ontology is not None
    found = kinds(source, ontology.assertions)

    # When its records are grouped by data source
    used = {
        *(c.data_source_id for c in ontology.assertions),
        *(link.data_source_id for link in ontology.links),
        *(item.data_source_id for item in seed.workspace.evidence),
    }
    evidence = Counter(item.data_source_id for item in seed.workspace.evidence)
    links = Counter(link.data_source_id for link in ontology.links)
    attributes = Counter(c.data_source_id for c in found["attribute"])
    base = Counter(c.data_source_id for c in found["base"])

    # Then the fifteen seed sources, and only they, carry it, in the pinned shares
    assert [(s.id, s.label) for s in SEED_SOURCES] == EXPECTED_SOURCES
    assert set(SEED_SOURCE_IDS) == {sid for sid, _ in EXPECTED_SOURCES}
    assert used == set(SEED_SOURCE_IDS)
    assert dict(evidence) == prefixed(
        {
            "cnb-informant": 21,
            "cnb-surveillance": 176,
            "ica": 96,
            "interpol-red-notice": 32,
            "mas-tip-off": 89,
            "ontograph-seed": 158,
            "osint": 34,
            "spf": 134,
            "text-cnb-informant": 15,
            "text-cnb-intercept": 12,
            "text-forensic-report": 6,
            "text-ica-intelligence": 6,
            "text-interpol-alert": 9,
            "text-mas-str": 12,
            "text-spf-surveillance": 15,
        }
    )
    assert sum(evidence.values()) == 815
    assert dict(links) == prefixed(
        {
            "cnb-informant": 12,
            "cnb-surveillance": 66,
            "ica": 21,
            "interpol-red-notice": 19,
            "mas-tip-off": 40,
            "osint": 2,
            "spf": 40,
        }
    )
    assert dict(attributes) == prefixed(
        {
            "cnb-informant": 9,
            "cnb-surveillance": 110,
            "ica": 75,
            "interpol-red-notice": 13,
            "mas-tip-off": 49,
            "osint": 32,
            "spf": 94,
            "text-cnb-informant": 5,
            "text-cnb-intercept": 4,
            "text-forensic-report": 2,
            "text-ica-intelligence": 2,
            "text-interpol-alert": 3,
            "text-mas-str": 4,
            "text-spf-surveillance": 5,
        }
    )
    assert base[ONTOGRAPH_SEED] == 572
    assert sum(n for sid, n in base.items() if sid.startswith("seed-text-")) == 150
    assert set(base) <= {ONTOGRAPH_SEED} | {sid for sid in SEED_SOURCE_IDS if "-text-" in sid}


def test_links_per_label_match_the_export(seed: Seed) -> None:
    # Given the mapped seed's link types by id
    ontology = seed.workspace.ontology
    assert ontology is not None
    labels = {definition.id: definition.label for definition in ontology.link_types}

    # When its links are counted per Ontograph label
    per_label = Counter(labels[link.type_id] for link in ontology.links)

    # Then they match the export's edges
    assert dict(per_label) == {
        "BELONGS_TO": 22,
        "RESIDES_AT": 20,
        "REGISTERED_TO": 20,
        "CALLED": 15,
        "REFERENCES": 15,
        "MENTIONS": 15,
        "OWNS": 12,
        "INVOLVED_IN": 11,
        "ASSOCIATED_WITH": 10,
        "TEXTED": 10,
        "TRANSFERRED_TO": 10,
        "SENT_BY": 10,
        "EMPLOYED_BY": 8,
        "SUSPECT_IN": 8,
        "USES": 5,
        "AUTHORIZED_ON": 5,
        "WITNESS_IN": 4,
    }
