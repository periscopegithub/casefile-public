from harbor.action_contracts import (
    ActionTypeDefinition,
    BuiltinEdit,
    CreateLinkEdit,
    CreateObjectEdit,
    CreateTaskEdit,
    Parameter,
    RetireLinkEdit,
)

BUILTINS: dict[str, ActionTypeDefinition] = {
    definition.id: definition
    for definition in [
        ActionTypeDefinition(
            id="create_task",
            label="Create task",
            edits=[CreateTaskEdit(op="create_task")],
        ),
        ActionTypeDefinition(
            id="complete_task",
            label="Complete task",
            parameters=[Parameter(name="target", label="Task", kind="task")],
            edits=[BuiltinEdit(op="complete_task")],
        ),
        ActionTypeDefinition(
            id="merge_entities",
            label="Merge records",
            parameters=[
                Parameter(name="target", label="Target", kind="object"),
                Parameter(name="other", label="Record to merge into target", kind="object"),
            ],
            edits=[BuiltinEdit(op="merge_entities")],
        ),
        ActionTypeDefinition(
            id="unmerge_entities",
            label="Unmerge record",
            parameters=[Parameter(name="target", label="Merged record", kind="object")],
            edits=[BuiltinEdit(op="unmerge_entities")],
        ),
        ActionTypeDefinition(
            id="select_property_value",
            label="Select displayed value",
            parameters=[Parameter(name="target", label="Object", kind="object")],
            edits=[BuiltinEdit(op="select_property_value")],
            entry="property_panel",
        ),
        ActionTypeDefinition(
            id="create_object",
            label="Create object",
            description="Add an object to the graph, citing the source that records it.",
            parameters=[
                Parameter(name="object_type", label="Object type", kind="object_type"),
                Parameter(name="name", label="Name", kind="text", max_length=200),
            ],
            edits=[CreateObjectEdit(op="create_object", type="$object_type", name="$name")],
            entry="evidence",
        ),
        ActionTypeDefinition(
            id="create_link",
            label="Create link",
            description="Link two objects, citing the source that records the relationship.",
            parameters=[
                Parameter(name="link_type", label="Relationship", kind="link_type"),
                Parameter(name="source", label="From", kind="object"),
                Parameter(name="target", label="To", kind="object"),
            ],
            edits=[
                CreateLinkEdit(
                    op="create_link", type="$link_type", source="$source", target="$target"
                )
            ],
            entry="graph_pair",
        ),
        ActionTypeDefinition(
            id="retire_link",
            label="Retire link",
            description="Remove a link that should not be in the graph; its history is kept.",
            parameters=[
                Parameter(name="link", label="Link", kind="link"),
                Parameter(name="reason", label="Reason", kind="text", max_length=500),
            ],
            edits=[RetireLinkEdit(op="retire_link", link="$link")],
            entry="graph_link",
        ),
        ActionTypeDefinition(
            id="change_type",
            label="Change a type",
            description="Propose a new version or status for an object type, link type, value "
            "type or interface; every record of the type follows it on approval.",
            edits=[BuiltinEdit(op="change_type")],
            entry="types",
        ),
    ]
}
