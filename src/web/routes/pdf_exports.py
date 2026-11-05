"""Read-only PDF export routes for the Character and Combat workbenches."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..schemas.pdf_exports import PDFExportRequestDTO
from ..services.pdf_exports import PDFExportApplication

router = APIRouter(prefix="/pdf-export", tags=["pdf-export"])


def _service(request: Request) -> PDFExportApplication:
    return request.app.state.pdf_export


@router.get("/characters/{character_id}/sources")
def get_export_sources(character_id: str, request: Request) -> dict[str, object]:
    return _service(request).list_sources(character_id)


@router.post("")
def export_pdf(payload: PDFExportRequestDTO, request: Request) -> Response:
    artifact = _service(request).export(payload)
    ascii_name = "role-design.pdf"
    disposition = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(artifact.filename, safe='')}"
    )
    return Response(
        content=artifact.content,
        media_type="application/pdf",
        headers={"Content-Disposition": disposition, "Cache-Control": "no-store"},
    )


__all__ = ["router"]
