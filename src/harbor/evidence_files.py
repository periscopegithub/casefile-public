from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap

from reportlab.pdfgen.canvas import Canvas

from harbor.schemas import Evidence


def evidence_bytes(item: Evidence) -> bytes:
    match item.kind:
        case "pdf":
            stream = BytesIO()
            page = Canvas(stream, invariant=1)
            cursor = page.beginText(40, 790)
            cursor.setFont("Helvetica", 10)
            for line in item.content.splitlines():
                for segment in wrap(line, 90):
                    cursor.textLine(segment)
            page.drawText(cursor)
            page.save()
            return stream.getvalue()
        case "csv":
            import csv
            from io import StringIO

            output = StringIO()
            writer = csv.writer(output)
            writer.writerow(["evidence_id", "date", "normalized_source_text"])
            writer.writerow([item.id, item.occurred_at, item.content])
            return output.getvalue().encode()
        case "text":
            return item.content.encode()


def write_evidence(root: Path, item: Evidence) -> str:
    return write_payload(root, evidence_bytes(item))


def write_payload(root: Path, payload: bytes) -> str:
    digest = sha256(payload).hexdigest()
    directory = root / "evidence"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / digest
    if not destination.exists():
        with NamedTemporaryFile(
            dir=directory, prefix=digest, suffix=".partial", delete=False
        ) as output:
            output.write(payload)
            temporary = Path(output.name)
        temporary.replace(destination)
    elif sha256(destination.read_bytes()).hexdigest() != digest:
        raise OSError("Stored source integrity check failed")
    return digest
