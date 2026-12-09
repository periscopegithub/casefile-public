from fastapi.responses import PlainTextResponse

from harbor.schemas import Workspace
from harbor.viewer_contracts import ViewerWorkspace


class MarkdownResponse(PlainTextResponse):
    media_type = "text/markdown"


def render_brief(value: Workspace | ViewerWorkspace) -> str:
    lines = [
        "# Ontograph brief",
        "SYNTHETIC DEMO. No guilt determination.",
        *([value.meta.description] if value.meta.description else []),
        "## Counts",
        "\n".join(
            [
                f"- Hypotheses: {len(value.hypotheses)}",
                f"- Approved tasks: {len(value.tasks)}",
                f"- Evidence items: {len(value.evidence)}",
            ]
        ),
        "## Hypotheses (not established facts)",
    ]
    for item in value.hypotheses:
        lines += [
            f"### {item.title}",
            item.statement,
            "Supports: " + ", ".join(item.supporting),
            "Contradicts: " + ", ".join(item.contradicting),
        ]
    lines += ["## Investigation runs (unreviewed outputs)"]
    for run in value.runs:
        if run.result is None:
            continue
        lines += [
            f"### {run.question}",
            f"Mode: {run.mode}; model: {run.model}",
            run.result.summary,
        ]
        for finding in run.result.findings:
            lines.append(f"{finding.kind}: {finding.statement}")
            for citation in finding.citations:
                lines.append(f"Source {citation.evidence_id}, {citation.locator}: {citation.quote}")
        lines += ["Gaps: " + "; ".join(run.result.gaps)]
    lines += ["## Approved tasks", *[t.title for t in value.tasks]]
    lines += ["## Notes", *[n.body for n in value.notes], "## Source index"]
    lines += [
        f"- {e.id}: {e.title}; {e.locator}; normalized SHA256 {e.sha256}" for e in value.evidence
    ]
    return "\n\n".join(lines)
