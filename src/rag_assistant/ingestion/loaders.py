from __future__ import annotations

from pathlib import Path

from ..models import RawDocument

SUPPORTED_EXTENSIONS = {
    ".txt",
    ".md",
    ".pdf",
    ".docx",
}


class DocumentLoader:
    """Extract text while retaining source and page information."""

    def load(
        self,
        path: Path,
        root: Path
    ) -> list[RawDocument]:

        suffix = path.suffix.lower()

        if suffix not in SUPPORTED_EXTENSIONS:
            return []

        source = (
            path.resolve()
            .relative_to(root.resolve())
            .as_posix()
        )

        title = path.stem

        # TXT and Markdown
        if suffix in {".txt", ".md"}:

            text = path.read_text(
                encoding="utf-8",
                errors="replace"
            )

            return (
                [
                    RawDocument(
                        source=source,
                        text=text,
                        title=title
                    )
                ]
                if text.strip()
                else []
            )

        # PDF
        if suffix == ".pdf":

            import fitz

            pages: list[RawDocument] = []

            with fitz.open(path) as pdf:

                for page_number, page in enumerate(
                    pdf.pages(),
                    start=1
                ):

                    page_text = page.get_text("text")

                    if page_text.strip():

                        pages.append(
                            RawDocument(
                                source=source,
                                text=page_text,
                                page=page_number,
                                title=title,
                            )
                        )

            return pages

        # DOCX
        if suffix == ".docx":

            from docx import Document

            document = Document(str(path))

            paragraphs = [
                paragraph.text
                for paragraph in document.paragraphs
                if paragraph.text.strip()
            ]

            table_rows: list[str] = []

            for table in document.tables:

                for row in table.rows:

                    table_rows.append(
                        " | ".join(
                            cell.text.strip()
                            for cell in row.cells
                        )
                    )

            content = "\n\n".join(
                paragraphs + table_rows
            )

            return (
                [
                    RawDocument(
                        source=source,
                        text=content,
                        title=title
                    )
                ]
                if content.strip()
                else []
            )

        return []