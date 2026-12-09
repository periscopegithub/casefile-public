from pydantic import Field, model_validator

from harbor.ontology_contracts import (
    OntologyContract,
    TypeDefinition,
    TypeKind,
    TypeStatus,
    typed_definition,
)

Definition = TypeDefinition


class TypeEntry(OntologyContract):
    kind: TypeKind
    id: str
    label: str
    status: TypeStatus
    latest_version: int
    versions: list[int]
    definition: Definition
    implementers: list[str] = Field(default_factory=list)
    used_by: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def definition_by_kind(cls, data: object) -> object:
        if isinstance(data, dict) and "definition" in data:
            return {**data, "definition": typed_definition(data.get("kind"), data["definition"])}
        return data


class TypeRegistry(OntologyContract):
    object_types: list[TypeEntry]
    link_types: list[TypeEntry]
    value_types: list[TypeEntry]
    interfaces: list[TypeEntry]
