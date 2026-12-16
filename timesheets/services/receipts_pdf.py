"""Service-layer operations for receipts pdf workflows.

Business rules live here so views and commands can share the same behavior.
"""

import logging
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.pdfgen import canvas

logger = logging.getLogger(__name__)


def _add_text_page(pdf_writer, title, message):
    """Add readable notice pages without exposing internal exception details."""
    stream = BytesIO()
    styles = getSampleStyleSheet()
    story = [Paragraph(escape(title), styles['Heading1']), Spacer(1, 12)]
    for line in message.splitlines():
        story.append(Paragraph(escape(line) if line else '&#160;', styles['BodyText']))
    SimpleDocTemplate(stream, pagesize=letter).build(story)
    stream.seek(0)
    for page in PdfReader(stream).pages:
        pdf_writer.add_page(page)


def _add_image_receipt_page(pdf_writer, receipt, receipt_bytes):
    """Internal helper used to add image receipt page."""
    stream = BytesIO()
    page = canvas.Canvas(stream, pagesize=letter)
    width, height = letter

    page.setFont("Helvetica-Bold", 12)
    page.drawString(36, height - 36, receipt.filename())

    if receipt.description:
        page.setFont("Helvetica", 9)
        page.drawString(36, height - 52, receipt.description[:120])

    image = ImageReader(BytesIO(receipt_bytes))
    image_width, image_height = image.getSize()

    max_width = width - 72
    max_height = height - 100
    scale = min(max_width / image_width, max_height / image_height)

    draw_width = image_width * scale
    draw_height = image_height * scale
    x = (width - draw_width) / 2
    y = 36

    page.drawImage(
        image,
        x,
        y,
        width=draw_width,
        height=draw_height,
        preserveAspectRatio=True,
        anchor="c",
    )

    page.showPage()
    page.save()
    stream.seek(0)

    pdf_writer.add_page(PdfReader(stream).pages[0])


def build_receipts_pdf_bytes(timesheet):
    """Return a combined PDF with explicit notices for unavailable receipts."""
    receipts = list(timesheet.receipts.all().order_by("uploaded_at", "pk"))
    pdf_writer = PdfWriter()
    failures = []

    if not receipts:
        _add_text_page(
            pdf_writer,
            "No receipts",
            f"No receipts have been uploaded for timesheet week {timesheet.week_start}.",
        )

    for receipt in receipts:
        filename = receipt.filename()
        extension = Path(filename).suffix.lower()
        reason = None
        try:
            with receipt.file.open("rb") as receipt_file:
                receipt_bytes = receipt_file.read()

            # Validate each receipt independently before adding it to the packet.
            receipt_writer = PdfWriter()
            if extension == ".pdf":
                receipt_pdf = PdfReader(BytesIO(receipt_bytes))
                if not len(receipt_pdf.pages):
                    raise ValueError("Receipt PDF has no pages")
                for page in receipt_pdf.pages:
                    receipt_writer.add_page(page)
            elif extension in {".png", ".jpg", ".jpeg", ".webp"}:
                _add_image_receipt_page(receipt_writer, receipt, receipt_bytes)
            else:
                reason = "Unsupported receipt file format. Download the original from the timesheet."

            if reason is None:
                validated = BytesIO()
                receipt_writer.write(validated)
                validated.seek(0)
                for page in PdfReader(validated).pages:
                    pdf_writer.add_page(page)
        except FileNotFoundError:
            reason = "The stored receipt file is missing. Contact your administrator."
            logger.warning("Missing receipt: timesheet=%s receipt=%s", timesheet.pk, receipt.pk, exc_info=True)
        except Exception:
            reason = "The receipt could not be read or embedded. Contact your administrator."
            logger.exception("Receipt PDF error: timesheet=%s receipt=%s", timesheet.pk, receipt.pk)

        if reason is not None:
            failures.append((filename, reason))
            _add_text_page(
                pdf_writer,
                f"Receipt unavailable: {filename}",
                f"WARNING: This receipt was not fully included in the combined PDF.\n\n{reason}",
            )

    if failures:
        summary = PdfWriter()
        _add_text_page(
            summary,
            "WARNING: Incomplete receipt packet",
            f"Timesheet week: {timesheet.week_start}\n"
            f"{len(failures)} of {len(receipts)} receipt file(s) could not be fully included.\n\n"
            + "\n".join(f"{filename}: {reason}" for filename, reason in failures),
        )
        for page in pdf_writer.pages:
            summary.add_page(page)
        pdf_writer = summary

    output = BytesIO()
    pdf_writer.write(output)
    return output.getvalue()


def receipts_pdf_filename(timesheet):
    """Provide the receipts pdf filename operation used by the application service layer."""
    employee = timesheet.employee
    full_name = employee.get_full_name().strip()

    if full_name:
        initials = "".join(part[0].upper() for part in full_name.split() if part)
    else:
        initials = employee.get_username()[:2].upper()

    return f"{initials}_{timesheet.week_start:%Y%m%d}_receipts.pdf"
