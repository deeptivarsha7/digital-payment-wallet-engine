"""Minimal standards-compliant pure-Python PDF 1.4 generator for official receipts and wallet statements."""

from __future__ import annotations

_PAGE_WIDTH = 595
_PAGE_HEIGHT = 842
_TOP_Y = 792
_BOTTOM_MARGIN = 52


def _escape_pdf_text(text: str) -> str:
    """Normalize Unicode currency symbols into WinAnsi-safe Type1 Helvetica characters and escape PDF literals."""
    normalized = (
        text.replace("\u20b9", "INR ")
        .replace("\u20ac", "EUR ")
        .replace("\u00a3", "GBP ")
        .replace("\u00a5", "JPY ")
        .replace("\u2014", "--")
        .replace("\u2013", "-")
    )
    ascii_safe = normalized.encode("latin-1", errors="replace").decode("latin-1")
    return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class PdfDocument:
    """Lightweight multi-page A4 PDF writer with Type1 Helvetica fonts and zero native C dependencies."""

    def __init__(self, *, left_margin: int = 48) -> None:
        self.left_margin = left_margin
        self._pages: list[list[str]] = [[]]
        self._y = _TOP_Y

    def add_line(
        self,
        text: str,
        *,
        font: str = "F1",
        size: int = 10,
        leading: int = 16,
        x_offset: int = 0,
    ) -> None:
        if self._y < _BOTTOM_MARGIN:
            self._pages.append([])
            self._y = _TOP_Y
        x = self.left_margin + x_offset
        escaped = _escape_pdf_text(text)
        cmd = f"BT /{font} {size} Tf 1 0 0 1 {x} {self._y} Tm ({escaped}) Tj ET"
        self._pages[-1].append(cmd)
        self._y -= leading

    def add_heading(self, text: str, *, size: int = 16, gap_after: int = 24) -> None:
        self.add_line(text, font="F2", size=size, leading=gap_after)

    def add_gap(self, points: int = 8) -> None:
        self._y -= points

    def add_divider(self, width_chars: int = 88) -> None:
        self.add_line("-" * width_chars, font="F1", size=9, leading=14)

    def to_bytes(self) -> bytes:
        # Fixed object layout:
        # 1: Catalog, 2: Pages, 3: Helvetica (/F1), 4: Helvetica-Bold (/F2),
        # then pairs (Page, ContentStream) per page.
        page_count = len(self._pages)
        page_obj_ids: list[int] = []
        extra_objects: list[bytes] = []
        next_id = 5

        for ops in self._pages:
            page_id = next_id
            content_id = next_id + 1
            next_id += 2
            page_obj_ids.append(page_id)

            stream_bytes = ("\n".join(ops) + "\n").encode("latin-1")
            page_dict = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
            content_obj = (
                f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                + stream_bytes
                + b"endstream"
            )
            extra_objects.append(page_dict)
            extra_objects.append(content_obj)

        kids_ref = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
        base_objects: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids_ref}] /Count {page_count} >>".encode("ascii"),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        ]
        all_objects = base_objects + extra_objects

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for idx, body in enumerate(all_objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("ascii"))
            out.extend(body)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        total_objs = len(all_objects) + 1
        out.extend(f"xref\n0 {total_objs}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(
            f"trailer\n<< /Size {total_objs} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        return bytes(out)
