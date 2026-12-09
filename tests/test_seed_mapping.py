from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Final

import pytest
from pydantic import JsonValue
from seed_support import CALLED_8M12S, SEED_SHA256, TAN

from harbor import stamping
from harbor.evidence_files import evidence_bytes
from harbor.ids import stable_id
from harbor.ontograph_seed import Seed, build_seed
from harbor.ontograph_seed_schema import (
    LINK_PROPERTIES,
    SeedMappingError,
    convert,
    object_types,
)
from harbor.ontograph_seed_source import (
    ONTOGRAPH_SEED,
    SourceRow,
    SourceSnapshot,
    bundled_snapshot,
)
from harbor.ontology import OntologyError, validate_snapshot
from harbor.ontology_contracts import NAME_KEY, ObjectRecord, OntologySnapshot, PropertyAssertion
from harbor.ontology_writes import canonical, normalize

ENTITY_TABLES: Final = {
    "Person": "person",
    "Organization": "organization",
    "Vehicle": "vehicle",
    "Account": "account",
    "Phone": "phone",
    "Address": "address",
    "cases": "case_record",
    "texts": "text",
}
ENTITY_TYPES: Final = {
    "Person": "person",
    "Organization": "organization",
    "Vehicle": "vehicle",
    "Account": "account",
    "Phone": "phone",
    "Address": "address",
    "Case": "case_record",
    "Text": "text",
}
NAME_COLUMNS: Final = {
    "vehicle": "licensePlate",
    "account": "accountNumber",
    "phone": "number",
    "address": "street",
    "case_record": "title",
    "text": "subject",
}
DROPPED: Final = frozenset({"id", "createdAt", "updatedAt", "embedding"})
AGENCY_IDS: Final = {
    "CNB Surveillance": "seed-cnb-surveillance",
    "CNB Informant": "seed-cnb-informant",
    "ICA": "seed-ica",
    "MAS Tip-off": "seed-mas-tip-off",
    "SPF": "seed-spf",
    "Interpol Red Notice": "seed-interpol-red-notice",
    "OSINT": "seed-osint",
}
CATEGORIES: Final = (
    "cnb-intercept",
    "spf-surveillance",
    "mas-str",
    "interpol-alert",
    "cnb-informant",
    "ica-intelligence",
    "forensic-report",
)
LABEL_IDS: Final = AGENCY_IDS | {c: f"seed-text-{c}" for c in CATEGORIES}
CURATED: Final = [  # (id, label, [(name, label, kind, nullable)])
    (
        "person",
        "Person",
        [
            ("dateOfBirth", "Date of Birth", "date", True),
            ("nationality", "Nationality", "text", True),
            ("gender", "Gender", "text", True),
            ("aliases", "Aliases", "json", False),
            ("idType", "ID Type", "text", True),
            ("idNumber", "ID Number", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("alias", "Alias", "text", True),
        ],
    ),
    (
        "organization",
        "Organization",
        [
            ("orgType", "Type", "text", True),
            ("jurisdiction", "Jurisdiction", "text", True),
            ("registrationNumber", "Reg #", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ],
    ),
    (
        "vehicle",
        "Vehicle",
        [
            ("make", "Make", "text", False),
            ("model", "Model", "text", False),
            ("year", "Year", "integer", False),
            ("vin", "VIN", "text", False),
            ("color", "Color", "text", True),
            ("licensePlate", "License Plate", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ],
    ),
    (
        "account",
        "Account",
        [
            ("accountNumber", "Account #", "text", False),
            ("institution", "Institution", "text", False),
            ("accountType", "Type", "text", True),
            ("currency", "Currency", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ],
    ),
    (
        "phone",
        "Phone",
        [
            ("number", "Number", "text", False),
            ("carrier", "Carrier", "text", True),
            ("phoneType", "Type", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ],
    ),
    (
        "address",
        "Address",
        [
            ("street", "Street", "text", False),
            ("city", "City", "text", False),
            ("state", "State", "text", True),
            ("postalCode", "Postal Code", "text", True),
            ("country", "Country", "text", False),
            ("addressType", "Address Type", "text", True),
            ("geoX", "Longitude", "number", True),
            ("geoY", "Latitude", "number", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ],
    ),
    (
        "case_record",
        "Case",
        [
            ("title", "Title", "text", False),
            ("caseNumber", "Case #", "text", True),
            ("status", "Status", "text", False),
            ("description", "Description", "text", True),
            ("openedAt", "Opened", "date", True),
            ("closedAt", "Closed At", "date", True),
            ("incidents", "Incidents", "json", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("classification", "Classification", "text", True),
        ],
    ),
    (
        "text",
        "Text",
        [
            ("content", "Content", "text", False),
            ("source", "Source", "text", True),
            ("timestamp", "Timestamp", "timestamp", True),
            ("textDate", "Text Date", "date", True),
            ("time", "Time", "text", True),
            ("subject", "Subject", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("classification", "Classification", "text", True),
        ],
    ),
]
CURATED_LINKS: Final = [  # (id, label, directional, sources, targets)
    ("belongs_to", "BELONGS_TO", False, {"person"}, {"phone"}),
    ("uses", "USES", False, {"person"}, {"phone"}),
    ("owns", "OWNS", False, {"person"}, {"account"}),
    ("authorized_on", "AUTHORIZED_ON", False, {"person"}, {"account"}),
    ("resides_at", "RESIDES_AT", False, {"person"}, {"address"}),
    ("associated_with", "ASSOCIATED_WITH", False, {"person"}, {"organization"}),
    ("employed_by", "EMPLOYED_BY", True, {"person"}, {"organization"}),
    ("registered_to", "REGISTERED_TO", False, {"person", "vehicle"}, {"vehicle", "person"}),
    ("involved_in", "INVOLVED_IN", False, {"person", "organization"}, {"case_record"}),
    ("suspect_in", "SUSPECT_IN", False, {"person"}, {"case_record"}),
    ("witness_in", "WITNESS_IN", False, {"person"}, {"case_record"}),
    ("called", "CALLED", True, {"phone"}, {"phone"}),
    ("texted", "TEXTED", True, {"phone"}, {"phone"}),
    ("transferred_to", "TRANSFERRED_TO", True, {"account"}, {"account"}),
    ("references", "REFERENCES", True, {"text"}, {"case_record"}),
    ("sent_by", "SENT_BY", True, {"text"}, {"person"}),
    ("mentions", "MENTIONS", True, {"text"}, {"person"}),
]
LINK_METADATA: Final = {"sourceDate", "securityLevel", "reference", "isDirectional"}


@pytest.fixture(scope="module")
def source() -> SourceSnapshot:
    return bundled_snapshot()


@pytest.fixture(scope="module")
def seed(source: SourceSnapshot) -> Seed:
    return build_seed(source)


def ontology_of(seed: Seed) -> OntologySnapshot:
    ontology = seed.workspace.ontology
    assert ontology is not None
    return ontology


def utc_date(value: JsonValue) -> date:
    assert isinstance(value, str)
    return datetime.fromisoformat(value).astimezone(UTC).date()


def candidates_of(seed: Seed, object_id: str, key: str) -> list[PropertyAssertion]:
    return [
        c
        for c in ontology_of(seed).assertions
        if c.object_id == object_id and c.property_name == key
    ]


def objects_by_id(seed: Seed) -> dict[str, ObjectRecord]:
    return {obj.id: obj for obj in ontology_of(seed).objects}


def entity_rows(source: SourceSnapshot) -> list[SourceRow]:
    return [row for row in source.rows if row.table in ENTITY_TABLES]


def attribute_rows(source: SourceSnapshot) -> list[SourceRow]:
    return [row for row in source.rows if row.table == "attribute_values"]


def base_source_of(row: SourceRow) -> str:
    return LABEL_IDS[str(row.values["source"])] if row.table == "texts" else ONTOGRAPH_SEED


def tampered(source: SourceSnapshot, rows: list[SourceRow]) -> SourceSnapshot:
    return source.model_copy(update={"rows": rows})


def with_values(row: SourceRow, **values: JsonValue) -> SourceRow:
    return row.model_copy(update={"values": row.values | values})


def tans_nationality_rows(source: SourceSnapshot) -> tuple[int, int]:
    person = next(i for i, r in enumerate(source.rows) if r.values.get("id") == TAN)
    attribute = next(
        i
        for i, r in enumerate(source.rows)
        if r.table == "attribute_values"
        and r.values["entityId"] == TAN
        and r.values["attributeName"] == "nationality"
    )
    return person, attribute


def test_the_curated_types_have_the_pinned_ids_labels_and_property_kinds() -> None:
    # Given / When the curated object types
    types = object_types()

    # Then they are D13's, type by type and in order
    assert [
        (t.id, t.label, [(p.name, p.label, p.kind, p.nullable) for p in t.properties])
        for t in types
    ] == CURATED
    assert {(t.version, t.description) for t in types} == {(1, "")}


def test_vehicle_year_is_an_integer_and_address_geo_x_a_number(seed: Seed) -> None:
    # Given the curated types and the mapped objects
    kinds = {(t.id, p.name): p.kind for t in object_types() for p in t.properties}
    objects = ontology_of(seed).objects

    # When / Then year is an integer and geoX a number, in the type and in every value
    assert (kinds[("vehicle", "year")], kinds[("address", "geoX")]) == ("integer", "number")
    vehicles = [o for o in objects if o.type_id == "vehicle"]
    addresses = [o for o in objects if o.type_id == "address"]
    assert len(vehicles) == 20 and len(addresses) == 20
    assert all(type(o.properties["year"]) is int for o in vehicles)
    assert all(type(o.properties["geoX"]) is float for o in addresses)


def test_no_type_declares_the_name_a_dropped_column_or_an_asserted_property() -> None:
    # Given / When every curated property name
    names = {p.name for t in object_types() for p in t.properties}

    # Then none is the name, a dropped column or an asserted_ duplicate
    assert not names & ({NAME_KEY} | DROPPED)
    assert not [n for n in names if n.startswith("asserted_")]


def test_the_link_types_follow_the_export_registry(seed: Seed) -> None:
    # Given / When the mapped link types
    link_types = ontology_of(seed).link_types

    # Then they are the export's, in its order, each with the three link properties
    assert [
        (
            t.id,
            t.label,
            t.directional,
            {(p.source, p.target) for p in t.allowed_pairs},
        )
        for t in link_types
    ] == [
        (lid, label, directional, {(s, t) for s in sources for t in targets})
        for lid, label, directional, sources, targets in CURATED_LINKS
    ]
    assert [(p.name, p.label, p.kind, p.nullable) for p in LINK_PROPERTIES] == [
        ("duration", "Duration", "text", True),
        ("amount", "Amount", "text", True),
        ("currency", "Currency", "text", True),
    ]
    for definition in link_types:
        assert definition.properties == list(LINK_PROPERTIES)
        assert (definition.metadata, definition.description) == ({}, "")


def test_tan_wei_mings_name_comes_from_cnb_surveillance_and_his_nationality_is_the_latest_dated(
    seed: Seed,
) -> None:
    # Given Tan Wei Ming, mapped
    tan = objects_by_id(seed)[TAN]

    # When his name and nationality candidates are read
    names = candidates_of(seed, TAN, NAME_KEY)
    nationalities = candidates_of(seed, TAN, "nationality")

    # Then the name is CNB Surveillance's, and the nationality the latest-dated candidate
    assert [(c.value, c.data_source_id, c.source_date, c.security_level) for c in names] == [
        ("Tan Wei Ming", "seed-cnb-surveillance", date(2024, 1, 15), 3)
    ]
    assert (tan.name, tan.name_source_id) == ("Tan Wei Ming", "seed-cnb-surveillance")
    assert [(c.value, c.data_source_id, c.source_date) for c in nationalities] == [
        ("Singaporean", "seed-ica", date(2024, 2, 1))
    ]
    latest = max(nationalities, key=lambda c: c.source_date or date.min)
    assert tan.properties["nationality"] == latest.value
    assert tan.property_sources["nationality"] == latest.data_source_id
    assert tan.properties["dateOfBirth"] == "1978-06-12"
    assert tan.property_sources["dateOfBirth"] == ONTOGRAPH_SEED


def test_the_primary_is_the_latest_dated_candidate_and_undated_base_values_rank_last(
    source: SourceSnapshot,
) -> None:
    # Given Tan's base nationality changed, and two more dated nationality rows
    person, attribute = tans_nationality_rows(source)
    rows = list(source.rows)
    rows[person] = with_values(rows[person], nationality="Burmese")
    template = rows[attribute]
    rows += [
        with_values(
            template,
            id="cmtamperedthai00000000001",
            value="Thai",
            source="SPF",
            sourceDate="2025-06-01T00:00:00.000Z",
        ),
        with_values(
            template,
            id="cmtamperedmalay0000000001",
            value="Malaysian",
            source="OSINT",
            sourceDate="2023-01-01T00:00:00.000Z",
        ),
    ]

    # When the snapshot is mapped
    seed = build_seed(tampered(source, rows))
    tan = objects_by_id(seed)[TAN]
    found = candidates_of(seed, TAN, "nationality")

    # Then the four candidates stay, the base one undated, and the latest-dated is primary
    assert sorted((c.value, c.data_source_id, c.source_date) for c in found) == [
        ("Burmese", ONTOGRAPH_SEED, None),
        ("Malaysian", "seed-osint", date(2023, 1, 1)),
        ("Singaporean", "seed-ica", date(2024, 2, 1)),
        ("Thai", "seed-spf", date(2025, 6, 1)),
    ]
    assert (tan.properties["nationality"], tan.property_sources["nationality"]) == (
        "Thai",
        "seed-spf",
    )

    # Given two rows of the same date instead
    rows[-1] = with_values(rows[-2], id="cmtamperedzzlao000000001", value="Lao", source="OSINT")

    # When the snapshot is mapped
    tie = objects_by_id(build_seed(tampered(source, rows)))[TAN]

    # Then the larger candidate id wins
    assert "cmtamperedzzlao000000001" > "cmtamperedthai00000000001"
    assert (tie.properties["nationality"], tie.property_sources["nationality"]) == (
        "Lao",
        "seed-osint",
    )


def test_each_name_column_also_feeds_the_name(seed: Seed) -> None:
    # Given every mapped object
    ontology = ontology_of(seed)
    copies = 0

    # When / Then a name-column type's name candidates copy its name column's candidates
    for obj in ontology.objects:
        names = candidates_of(seed, obj.id, NAME_KEY)
        column = NAME_COLUMNS.get(obj.type_id)
        if column is None:
            assert NAME_KEY not in obj.properties
            continue
        expected = sorted(
            (
                stable_id("ontograph-seed", "name", c.id),
                canonical(c.value),
                c.data_source_id,
                c.source_date,
                c.security_level,
            )
            for c in candidates_of(seed, obj.id, column)
        )
        assert expected
        assert (
            sorted(
                (c.id, canonical(c.value), c.data_source_id, c.source_date, c.security_level)
                for c in names
            )
            == expected
        )
        assert all(c.metadata == {} for c in names)
        copies += len(names)
    assert copies == 115


def test_attribute_candidates_keep_their_source_date_security_level_and_row(
    source: SourceSnapshot, seed: Seed
) -> None:
    # Given the mapped candidates by id
    candidates = {c.id: c for c in ontology_of(seed).assertions}

    # When / Then each attribute row is one candidate that keeps all of it
    for row in attribute_rows(source):
        values = row.values
        candidate = candidates[str(values["id"])]
        name = str(values["attributeName"])
        assert candidate.object_id == values["entityId"]
        assert candidate.property_name == (NAME_KEY if name == "name" else name)
        assert candidate.value == values["value"]
        assert candidate.metadata == values
        assert candidate.data_source_id == LABEL_IDS[str(values["source"])]
        assert candidate.source_date == utc_date(values["sourceDate"])
        assert candidate.security_level == values["securityLevel"]
        assert candidate.recorded_at == ""
        assert candidate.reference is None
        assert candidate.source is not None
        assert candidate.source.evidence_id == f"JD-{values['id']}"


def test_base_values_without_an_identical_attribute_become_undated_seed_candidates(
    source: SourceSnapshot, seed: Seed
) -> None:
    # Given the attribute values per object, key and value
    attributes = {
        (
            str(r.values["entityId"]),
            NAME_KEY if r.values["attributeName"] == "name" else str(r.values["attributeName"]),
            canonical(r.values["value"]),
        )
        for r in attribute_rows(source)
    }
    candidates = {c.id: c for c in ontology_of(seed).assertions}
    empty_aliases = 0

    # When / Then every non-NULL column without an identical attribute is one undated candidate
    for row in entity_rows(source):
        type_id = ENTITY_TABLES[row.table]
        object_id = str(row.values["id"])
        for column, raw in row.values.items():
            identifier = stable_id("ontograph-seed", "value", object_id, column)
            if column in DROPPED or raw is None:
                assert identifier not in candidates
                continue
            key = NAME_KEY if column == "name" else column
            value = raw if column == "name" else convert(type_id, column, raw)
            if (object_id, key, canonical(value)) in attributes:
                assert identifier not in candidates
                continue
            candidate = candidates[identifier]
            assert (candidate.object_id, candidate.property_name) == (object_id, key)
            assert candidate.value == value
            assert candidate.data_source_id == base_source_of(row)
            assert (candidate.source_date, candidate.security_level) == (None, None)
            assert (candidate.metadata, candidate.recorded_at) == ({}, "")
            assert candidate.source is not None
            assert candidate.source.evidence_id == f"JD-{object_id}"
            empty_aliases += column == "aliases" and raw == []
    assert empty_aliases == 7


def test_dates_become_dates_and_timestamps_stay_timestamps(
    source: SourceSnapshot, seed: Seed
) -> None:
    # Given the mapped objects
    objects = objects_by_id(seed)

    # When / Then a date column is a date, and a timestamp keeps its string
    assert objects[TAN].properties["dateOfBirth"] == "1978-06-12"
    for row in source.rows:
        if row.table == "texts":
            assert objects[str(row.values["id"])].properties["timestamp"] == row.values["timestamp"]

    # And convert follows each kind exactly
    assert convert("address", "geoX", 103) == 103.0
    assert type(convert("address", "geoX", 103)) is float
    for type_id, name, value in [
        ("person", "dateOfBirth", "1978-06-12"),
        ("text", "timestamp", "2025-03-15T14:30:00"),
        ("vehicle", "year", True),
        ("address", "geoX", "103.8"),
        ("person", "aliases", "x"),
    ]:
        with pytest.raises(SeedMappingError, match=f"{type_id}.{name}"):
            convert(type_id, name, value)


def test_a_called_link_carries_its_duration(seed: Seed) -> None:
    # Given / When the CALLED edge of 15 March 2025
    link = next(link for link in ontology_of(seed).links if link.id == CALLED_8M12S)

    # Then it carries its duration and its source
    assert link.type_id == "called"
    assert link.properties == {"duration": "8m12s"}
    assert link.data_source_id == "seed-cnb-surveillance"
    assert link.metadata["sourceDate"] == "2025-03-15"


def test_links_keep_their_source_metadata_and_evidence(source: SourceSnapshot, seed: Seed) -> None:
    # Given the export's edges by id
    edges = {str(r.values["id"]): r.values for r in source.rows if r.table == "Edge"}
    links = ontology_of(seed).links

    # When / Then every link keeps its endpoints, source, metadata and evidence
    assert len(links) == len(edges) == 200
    for link in links:
        values = edges[link.id]
        assert (link.source_id, link.target_id) == (values["sourceId"], values["targetId"])
        assert link.data_source_id == LABEL_IDS[str(values["source"])]
        assert link.metadata == {
            "sourceDate": utc_date(values["sourceDate"]).isoformat(),
            "securityLevel": values["securityLevel"],
            "reference": values["reference"],
            "isDirectional": values["isDirectional"],
        }
        assert set(link.metadata) == LINK_METADATA
        assert link.properties == (values["properties"] or {})
        assert link.evidence_ids == [f"JD-{link.id}"]


def test_evidence_items_take_their_rows_sources(source: SourceSnapshot, seed: Seed) -> None:
    # Given the exact parsed rows and raw SQL
    workspace = seed.workspace
    rows = {f"JD-{row.values['id']}": row for row in source.rows}
    evidence = {item.id: item for item in workspace.evidence}

    # When / Then items keep their bytes, hashes and locators, and take their rows' sources
    snapshot = evidence["JD-SNAPSHOT"]
    assert (snapshot.content, snapshot.sha256) == (source.raw_sql, source.sha256)
    assert snapshot.data_source_id == ONTOGRAPH_SEED
    for identifier, row in rows.items():
        item = evidence[identifier]
        assert item.content == row.statement
        assert item.title == f"Synthetic seed export: {row.table} {row.values['id']}"
        assert "seed-cloud.sql" in item.locator and row.locator in item.locator
        if row.table in {"attribute_values", "Edge", "texts"}:
            assert item.data_source_id == LABEL_IDS[str(row.values["source"])]
        else:
            assert item.data_source_id == ONTOGRAPH_SEED
    for row in source.rows:
        if row.table == "texts":
            text = evidence[f"JD-TEXT-{row.values['id']}"]
            assert text.data_source_id == LABEL_IDS[str(row.values["source"])]
    for item in evidence.values():
        assert item.kind == "text"
        assert evidence_bytes(item) == item.content.encode()
        assert item.sha256 == item.file_sha256 == sha256(item.content.encode()).hexdigest()
    ontology = ontology_of(seed)
    validate_snapshot(ontology, workspace)
    for record in [*ontology.objects, *ontology.links]:
        assert record.source is not None
        assert record.source.evidence_id == f"JD-{record.id}"
    for record in [*ontology.objects, *ontology.assertions, *ontology.links]:
        reference = record.source
        assert reference is not None
        assert 0 < len(reference.quote) <= 1500
        assert reference.quote in evidence[reference.evidence_id].content


def test_descriptions_carry_their_base_rows_source(source: SourceSnapshot, seed: Seed) -> None:
    # Given the mapped objects
    objects = objects_by_id(seed)
    described = 0

    # When / Then a description is the row's description, else its notes, with the row's source
    for row in entity_rows(source):
        obj = objects[str(row.values["id"])]
        text = next((str(row.values[k]) for k in ("description", "notes") if row.values.get(k)), "")
        assert obj.description == text
        assert obj.description_source_id == (base_source_of(row) if text else "")
        described += bool(text)
    assert described


def test_build_seed_passes_stamped_objects_that_normalize_keeps(seed: Seed) -> None:
    # Given the built objects and candidates
    ontology = ontology_of(seed)

    # When the writer normalizes them under the seed's cause
    objects, candidates = normalize(
        ontology.objects,
        ontology.assertions,
        stamping.seed_cause(SEED_SHA256),
        at="2026-11-20T00:00:00+00:00",
    )

    # Then it keeps every object as built, makes no candidate and pins nothing
    assert objects == ontology.objects
    assert sorted(c.id for c in candidates) == sorted(c.id for c in ontology.assertions)
    assert not any(obj.pinned for obj in ontology.objects)


def test_text_artifacts_list_their_neighbours(source: SourceSnapshot, seed: Seed) -> None:
    # Given text rows and source edges
    rows = [row for row in source.rows if row.table == "texts"]
    edges = [row.values for row in source.rows if row.table == "Edge"]

    # When the extracted text artifacts are selected
    texts = {item.id: item for item in seed.workspace.evidence if item.id.startswith("JD-TEXT-")}

    # Then each text is searchable from its object and direct neighbours
    assert len(texts) == 25
    for row in rows:
        identifier = row.values["id"]
        item = texts[f"JD-TEXT-{identifier}"]
        assert item.content == row.values["content"]
        assert item.occurred_at == (row.values["textDate"] or row.values["timestamp"])
        neighbors = {str(identifier)}
        for edge in edges:
            if identifier in (edge["sourceId"], edge["targetId"]):
                neighbors.update((str(edge["sourceId"]), str(edge["targetId"])))
        assert set(item.entity_ids) == neighbors
        assert item.entity_ids == sorted(item.entity_ids)


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("Edge", "sourceId", "missing"),
        ("Edge", "targetId", "missing"),
        ("Edge", "sourceType", "Vehicle"),
        ("Edge", "targetType", "Person"),
        ("Edge", "sourceType", "Unknown"),
        ("Edge", "isDirectional", True),
        ("Edge", "label", "UNKNOWN"),
        ("attribute_values", "entityId", "missing"),
        ("attribute_values", "entityType", "Vehicle"),
        ("attribute_values", "entityType", "Unknown"),
        ("edge_type_definitions", "sourceTypes", ["Unknown"]),
        ("edge_type_definitions", "sourceTypes", ["Vehicle"]),
    ],
)
def test_rejects_when_endpoint_or_registry_is_tampered(
    source: SourceSnapshot, table: str, field: str, value: JsonValue
) -> None:
    # Given one changed field in an otherwise real snapshot
    rows = list(source.rows)
    index = next(i for i, row in enumerate(rows) if row.table == table)
    rows[index] = with_values(rows[index], **{field: value})

    # When / Then invalid semantics fail before a seed is returned
    with pytest.raises(OntologyError):
        build_seed(tampered(source, rows))


def test_rejects_when_source_id_is_duplicate(source: SourceSnapshot) -> None:
    # Given a repeated source row
    snapshot = tampered(source, [*source.rows, source.rows[0]])

    # When / Then duplicate evidence identities are rejected
    with pytest.raises(OntologyError, match="Duplicate"):
        build_seed(snapshot)


def test_rejects_an_unknown_data_source_label(source: SourceSnapshot) -> None:
    # Given an attribute row whose source is no seed source
    rows = list(source.rows)
    index = next(i for i, row in enumerate(rows) if row.table == "attribute_values")
    rows[index] = with_values(rows[index], source="Mossad")

    # When / Then the mapping names the label
    with pytest.raises(SeedMappingError, match="Unknown data source: Mossad"):
        build_seed(tampered(source, rows))


def test_rejects_an_attribute_value_that_does_not_fit_its_property(
    source: SourceSnapshot,
) -> None:
    # Given a Vehicle attribute year given as text
    rows = list(source.rows)
    index = next(
        i
        for i, row in enumerate(rows)
        if row.table == "attribute_values"
        and ENTITY_TYPES[str(row.values["entityType"])] == "vehicle"
    )
    rows[index] = with_values(rows[index], attributeName="year", value="2023")

    # When / Then the mapping refuses it, naming the property
    with pytest.raises(SeedMappingError, match=r"vehicle\.year"):
        build_seed(tampered(source, rows))


def test_uses_timestamp_when_text_date_is_null(source: SourceSnapshot) -> None:
    # Given a text row with a null textDate
    rows = list(source.rows)
    index = next(i for i, row in enumerate(rows) if row.table == "texts")
    rows[index] = with_values(rows[index], textDate=None)

    # When the snapshot is mapped
    seed = build_seed(tampered(source, rows))

    # Then the text artifact uses the source timestamp
    text = next(e for e in seed.workspace.evidence if e.id == f"JD-TEXT-{rows[index].values['id']}")
    assert text.occurred_at == rows[index].values["timestamp"]
