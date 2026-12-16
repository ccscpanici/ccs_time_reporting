"""HTTP request handlers for this Django application.

Views coordinate permissions, forms, service-layer operations, messages, and responses.
"""

import logging
import threading
import tempfile
import zipfile
import shutil
import re
from datetime import date, timedelta
from pathlib import Path
from django.contrib import messages
from django.core.files import File
from django.core import signing
from django.core.signing import BadSignature, SignatureExpired
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import Coalesce
from .forms import ActiveProjectForm, JobForm, JobListImportForm, TimesheetBulkZipImportForm, TimesheetCreateForm, TimesheetDeleteForm, TimesheetImportForm, TimesheetReopenForm, TimesheetRejectForm, TimesheetSubmitForm, TimesheetReopenRequestForm
from .models import ActiveProject, BulkImportJob, DescriptionPrefix, Expense, Job, JobListImport, MileageRate, OvernightRate, PartEntry, TimeEntry, Timesheet, TimesheetReceipt, TimesheetSubmissionArtifact, WorkCode, TimesheetImport, TimesheetReopenRequest, EmailJob
from .services.deletion import delete_or_void_timesheet
from .services.grid import build_timesheet_grid, is_blank_row
from .services.helpers import as_decimal
from .services.importer import find_invalid_time_entry_job_numbers, import_timesheet_upload, valid_time_entry_job_qs
from .services.job_importer import apply_job_import, preview_job_import
from .services.email_queue import queue_email_job
from .services.receipts_pdf import build_receipts_pdf_bytes, receipts_pdf_filename
from .services.submission import create_timesheet_artifact, submit_timesheet
from .services.work_code_validation import (
    MissingWorkCodeError, missing_work_code_entries, validate_timesheet_work_codes,
)
from .services.status import approve_timesheet, mark_timesheet_exported_to_quickbooks, mark_timesheet_invoiced, reopen_timesheet, reject_timesheet
from .services.exporter import TEMPLATE_PATH, _write_employee_header, build_submission_attachment
from openpyxl import load_workbook
from io import BytesIO
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from .permissions import can_approve_timesheet, can_view_timesheet, is_business_admin, is_management_staff, is_project_manager, is_supervisor
from django.views.decorators.http import require_POST, require_http_methods
from timesheets.services.history import build_timesheet_history
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

def _job_number_sort_key(job):
    """Return a numeric-aware sort key for CCS job numbers.

    Examples:
    26003S-162 sorts near other 26003 jobs, above 26002 jobs.
    SCL2603 sorts inside 2026 because Job.year is already inferred as 2026,
    and its numeric portion is used for ordering within the year.
    """
    raw = (job.job_number or "").upper().strip()
    numbers = [int(value) for value in re.findall(r"\d+", raw)]
    primary = numbers[0] if numbers else -1
    suffix = numbers[-1] if len(numbers) > 1 else -1
    return (job.year or 0, primary, suffix, raw)


def _hours_for_job_number(job_number):
    """Return total non-voided timesheet hours matching a job number."""
    job_number = (job_number or "").strip()
    if not job_number:
        return 0

    result = TimeEntry.objects.filter(
        Q(job_number__iexact=job_number) | Q(job__job_number__iexact=job_number),
        timesheet__deleted_at__isnull=True,
    ).exclude(
        timesheet__status=Timesheet.Status.VOID,
    ).aggregate(
        total_hours=Coalesce(
            Sum(
                ExpressionWrapper(
                    F("regular_hours") + F("overtime_hours") + F("doubletime_hours"),
                    output_field=DecimalField(max_digits=10, decimal_places=2),
                )
            ),
            0,
            output_field=DecimalField(max_digits=10, decimal_places=2),
        )
    )

    return result["total_hours"] or 0


def _user_initials(user):
    """Build or validate internal data used by the user initials workflow."""
    full_name = user.get_full_name().strip()
    if full_name:
        return "".join(part[0].upper() for part in full_name.split() if part)
    return user.username[:2].upper()


def _add_text_page(pdf_writer, title, message):
    """Build or validate internal data used by the add text page workflow."""
    stream = BytesIO()
    page = canvas.Canvas(stream, pagesize=letter)
    width, height = letter

    page.setFont("Helvetica-Bold", 14)
    page.drawString(72, height - 72, title)

    page.setFont("Helvetica", 10)
    text = page.beginText(72, height - 100)
    for line in message.splitlines():
        text.textLine(line)
    page.drawText(text)

    page.showPage()
    page.save()
    stream.seek(0)

    pdf_writer.add_page(PdfReader(stream).pages[0])


def _add_image_receipt_page(pdf_writer, receipt, receipt_bytes):
    """Build or validate internal data used by the add image receipt page workflow."""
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



def _safe_zip_members(zip_file):
    """Return safe XLSX members from a ZIP file.

    Skips directories, hidden Excel temp files, non-xlsx files, and unsafe paths.
    """
    members = []
    for member in zip_file.infolist():
        name = member.filename

        if member.is_dir():
            continue

        normalized = name.replace("\\", "/")
        filename = Path(normalized).name

        if not filename:
            continue

        if filename.startswith("~$"):
            continue

        if not filename.lower().endswith(".xlsx"):
            continue

        path = Path(normalized)

        if path.is_absolute() or ".." in path.parts:
            continue

        members.append(member)

    return members



@transaction.atomic
def _apply_bulk_import_status(
    timesheet, user, *, mark_submitted=False, mark_approved=False, historical_import=False,
):
    """Apply optional imported status; only the server's historical command may bypass the new rule."""
    if not mark_submitted and not mark_approved:
        return timesheet

    timesheet = Timesheet.objects.select_for_update().get(pk=timesheet.pk)
    if not timesheet.can_submit:
        raise ValueError("Only editable imported timesheets can change submission status.")
    if not historical_import:
        validate_timesheet_work_codes(timesheet)

    now = timezone.now()
    update_fields = ["status", "updated_at"]

    if mark_submitted or mark_approved:
        timesheet.status = Timesheet.Status.SUBMITTED
        timesheet.submitted_at = now
        timesheet.submitted_by = user
        update_fields.extend(["submitted_at", "submitted_by"])

    if mark_approved:
        timesheet.status = Timesheet.Status.APPROVED
        timesheet.approved_at = now
        timesheet.approved_by = user
        update_fields.extend(["approved_at", "approved_by"])

    timesheet.save(update_fields=update_fields)
    return timesheet



def _run_bulk_import_job(job_id, mark_submitted=False, mark_approved=False):
    """Build or validate internal data used by the run bulk import job workflow."""
    job = BulkImportJob.objects.get(pk=job_id)
    job.status = "running"
    job.save(update_fields=["status"])

    results = []

    try:
        with zipfile.ZipFile(job.uploaded_zip.path) as archive:
            members = _safe_zip_members(archive)
            job.total_files = len(members)
            job.save(update_fields=["total_files"])

            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_path = Path(tmp_dir)

                for member in members:
                    original_name = Path(member.filename.replace("\\", "/")).name
                    result = {
                        "filename": original_name,
                        "status": "pending",
                        "message": "",
                    }

                    try:
                        extract_path = tmp_path / original_name

                        with archive.open(member) as source, open(extract_path, "wb") as target:
                            shutil.copyfileobj(source, target)

                        with open(extract_path, "rb") as workbook_file:
                            upload = TimesheetImport(employee=job.employee)
                            upload.uploaded_file.save(original_name, File(workbook_file), save=True)

                        # Historical bulk imports that are immediately marked
                        # submitted/approved may reference inactive jobs. The job
                        # must still exist; only Draft imports require it to be active.
                        require_active_jobs = not (mark_submitted or mark_approved)

                        with transaction.atomic():
                            timesheet = import_timesheet_upload(
                                upload,
                                require_active_jobs=require_active_jobs,
                            )
                            result["status"] = "imported"
                            result["message"] = upload.message or f"Imported week of {timesheet.week_start}."
                            try:
                                _apply_bulk_import_status(
                                    timesheet,
                                    job.employee,
                                    mark_submitted=mark_submitted,
                                    mark_approved=mark_approved,
                                )
                            except MissingWorkCodeError as exc:
                                # Keep the successfully imported hours as a draft.
                                # Neither web import option may bypass submission validation.
                                result["message"] += f" Kept as Draft. {exc}"

                        job.imported_files += 1

                    except Exception as exc:
                        result["status"] = "failed"
                        result["message"] = str(exc)
                        job.failed_files += 1

                    results.append(result)
                    job.processed_files += 1
                    job.results_json = results
                    job.save(update_fields=["processed_files", "imported_files", "failed_files", "results_json"])

        job.status = "completed"
        job.completed_at = timezone.now()
        job.results_json = results
        job.save(update_fields=["status", "completed_at", "results_json"])

    except Exception as exc:
        job.status = "failed"
        job.results_json = [{"status":"failed","message":str(exc)}]
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "results_json", "completed_at"])


def sunday_for(d):
    # Company timesheet weeks start on Sunday.
    """Handle the sunday for request and enforce the workflow rules for this operation."""
    return d - timedelta(days=(d.weekday() + 1) % 7)



def _timesheet_download_initials(timesheet):
    """Build or validate internal data used by the timesheet download initials workflow."""
    user = timesheet.employee
    initials = (
        f"{(user.first_name or '')[:1]}"
        f"{(user.last_name or '')[:1]}"
    ).upper()

    if not initials.strip():
        initials = user.get_username()[:2].upper()

    return initials


def _timesheet_download_base_filename(timesheet):
    """Build or validate internal data used by the timesheet download base filename workflow."""
    return f"{timesheet.week_start:%Y%m%d}_{_timesheet_download_initials(timesheet)}"


def _build_timesheet_package_bytes(timesheet):
    """Build the standard ZIP package for a timesheet without saving artifacts.

    Normal timesheets include Excel, PDF, and a separate receipts PDF. If the
    timesheet exceeds the Excel template row limit, the ZIP still downloads and
    contains the PDF and receipts PDF.
    """
    base_filename = _timesheet_download_base_filename(timesheet)
    zip_buffer = BytesIO()

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        if timesheet.can_export_excel:
            excel_path = Path(
                build_submission_attachment(
                    timesheet,
                    Timesheet.ExportFormat.EXCEL,
                )
            )
            zip_file.writestr(
                f"{base_filename}.xlsx",
                excel_path.read_bytes(),
            )

        pdf_path = Path(
            build_submission_attachment(
                timesheet,
                Timesheet.ExportFormat.PDF,
            )
        )
        zip_file.writestr(
            f"{base_filename}.pdf",
            pdf_path.read_bytes(),
        )

        receipts_pdf_bytes = build_receipts_pdf_bytes(timesheet)
        zip_file.writestr(
            f"{base_filename}_Receipts.pdf",
            receipts_pdf_bytes,
        )

    return zip_buffer.getvalue()

def attachment_response(artifact):
    """Return a saved submission artifact as a real browser download."""

    timesheet = artifact.timesheet
    suffix = Path(artifact.file.name).suffix.lower()
    filename = f"{_timesheet_download_base_filename(timesheet)}{suffix}"

    if suffix == ".pdf":
        content_type = "application/pdf"
    elif suffix == ".xlsx":
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content_type = "application/octet-stream"

    # Prefer FileResponse from the storage path. It is the most reliable way to
    # make browsers treat this as a downloaded file instead of an HTML response.
    try:
        response = FileResponse(
            artifact.file.open("rb"),
            as_attachment=True,
            filename=filename,
            content_type=content_type,
        )
    except Exception:
        # Some storage backends do not support a direct file handle. Fall back to
        # reading bytes while still forcing attachment headers.
        with artifact.file.open("rb") as file_obj:
            file_bytes = file_obj.read()
        response = HttpResponse(file_bytes, content_type=content_type)
        response["Content-Length"] = str(len(file_bytes))
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def get_timesheet_for_request_user(request, pk):
    """Handle the get timesheet for request user request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(
        Timesheet.objects.select_related("employee", "employee__employee_profile"),
        pk=pk,
        deleted_at__isnull=True,
    )
    if not can_view_timesheet(request.user, timesheet):
        raise Http404()
    return timesheet


@login_required
def timesheet_list(request):
    """Handle the timesheet list request and enforce the workflow rules for this operation."""
    timesheet_qs = (
        Timesheet.objects.filter(
            employee=request.user,
            deleted_at__isnull=True,
        )
        .annotate(
            total_hours=Coalesce(
                Sum(
                    ExpressionWrapper(
                        F("entries__regular_hours")
                        + F("entries__overtime_hours")
                        + F("entries__doubletime_hours"),
                        output_field=DecimalField(max_digits=8, decimal_places=2),
                    )
                ),
                0,
                output_field=DecimalField(max_digits=8, decimal_places=2),
            )
        )
        .order_by("-week_start", "-created_at")
    )

    paginator = Paginator(timesheet_qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(request, "timesheets/list.html", {
        "timesheets": page_obj,
        "page_obj": page_obj,
    })

@login_required
def supervisor_timesheet_history(request):
    """Read-only history of previously submitted timesheets for assigned staff."""
    if not is_supervisor(request.user):
        raise Http404()

    from django.contrib.auth import get_user_model
    User = get_user_model()
    managed = is_management_staff(request.user) or is_business_admin(request.user)
    employees = User.objects.filter(employee_profile__isnull=False)
    if not managed:
        employees = employees.filter(employee_profile__supervisor=request.user)
    employees = employees.order_by("last_name", "first_name", "username")

    sheets = Timesheet.objects.filter(
        deleted_at__isnull=True,
        submitted_at__isnull=False,
        employee__in=employees,
    ).select_related("employee")

    employee_id = request.GET.get("employee", "").strip()
    status = request.GET.get("status", "").strip()
    start = request.GET.get("start", "").strip()
    end = request.GET.get("end", "").strip()
    if employee_id:
        if employee_id.isdecimal():
            sheets = sheets.filter(employee_id=int(employee_id))
        else:
            sheets = sheets.none()
    allowed_statuses = {value for value, _ in Timesheet.Status.choices}
    if status in allowed_statuses:
        sheets = sheets.filter(status=status)
    for raw, lookup in ((start, "week_start__gte"), (end, "week_start__lte")):
        if raw:
            try:
                parsed = date.fromisoformat(raw)
            except ValueError:
                continue
            sheets = sheets.filter(**{lookup: parsed})

    sheets = sheets.order_by("-week_start", "employee__last_name", "employee__first_name", "-pk")
    page_obj = Paginator(sheets, 25).get_page(request.GET.get("page"))
    filters = request.GET.copy()
    filters.pop("page", None)
    return render(request, "timesheets/supervisor_history.html", {
        "timesheets": page_obj,
        "page_obj": page_obj,
        "employees": employees,
        "statuses": Timesheet.Status.choices,
        "selected_employee": employee_id,
        "selected_status": status,
        "start": start,
        "end": end,
        "filter_query": filters.urlencode(),
    })


@login_required
def timesheet_downloads(request):
    """List and filter the current user's timesheets for batch download."""
    timesheets = (
        Timesheet.objects.filter(
            employee=request.user,
            deleted_at__isnull=True,
        )
        .annotate(
            total_hours=Coalesce(
                Sum(
                    ExpressionWrapper(
                        F("entries__regular_hours")
                        + F("entries__overtime_hours")
                        + F("entries__doubletime_hours"),
                        output_field=DecimalField(
                            max_digits=8,
                            decimal_places=2,
                        ),
                    )
                ),
                0,
                output_field=DecimalField(
                    max_digits=8,
                    decimal_places=2,
                ),
            )
        )
        .order_by("-week_start", "-created_at")
    )

    start_date = (request.GET.get("start_date") or "").strip()
    end_date = (request.GET.get("end_date") or "").strip()

    if start_date:
        try:
            start_date_value = date.fromisoformat(start_date)
            timesheets = timesheets.filter(week_start__gte=start_date_value)
        except ValueError:
            messages.error(request, "Invalid start date.")
            start_date = ""

    if end_date:
        try:
            end_date_value = date.fromisoformat(end_date)
            timesheets = timesheets.filter(week_start__lte=end_date_value)
        except ValueError:
            messages.error(request, "Invalid end date.")
            end_date = ""

    return render(
        request,
        "timesheets/downloads.html",
        {
            "timesheets": timesheets,
            "start_date": start_date,
            "end_date": end_date,
        },
    )


@login_required
@require_POST
def timesheet_batch_download(request):
    """Validate a batch selection and redirect to a short-lived GET download URL."""
    selected_ids = request.POST.getlist("timesheet_ids")
    if not selected_ids:
        messages.error(request, "Select at least one timesheet to download.")
        return redirect("timesheet_downloads")

    selected_timesheets = list(
        Timesheet.objects.filter(
            employee=request.user,
            deleted_at__isnull=True,
            pk__in=selected_ids,
        )
        .select_related("employee")
        .order_by("week_start", "pk")
    )

    if not selected_timesheets:
        messages.error(request, "No valid timesheets were selected.")
        return redirect("timesheet_downloads")

    payload = {
        "user_id": request.user.pk,
        "timesheet_ids": [timesheet.pk for timesheet in selected_timesheets],
    }
    token = signing.dumps(
        payload,
        salt="timesheets.batch-download",
        compress=True,
    )

    download_url = reverse("timesheet_batch_download_file")
    return redirect(f"{download_url}?{urlencode({'token': token})}")


@login_required
@require_http_methods(["GET", "HEAD"])
def timesheet_batch_download_file(request):
    """Return a batch ZIP from a short-lived, user-bound signed download token."""
    token = (request.GET.get("token") or "").strip()
    if not token:
        raise Http404("Download token is missing.")

    try:
        payload = signing.loads(
            token,
            salt="timesheets.batch-download",
            max_age=600,
        )
    except (BadSignature, SignatureExpired):
        raise Http404("Download link is invalid or has expired.")

    if payload.get("user_id") != request.user.pk:
        raise Http404("Download link is not valid for this user.")

    selected_ids = payload.get("timesheet_ids") or []
    if not selected_ids:
        raise Http404("No timesheets were selected.")

    selected_timesheets = list(
        Timesheet.objects.filter(
            employee=request.user,
            deleted_at__isnull=True,
            pk__in=selected_ids,
        )
        .select_related("employee")
        .order_by("week_start", "pk")
    )

    # Every ID in the signed selection must still belong to the current user
    # and still be available. Do not silently return a partial archive.
    if len(selected_timesheets) != len(set(selected_ids)):
        raise Http404("One or more selected timesheets are no longer available.")

    outer_buffer = BytesIO()

    try:
        with zipfile.ZipFile(outer_buffer, "w", zipfile.ZIP_DEFLATED) as outer_zip:
            for timesheet in selected_timesheets:
                package_bytes = _build_timesheet_package_bytes(timesheet)
                package_name = f"{_timesheet_download_base_filename(timesheet)}.zip"
                outer_zip.writestr(package_name, package_bytes)
    except Exception as exc:
        return HttpResponse(
            f"Timesheet download failed: {exc}",
            status=500,
            content_type="text/plain; charset=utf-8",
        )

    first_week = selected_timesheets[0].week_start
    last_week = selected_timesheets[-1].week_start

    if first_week == last_week:
        filename = f"Timesheets_{first_week:%Y%m%d}.zip"
    else:
        filename = f"Timesheets_{first_week:%Y%m%d}_{last_week:%Y%m%d}.zip"

    zip_bytes = outer_buffer.getvalue()
    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Length"] = str(len(zip_bytes))
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response

@login_required
def timesheet_create(request):
    """Handle the timesheet create request and enforce the workflow rules for this operation."""
    initial = {"week_start": sunday_for(date.today()), "entries_per_day": 5}
    if request.method == "POST":
        form = TimesheetCreateForm(request.POST)
        if form.is_valid():
            week_start = form.cleaned_data["week_start"]
            entries_per_day = form.cleaned_data["entries_per_day"]

            timesheet, created = Timesheet.objects.get_or_create(
                employee=request.user,
                week_start=week_start,
                defaults={
                    "entries_per_day": entries_per_day,
                    "template_entries_per_day": 5,
                    "mileage_rate": MileageRate.rate_for_date(week_start),
                    "overnight_rate": OvernightRate.rate_for_date(week_start),
                    "status": Timesheet.Status.DRAFT,
                },
            )

            if not created and timesheet.deleted_at is not None:
                # Re-open a soft-deleted draft for this week instead of failing on the unique constraint.
                timesheet.deleted_at = None
                timesheet.deleted_by = None
                timesheet.delete_reason = ""
                timesheet.status = Timesheet.Status.DRAFT
                timesheet.entries_per_day = entries_per_day
                timesheet.save(update_fields=[
                    "deleted_at",
                    "deleted_by",
                    "delete_reason",
                    "status",
                    "entries_per_day",
                    "updated_at",
                ])
                created = True

            if created:
                messages.success(request, f"Created timesheet for week of {timesheet.week_start:%m/%d/%Y}.")
            else:
                messages.info(request, f"Opened existing timesheet for week of {timesheet.week_start:%m/%d/%Y}.")

            return redirect("timesheet_edit", pk=timesheet.pk)
    else:
        form = TimesheetCreateForm(initial=initial)
    return render(request, "timesheets/create.html", {"form": form})


@login_required
def timesheet_detail(request, pk):
    """Handle the timesheet detail request and enforce the workflow rules for this operation."""
    timesheet = get_timesheet_for_request_user(request, pk)
    template = "timesheets/detail.html" if timesheet.employee_id == request.user.id else "timesheets/supervisor_review.html"
    return render(request, template, _timesheet_review_context(request, timesheet))


@login_required
def timesheet_supervisor_review(request, pk):
    """Dedicated supervisor/management review for previously submitted timesheets."""
    if not is_supervisor(request.user) and not is_business_admin(request.user):
        raise Http404()
    timesheet = get_timesheet_for_request_user(request, pk)
    if timesheet.submitted_at is None:
        raise Http404()
    return render(
        request,
        "timesheets/supervisor_review.html",
        _timesheet_review_context(request, timesheet),
    )


def _timesheet_review_context(request, timesheet):
    """Build shared read-only data for employee and supervisor timesheet views."""
    grid = build_timesheet_grid(timesheet)
    weekly_total_hours = sum(day["total_hours"] for day in grid)

    # Read saved reimbursement amounts, never recalculate mileage using a rate.
    # This is especially important for approved and invoiced timesheets.
    expense_fields = (
        "mileage", "per_diem_food", "air_fare", "hotel",
        "tolls_parking", "rental_car_fuel", "business_meals", "other_expense",
    )
    weekly_expenses = {field: Decimal("0.00") for field in expense_fields}
    weekly_expenses["miles"] = Decimal("0.00")
    for day in grid:
        for row in day["rows"]:
            entry = row.get("entry")
            expense = getattr(entry, "expense", None) if entry is not None else None
            if expense is None:
                continue
            weekly_expenses["miles"] += expense.miles or Decimal("0.00")
            for field in expense_fields:
                saved_money = getattr(expense, field, None)
                weekly_expenses[field] += (
                    saved_money.amount if saved_money is not None else Decimal("0.00")
                )
    weekly_expenses["total"] = sum(
        (weekly_expenses[field] for field in expense_fields), Decimal("0.00")
    )

    history = build_timesheet_history(timesheet)
    
    pending_reopen_request = TimesheetReopenRequest.objects.filter(
        timesheet=timesheet,
        status="pending",
    ).first()

    return {
        "timesheet": timesheet,
        "grid": grid,
        "weekly_expenses": weekly_expenses,
        "can_approve_this_timesheet": can_approve_timesheet(request.user, timesheet),
        "weekly_total_hours": weekly_total_hours,
        "missing_work_code_entries": (
            missing_work_code_entries(timesheet)
            if timesheet.can_submit and timesheet.employee_id == request.user.pk else []
        ),
        "pending_reopen_request": pending_reopen_request,
        "history": history,
    }


def _job_options_for_timesheet_forms():
    """Build or validate internal data used by the job options for timesheet forms workflow."""
    jobs = valid_time_entry_job_qs().order_by("job_number")
    return [
        {
            "job_number": job.job_number,
            "label": job.search_display,
            "status": job.job_status or Job.STATUS_UNKNOWN,
            "warning": job.requires_time_entry_warning,
        }
        for job in jobs
    ]


def _posted_time_rows(request, timesheet, work_date):
    """Build or validate internal data used by the posted time rows workflow."""
    day_key = work_date.isoformat()
    rows = []
    for row_order in range(1, timesheet.entries_per_day + 1):
        prefix = f"entry_{day_key}_{row_order}"
        rows.append((row_order, prefix, {
            "job_number": request.POST.get(f"{prefix}_job_number", "").strip(),
            "work_code": request.POST.get(f"{prefix}_work_code"),
            "regular_hours": request.POST.get(f"{prefix}_regular_hours"),
            "overtime_hours": request.POST.get(f"{prefix}_overtime_hours"),
            "doubletime_hours": request.POST.get(f"{prefix}_doubletime_hours"),
            "description": request.POST.get(f"{prefix}_description", "").strip(),
            "description_prefix_id": request.POST.get(f"{prefix}_description_prefix", "").strip(),
        }))
    return rows


def _validate_timesheet_jobs_from_post(request, timesheet, work_dates):
    """Build or validate internal data used by the validate timesheet jobs from post workflow."""
    errors = []
    for work_date in work_dates:
        for row_order, _prefix, row in _posted_time_rows(request, timesheet, work_date):
            job_number = row["job_number"]
            if not job_number:
                continue
            if not valid_time_entry_job_qs().filter(job_number__iexact=job_number).exists():
                errors.append(
                    f"{work_date:%m/%d/%Y} row {row_order}: Job '{job_number}' is not available for time entry. Leave Project / Job blank for internal work, or select an available job."
                )
    return errors

def _validate_timesheet_hours_from_post(request, timesheet, work_dates):
    """Validate posted Regular/OT/DT hours without restricting decimal precision."""
    errors = []

    for work_date in work_dates:
        day_key = work_date.isoformat()

        for row_order in range(1, timesheet.entries_per_day + 1):
            prefix = f"entry_{day_key}_{row_order}"

            hour_fields = (
                ("Regular", request.POST.get(f"{prefix}_regular_hours")),
                ("OT", request.POST.get(f"{prefix}_overtime_hours")),
                ("DT", request.POST.get(f"{prefix}_doubletime_hours")),
            )

            for label, value in hour_fields:
                if value in (None, ""):
                    continue

                try:
                    hours = Decimal(value)
                except (InvalidOperation, ValueError):
                    errors.append(
                        f"{work_date:%m/%d/%Y} row {row_order}: "
                        f"{label} hours must be a valid number."
                    )
                    continue

                if not hours.is_finite():
                    errors.append(
                        f"{work_date:%m/%d/%Y} row {row_order}: "
                        f"{label} hours must be a valid number."
                    )
                    continue

                if hours < Decimal("0") or hours > Decimal("24"):
                    errors.append(
                        f"{work_date:%m/%d/%Y} row {row_order}: "
                        f"{label} hours must be between 0 and 24."
                    )

    return errors


def _validate_description_prefixes_from_post(request, timesheet, work_dates):
    """Reject unknown/inactive prefix selections before saving any entries."""
    errors = []
    for work_date in work_dates:
        for row_order, _prefix, row in _posted_time_rows(request, timesheet, work_date):
            selected = row["description_prefix_id"]
            if not selected:
                continue
            existing = TimeEntry.objects.filter(
                timesheet=timesheet, work_date=work_date, row_order=row_order
            ).values_list("description_prefix_id", flat=True).first()
            valid = DescriptionPrefix.objects.filter(pk=selected, active=True).exists() if selected.isdecimal() else False
            if not valid and str(existing or "") != selected:
                errors.append(
                    f"{work_date:%m/%d/%Y} row {row_order}: Select an active description prefix."
                )
    return errors


def _save_timesheet_day_from_post(request, timesheet, work_date):
    """Save one date's time, expense, and parts rows from a posted timesheet form."""
    day_key = work_date.isoformat()
    overnight_stay = request.POST.get(f"overnight_{day_key}") == "on"

    for row_order in range(1, timesheet.entries_per_day + 1):
        prefix = f"entry_{day_key}_{row_order}"

        row = {
            "job_number": request.POST.get(f"{prefix}_job_number", "").strip(),
            "work_code": request.POST.get(f"{prefix}_work_code"),
            "regular_hours": request.POST.get(f"{prefix}_regular_hours"),
            "overtime_hours": request.POST.get(f"{prefix}_overtime_hours"),
            "doubletime_hours": request.POST.get(f"{prefix}_doubletime_hours"),
            "description": request.POST.get(f"{prefix}_description", "").strip(),
            "description_prefix_id": request.POST.get(f"{prefix}_description_prefix", "").strip(),
        }

        expense_row = {
            "miles": request.POST.get(f"{prefix}_expense_miles"),
            "per_diem_food": request.POST.get(f"{prefix}_expense_per_diem_food"),
            "air_fare": request.POST.get(f"{prefix}_expense_air_fare"),
            "hotel": request.POST.get(f"{prefix}_expense_hotel"),
            "tolls_parking": request.POST.get(f"{prefix}_expense_tolls_parking"),
            "rental_car_fuel": request.POST.get(f"{prefix}_expense_rental_car_fuel"),
            "business_meals": request.POST.get(f"{prefix}_expense_business_meals"),
            "other_expense": request.POST.get(f"{prefix}_expense_other_expense"),
            "explanation_of_expenses": request.POST.get(f"{prefix}_expense_explanation_of_expenses", "").strip(),
        }

        part_row = {
            "ee_stock_job_number": request.POST.get(f"{prefix}_part_ee_stock_job_number", "").strip(),
            "quantity": request.POST.get(f"{prefix}_part_quantity"),
            "part_description_part_number": request.POST.get(f"{prefix}_part_description_part_number", "").strip(),
            "additional_notes_for_customer": request.POST.get(f"{prefix}_part_additional_notes_for_customer", "").strip(),
            "reorder_part": request.POST.get(f"{prefix}_part_reorder_part") == "on",
        }

        qs = TimeEntry.objects.filter(
            timesheet=timesheet,
            work_date=work_date,
            row_order=row_order,
        )

        expense_is_blank = not any(expense_row.get(key) for key in expense_row)
        part_is_blank = not any([
            part_row["ee_stock_job_number"],
            part_row["quantity"],
            part_row["part_description_part_number"],
            part_row["additional_notes_for_customer"],
            part_row["reorder_part"],
        ])

        if is_blank_row(row) and expense_is_blank and part_is_blank:
            qs.delete()
            continue

        job = valid_time_entry_job_qs().filter(job_number__iexact=row["job_number"]).first() if row["job_number"] else None
        work_code = WorkCode.objects.filter(pk=row["work_code"]).first() if row["work_code"] else None

        entry, _created = TimeEntry.objects.update_or_create(
            timesheet=timesheet,
            work_date=work_date,
            row_order=row_order,
            defaults={
                "job_number": row["job_number"],
                "job": job,
                "work_code": work_code,
                "regular_hours": as_decimal(row["regular_hours"]),
                "overtime_hours": as_decimal(row["overtime_hours"]),
                "doubletime_hours": as_decimal(row["doubletime_hours"]),
                "overnight_stay": overnight_stay,
                "description": row["description"],
                "description_prefix_id": (row["description_prefix_id"] or None),
            },
        )

        if expense_is_blank:
            Expense.objects.filter(time_entry=entry).delete()
        else:
            Expense.objects.update_or_create(
                time_entry=entry,
                defaults={
                    "miles": as_decimal(expense_row["miles"]),
                    "per_diem_food": as_decimal(expense_row["per_diem_food"]),
                    "air_fare": as_decimal(expense_row["air_fare"]),
                    "hotel": as_decimal(expense_row["hotel"]),
                    "tolls_parking": as_decimal(expense_row["tolls_parking"]),
                    "rental_car_fuel": as_decimal(expense_row["rental_car_fuel"]),
                    "business_meals": as_decimal(expense_row["business_meals"]),
                    "other_expense": as_decimal(expense_row["other_expense"]),
                    "explanation_of_expenses": expense_row["explanation_of_expenses"],
                },
            )

        if part_is_blank:
            PartEntry.objects.filter(time_entry=entry).delete()
        else:
            PartEntry.objects.update_or_create(
                time_entry=entry,
                defaults={
                    "ee_stock_job_number": part_row["ee_stock_job_number"],
                    "quantity": as_decimal(part_row["quantity"]),
                    "part_description_part_number": part_row["part_description_part_number"],
                    "additional_notes_for_customer": part_row["additional_notes_for_customer"],
                    "reorder_part": part_row["reorder_part"],
                },
            )



@login_required
@transaction.atomic
def timesheet_edit(request, pk):
    """Handle the timesheet edit request and enforce the workflow rules for this operation."""
    # Serialize editable writes with the submission service's parent-row lock.
    sheets = Timesheet.objects.select_for_update() if request.method == "POST" else Timesheet.objects
    timesheet = get_object_or_404(sheets, pk=pk, employee=request.user, deleted_at__isnull=True)
    if not timesheet.can_edit:
        messages.error(request, "Only draft, rejected, or reopened timesheets can be edited.")
        return redirect(timesheet)

    work_codes = WorkCode.objects.filter(active=True).order_by("display_order", "code")

    if request.method == "POST":
        entries_per_day = int(request.POST.get("entries_per_day") or timesheet.entries_per_day or 5)
        timesheet.entries_per_day = max(5, min(entries_per_day, 25))
        timesheet.save(update_fields=["entries_per_day", "updated_at"])

        job_errors = _validate_timesheet_jobs_from_post(request, timesheet, timesheet.week_dates)
        hour_errors = _validate_timesheet_hours_from_post(request, timesheet, timesheet.week_dates)
        validation_errors = job_errors + hour_errors + _validate_description_prefixes_from_post(request, timesheet, timesheet.week_dates)

        if validation_errors:
            for error in validation_errors:
                messages.error(request, error)
            grid = build_timesheet_grid(timesheet)
            return render(request, "timesheets/edit.html", {
                "timesheet": timesheet,
                "grid": grid,
                "work_codes": work_codes,
                "description_prefixes": DescriptionPrefix.objects.filter(active=True).order_by("display_order", "code"),
                "job_options": _job_options_for_timesheet_forms(),
            })

        for work_date in timesheet.week_dates:
            _save_timesheet_day_from_post(request, timesheet, work_date)

        messages.success(request, "Timesheet saved.")
        return redirect("timesheet_edit", pk=timesheet.pk)

    grid = build_timesheet_grid(timesheet)
    return render(request, "timesheets/edit.html", {
        "timesheet": timesheet,
        "grid": grid,
        "work_codes": work_codes,
                "description_prefixes": DescriptionPrefix.objects.filter(active=True).order_by("display_order", "code"),
        "job_options": _job_options_for_timesheet_forms(),
    })


@transaction.atomic
def _timesheet_day_entry(request, target_date, page_title):
    """Create/open a week timesheet and edit one target date."""
    week_start = sunday_for(target_date)

    timesheet, created = Timesheet.objects.select_for_update().get_or_create(
        employee=request.user,
        week_start=week_start,
        defaults={
            "entries_per_day": 5,
            "template_entries_per_day": 5,
            "mileage_rate": MileageRate.rate_for_date(week_start),
            "overnight_rate": OvernightRate.rate_for_date(week_start),
            "status": Timesheet.Status.DRAFT,
        },
    )

    if timesheet.deleted_at is not None:
        timesheet.deleted_at = None
        timesheet.deleted_by = None
        timesheet.delete_reason = ""
        timesheet.status = Timesheet.Status.DRAFT
        timesheet.save(update_fields=["deleted_at", "deleted_by", "delete_reason", "status", "updated_at"])

    if not timesheet.can_edit:
        messages.error(request, "This day's entries cannot be edited because the timesheet is locked.")
        return redirect(timesheet)

    work_codes = WorkCode.objects.filter(active=True).order_by("display_order", "code")

    if request.method == "POST":
        entries_per_day = int(request.POST.get("entries_per_day") or timesheet.entries_per_day or 5)
        timesheet.entries_per_day = max(5, min(entries_per_day, 25))
        timesheet.save(update_fields=["entries_per_day", "updated_at"])

        job_errors = _validate_timesheet_jobs_from_post(request, timesheet, [target_date])
        hour_errors = _validate_timesheet_hours_from_post(request, timesheet, [target_date])
        validation_errors = job_errors + hour_errors + _validate_description_prefixes_from_post(request, timesheet, [target_date])

        if validation_errors:
            for error in validation_errors:
                messages.error(request, error)
            grid = build_timesheet_grid(timesheet)
            day_grid = next((day for day in grid if day["work_date"] == target_date), None)
            return render(
                request,
                "timesheets/today.html",
                {
                    "timesheet": timesheet,
                    "day": day_grid,
                    "today": target_date,
                    "page_title": page_title,
                    "save_button_label": "Save Yesterday" if "Yesterday" in page_title else "Save Today",
                    "work_codes": work_codes,
                "description_prefixes": DescriptionPrefix.objects.filter(active=True).order_by("display_order", "code"),
                    "job_options": _job_options_for_timesheet_forms(),
                },
            )

        _save_timesheet_day_from_post(request, timesheet, target_date)

        messages.success(request, f"{page_title} entries were saved.")
        return redirect(request.resolver_match.url_name)

    grid = build_timesheet_grid(timesheet)
    day_grid = next((day for day in grid if day["work_date"] == target_date), None)

    return render(
        request,
        "timesheets/today.html",
        {
            "timesheet": timesheet,
            "day": day_grid,
            "today": target_date,
            "page_title": page_title,
            "save_button_label": "Save Yesterday" if "Yesterday" in page_title else "Save Today",
            "work_codes": work_codes,
                "description_prefixes": DescriptionPrefix.objects.filter(active=True).order_by("display_order", "code"),
            "job_options": _job_options_for_timesheet_forms(),
        },
    )


@login_required
@require_POST
@transaction.atomic
def timesheet_autosave(request):
    """Handle the timesheet autosave request and enforce the workflow rules for this operation."""
    timesheet_id = request.POST.get("timesheet_id")

    if timesheet_id:
        timesheet = get_object_or_404(
            Timesheet.objects.select_for_update(),
            pk=timesheet_id,
            employee=request.user,
            deleted_at__isnull=True,
        )
        work_dates = timesheet.week_dates
    else:
        target_date = timezone.localdate()
        date_value = request.POST.get("work_date") or request.POST.get("date")

        if date_value:
            try:
                target_date = date.fromisoformat(date_value)
            except ValueError:
                return JsonResponse({"ok": False, "error": "Invalid work date."}, status=400)

        week_start = sunday_for(target_date)

        timesheet, created = Timesheet.objects.select_for_update().get_or_create(
            employee=request.user,
            week_start=week_start,
            defaults={
                "entries_per_day": 5,
                "template_entries_per_day": 5,
                "mileage_rate": MileageRate.rate_for_date(week_start),
                "overnight_rate": OvernightRate.rate_for_date(week_start),
                "status": Timesheet.Status.DRAFT,
            },
        )
        work_dates = [target_date]

    if not timesheet.can_edit:
        return JsonResponse({"ok": False, "error": "Timesheet is locked."}, status=403)

    entries_per_day = int(request.POST.get("entries_per_day") or timesheet.entries_per_day or 5)
    timesheet.entries_per_day = max(5, min(entries_per_day, 25))
    timesheet.save(update_fields=["entries_per_day", "updated_at"])

    job_errors = _validate_timesheet_jobs_from_post(request, timesheet, work_dates)
    hour_errors = _validate_timesheet_hours_from_post(request, timesheet, work_dates)
    validation_errors = job_errors + hour_errors + _validate_description_prefixes_from_post(request, timesheet, work_dates)

    if validation_errors:
        return JsonResponse({"ok": False, "errors": validation_errors}, status=400)

    for work_date in work_dates:
        _save_timesheet_day_from_post(request, timesheet, work_date)

    return JsonResponse({"ok": True})


@login_required
def timesheet_bulk_zip_upload(request):
    """Handle the timesheet bulk zip upload request and enforce the workflow rules for this operation."""
    if request.method == "POST":
        form = TimesheetBulkZipImportForm(request.POST, request.FILES)

        if form.is_valid():
            job = BulkImportJob.objects.create(
                employee=request.user,
                uploaded_zip=form.cleaned_data["zip_file"],
            )

            thread = threading.Thread(
                target=_run_bulk_import_job,
                args=(
                    job.pk,
                    form.cleaned_data.get("mark_submitted", False),
                    form.cleaned_data.get("mark_approved", False),
                ),
                daemon=True,
            )
            thread.start()

            return redirect("timesheet_bulk_zip_upload_status", job_pk=job.pk)
    else:
        form = TimesheetBulkZipImportForm()

    return render(request, "timesheets/bulk_zip_upload.html", {"form": form})



@login_required
def job_import(request):
    """Handle the job import request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can import jobs.")
        return redirect("job_list")

    if request.method == "POST":
        form = JobListImportForm(request.POST, request.FILES)
        if form.is_valid():
            import_record = form.save(commit=False)
            import_record.created_by = request.user
            import_record.original_filename = form.cleaned_data["uploaded_file"].name
            import_record.status = JobListImport.STATUS_PREVIEWED
            import_record.save()
            result = preview_job_import(import_record.uploaded_file.path)
            import_record.record_result(result)
            import_record.status = JobListImport.STATUS_FAILED if result.errors else JobListImport.STATUS_PREVIEWED
            import_record.save()
            return redirect("job_import_preview", pk=import_record.pk)
    else:
        form = JobListImportForm()

    imports = JobListImport.objects.select_related("created_by")[:10]
    return render(request, "timesheets/jobs/import.html", {"form": form, "imports": imports})


@login_required
def job_import_preview(request, pk):
    """Handle the job import preview request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can import jobs.")
        return redirect("job_list")

    import_record = get_object_or_404(JobListImport, pk=pk)
    unknown_leads = [line for line in import_record.unknown_leads.splitlines() if line]
    unknown_engineers = [line for line in import_record.unknown_engineers.splitlines() if line]
    errors = [line for line in import_record.error_message.splitlines() if line]

    return render(
        request,
        "timesheets/jobs/import_preview.html",
        {
            "import_record": import_record,
            "unknown_leads": unknown_leads,
            "unknown_engineers": unknown_engineers,
            "errors": errors,
        },
    )


@login_required
def job_import_apply(request, pk):
    """Handle the job import apply request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can import jobs.")
        return redirect("job_list")
    if request.method != "POST":
        return redirect("job_import_preview", pk=pk)

    import_record = get_object_or_404(JobListImport, pk=pk)
    result = apply_job_import(
        import_record.uploaded_file.path,
        user=request.user,
        source_name=import_record.original_filename,
    )
    import_record.record_result(result)
    import_record.status = JobListImport.STATUS_FAILED if result.errors else JobListImport.STATUS_APPLIED
    if not result.errors:
        import_record.applied_at = timezone.now()
    import_record.save()

    if result.errors:
        messages.error(request, "Job import failed. Review the errors below.")
        return redirect("job_import_preview", pk=import_record.pk)

    messages.success(request, f"Job import applied. Added {result.added}, updated {result.updated}, unchanged {result.unchanged}.")
    return redirect("job_list")



@login_required
def timesheet_bulk_zip_upload_status(request, job_pk):
    """Handle the timesheet bulk zip upload status request and enforce the workflow rules for this operation."""
    job = get_object_or_404(BulkImportJob, pk=job_pk, employee=request.user)
    return render(request, "timesheets/bulk_zip_upload_status.html", {"job": job})


@login_required
def timesheet_template_download(request):
    """Handle the timesheet template download request and enforce the workflow rules for this operation."""
    if not TEMPLATE_PATH.exists():
        raise Http404("Template workbook not found.")

    wb = load_workbook(TEMPLATE_PATH)
    ws = wb[wb.sheetnames[0]]

    class TempTS:
        """Provide temp ts behavior for this module."""
        pass

    temp = TempTS()
    temp.week_start = sunday_for(timezone.localdate())

    _write_employee_header(ws, request.user, temp)

    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)

    filename = f"Timesheet_Template_{temp.week_start:%Y%m%d}.xlsx"

    response = HttpResponse(
        stream.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def timesheet_today(request):
    """Handle the timesheet today request and enforce the workflow rules for this operation."""
    return _timesheet_day_entry(request, timezone.localdate(), "Today's Timesheet")


@login_required
def timesheet_yesterday(request):
    """Handle the timesheet yesterday request and enforce the workflow rules for this operation."""
    return _timesheet_day_entry(
        request,
        timezone.localdate() - timedelta(days=1),
        "Yesterday's Timesheet",
    )


@login_required
def job_list(request):
    """Handle the job list request and enforce the workflow rules for this operation."""
    query = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    active_filter = (request.GET.get("active") or "").strip()
    year_filter = (request.GET.get("year") or "").strip()

    current_year = timezone.localdate().year
    if not year_filter:
        year_filter = str(current_year)

    jobs = Job.objects.select_related("customer").all()

    if year_filter and year_filter != "all":
        try:
            jobs = jobs.filter(year=int(year_filter))
        except ValueError:
            year_filter = "all"

    if query:
        jobs = jobs.filter(
            Q(job_number__icontains=query)
            | Q(description__icontains=query)
            | Q(customer__name__icontains=query)
            | Q(customer_po__icontains=query)
            | Q(location__icontains=query)
            | Q(quote_number__icontains=query)
        )

    if status:
        jobs = jobs.filter(job_status=status)

    if active_filter == "active":
        jobs = jobs.filter(active=True)
    elif active_filter == "inactive":
        jobs = jobs.filter(active=False)

    sort_field = (request.GET.get("sort") or "job").strip()
    sort_dir = (request.GET.get("dir") or "desc").strip().lower()
    if sort_dir not in {"asc", "desc"}:
        sort_dir = "desc"

    sort_key_map = {
        "year": lambda job: (job.year or 0, _job_number_sort_key(job)),
        "month": lambda job: (job.job_month or 0, _job_number_sort_key(job)),
        "job": lambda job: _job_number_sort_key(job),
        "description": lambda job: ((job.description or "").lower(), _job_number_sort_key(job)),
        "customer": lambda job: (((job.customer.name if job.customer else "") or "").lower(), _job_number_sort_key(job)),
        "status": lambda job: ((job.job_status or "").lower(), _job_number_sort_key(job)),
        "invoice": lambda job: ((job.invoice_status or "").lower(), _job_number_sort_key(job)),
        "type": lambda job: ((job.work_type or "").lower(), _job_number_sort_key(job)),
        "available": lambda job: (job.active, _job_number_sort_key(job)),
    }
    if sort_field not in sort_key_map:
        sort_field = "job"

    jobs = sorted(jobs, key=sort_key_map[sort_field], reverse=(sort_dir == "desc"))

    def make_sort_link(field):
        """Handle the make sort link request and enforce the workflow rules for this operation."""
        params = request.GET.copy()
        params.pop("page", None)
        params["sort"] = field
        params["dir"] = "asc" if sort_field != field or sort_dir == "desc" else "desc"
        return params.urlencode()

    sort_links = {
        field: {
            "url": make_sort_link(field),
            "active": sort_field == field,
            "indicator": "▼" if sort_field == field and sort_dir == "desc" else ("▲" if sort_field == field else ""),
        }
        for field in sort_key_map
    }

    year_chip_params = request.GET.copy()
    year_chip_params.pop("year", None)
    year_chip_params.pop("page", None)
    year_chip_query = year_chip_params.urlencode()

    paginator = Paginator(jobs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    statuses = (
        Job.objects.exclude(job_status="")
        .order_by("job_status")
        .values_list("job_status", flat=True)
        .distinct()
    )
    available_years = (
        Job.objects.exclude(year__isnull=True)
        .order_by("-year")
        .values_list("year", flat=True)
        .distinct()
    )

    base_query = request.GET.copy()
    base_query.pop("page", None)
    page_query = base_query.urlencode()

    return render(
        request,
        "timesheets/jobs/list.html",
        {
            "page_obj": page_obj,
            "query": query,
            "status": status,
            "active_filter": active_filter,
            "year_filter": year_filter,
            "current_year": current_year,
            "available_years": available_years,
            "statuses": statuses,
            "page_query": page_query,
            "sort_links": sort_links,
            "sort_field": sort_field,
            "sort_dir": sort_dir,
            "year_chip_query": year_chip_query,
        },
    )


@login_required
def job_create(request):
    """Handle the job create request and enforce the workflow rules for this operation."""
    if request.method == "POST":
        form = JobForm(request.POST)
        if form.is_valid():
            job = form.save()
            messages.success(request, f"Job {job.job_number} created.")
            return redirect("job_list")
    else:
        form = JobForm(initial={"job_status": Job.STATUS_UNKNOWN, "active": True})

    return render(request, "timesheets/jobs/form.html", {"form": form, "job": None})


@login_required
def job_edit(request, pk):
    """Handle the job edit request and enforce the workflow rules for this operation."""
    job = get_object_or_404(Job, pk=pk)

    if request.method == "POST":
        form = JobForm(request.POST, instance=job)
        if form.is_valid():
            job = form.save()
            messages.success(request, f"Job {job.job_number} updated.")
            return redirect("job_list")
    else:
        form = JobForm(instance=job)

    return render(request, "timesheets/jobs/form.html", {"form": form, "job": job})



@login_required
def active_project_list(request):
    """Handle the active project list request and enforce the workflow rules for this operation."""
    if not is_project_manager(request.user):
        messages.error(request, "Only project managers can view active projects.")
        return redirect("timesheet_list")

    projects = ActiveProject.objects.filter(active=True).order_by("job_number")
    rows = []

    for project in projects:
        billed_hours = _hours_for_job_number(project.job_number)
        remaining_hours = project.budgeted_hours - billed_hours
        percent_used = 0

        if project.budgeted_hours:
            percent_used = billed_hours / project.budgeted_hours * 100

        rows.append({
            "project": project,
            "billed_hours": billed_hours,
            "remaining_hours": remaining_hours,
            "percent_used": percent_used,
        })

    return render(request, "timesheets/active_projects/list.html", {"rows": rows})



@login_required
def active_project_detail(request, pk):
    """Handle the active project detail request and enforce the workflow rules for this operation."""
    if not is_project_manager(request.user):
        messages.error(request, "Only project managers can view project statistics.")
        return redirect("timesheet_list")

    project = get_object_or_404(ActiveProject, pk=pk)

    entries = (
        TimeEntry.objects.filter(
            Q(job_number__iexact=project.job_number) | Q(job__job_number__iexact=project.job_number),
            timesheet__deleted_at__isnull=True,
        )
        .exclude(timesheet__status=Timesheet.Status.VOID)
        .select_related("timesheet", "timesheet__employee", "work_code")
        .order_by("work_date", "timesheet__employee__last_name", "timesheet__employee__first_name", "row_order")
    )

    employee_totals = {}
    detail_rows = []
    total_regular = 0
    total_overtime = 0
    total_doubletime = 0
    total_billed = 0

    for entry in entries:
        regular = entry.regular_hours or 0
        overtime = entry.overtime_hours or 0
        doubletime = entry.doubletime_hours or 0
        total = regular + overtime + doubletime

        total_regular += regular
        total_overtime += overtime
        total_doubletime += doubletime
        total_billed += total

        employee = entry.timesheet.employee
        employee_name = employee.get_full_name() or employee.get_username()

        if employee_name not in employee_totals:
            employee_totals[employee_name] = {
                "employee_name": employee_name,
                "regular_hours": 0,
                "overtime_hours": 0,
                "doubletime_hours": 0,
                "total_hours": 0,
            }

        employee_totals[employee_name]["regular_hours"] += regular
        employee_totals[employee_name]["overtime_hours"] += overtime
        employee_totals[employee_name]["doubletime_hours"] += doubletime
        employee_totals[employee_name]["total_hours"] += total

        detail_rows.append({
            "work_date": entry.work_date,
            "employee_name": employee_name,
            "regular_hours": regular,
            "overtime_hours": overtime,
            "doubletime_hours": doubletime,
            "total_hours": total,
            "work_code": entry.work_code,
            "description": entry.description,
            "timesheet": entry.timesheet,
        })

    employee_rows = sorted(
        employee_totals.values(),
        key=lambda row: (-row["total_hours"], row["employee_name"]),
    )

    remaining_hours = project.budgeted_hours - total_billed
    percent_used = (total_billed / project.budgeted_hours * 100) if project.budgeted_hours else 0

    return render(
        request,
        "timesheets/active_projects/detail.html",
        {
            "project": project,
            "total_regular": total_regular,
            "total_overtime": total_overtime,
            "total_doubletime": total_doubletime,
            "total_billed": total_billed,
            "remaining_hours": remaining_hours,
            "percent_used": percent_used,
            "employee_rows": employee_rows,
            "detail_rows": detail_rows,
        },
    )


@login_required
def active_project_create(request):
    """Handle the active project create request and enforce the workflow rules for this operation."""
    if not is_project_manager(request.user):
        messages.error(request, "Only project managers can create active projects.")
        return redirect("timesheet_list")

    if request.method == "POST":
        form = ActiveProjectForm(request.POST)

        if form.is_valid():
            project = form.save(commit=False)
            project.created_by = request.user
            project.updated_by = request.user
            project.save()
            messages.success(request, "Active project saved.")
            return redirect("active_project_list")
    else:
        form = ActiveProjectForm(initial={"active": True})

    return render(
        request,
        "timesheets/active_projects/form.html",
        {"form": form, "project": None, "job_options": _job_options_for_timesheet_forms()},
    )


@login_required
def active_project_edit(request, pk):
    """Handle the active project edit request and enforce the workflow rules for this operation."""
    if not is_project_manager(request.user):
        messages.error(request, "Only project managers can edit active projects.")
        return redirect("timesheet_list")

    project = get_object_or_404(ActiveProject, pk=pk)

    if request.method == "POST":
        form = ActiveProjectForm(request.POST, instance=project)

        if form.is_valid():
            project = form.save(commit=False)
            project.updated_by = request.user
            project.save()
            messages.success(request, "Active project updated.")
            return redirect("active_project_list")
    else:
        form = ActiveProjectForm(instance=project)

    return render(
        request,
        "timesheets/active_projects/form.html",
        {"form": form, "project": project, "job_options": _job_options_for_timesheet_forms()},
    )



@login_required
def active_project_remove(request, pk):
    """Handle the active project remove request and enforce the workflow rules for this operation."""
    if not is_project_manager(request.user):
        messages.error(request, "Only project managers can remove active projects.")
        return redirect("timesheet_list")

    project = get_object_or_404(ActiveProject, pk=pk)

    if request.method != "POST":
        messages.error(request, "Use the Remove button to remove an active project.")
        return redirect("active_project_list")

    job_number = project.job_number
    project.delete()
    messages.success(request, f"{job_number} was removed from your active project list.")
    return redirect("active_project_list")


@login_required
def timesheet_bulk_zip_upload_status_api(request, job_pk):
    """Handle the timesheet bulk zip upload status api request and enforce the workflow rules for this operation."""
    job = get_object_or_404(BulkImportJob, pk=job_pk, employee=request.user)

    return JsonResponse({
        "status": job.status,
        "total_files": job.total_files,
        "processed_files": job.processed_files,
        "imported_files": job.imported_files,
        "failed_files": job.failed_files,
        "results": job.results_json,
        "completed": job.status in {"completed", "failed"},
    })


@login_required
def invalid_job_cleanup(request):
    """Handle the invalid job cleanup request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can clean up invalid jobs.")
        return redirect("job_list")

    invalid_jobs = []
    jobs = Job.objects.filter(description="").order_by("job_number")
    for job in jobs:
        entries = TimeEntry.objects.filter(Q(job=job) | Q(job_number__iexact=job.job_number))
        invalid_jobs.append({
            "job": job,
            "entry_count": entries.count(),
            "first_date": entries.order_by("work_date").values_list("work_date", flat=True).first(),
            "last_date": entries.order_by("-work_date").values_list("work_date", flat=True).first(),
        })

    valid_jobs = valid_time_entry_job_qs().order_by("job_number")

    return render(
        request,
        "timesheets/jobs/invalid_cleanup.html",
        {
            "invalid_jobs": invalid_jobs,
            "valid_jobs": valid_jobs,
        },
    )


@login_required
def invalid_job_cleanup_apply(request, pk):
    """Handle the invalid job cleanup apply request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can clean up invalid jobs.")
        return redirect("job_list")
    if request.method != "POST":
        return redirect("invalid_job_cleanup")

    invalid_job = get_object_or_404(Job, pk=pk, description="")
    action = (request.POST.get("action") or "").strip()
    replacement_number = (request.POST.get("replacement_job_number") or "").strip()

    entries = TimeEntry.objects.filter(Q(job=invalid_job) | Q(job_number__iexact=invalid_job.job_number))
    entry_count = entries.count()

    if action == "clear":
        entries.update(job=None, job_number="")
        invalid_job.delete()
        messages.success(request, f"Cleared job {invalid_job.job_number} from {entry_count} time entries and deleted the invalid job record.")
        return redirect("invalid_job_cleanup")

    if action == "reassign":
        replacement = valid_time_entry_job_qs().filter(job_number__iexact=replacement_number).first()
        if replacement is None:
            messages.error(request, "Choose a valid replacement job that is available for time entry.")
            return redirect("invalid_job_cleanup")
        if replacement.pk == invalid_job.pk:
            messages.error(request, "Replacement job cannot be the same invalid job.")
            return redirect("invalid_job_cleanup")
        entries.update(job=replacement, job_number=replacement.job_number)
        old_number = invalid_job.job_number
        invalid_job.delete()
        messages.success(request, f"Reassigned {entry_count} time entries from {old_number} to {replacement.job_number} and deleted the invalid job record.")
        return redirect("invalid_job_cleanup")

    messages.error(request, "Choose whether to reassign or clear this invalid job.")
    return redirect("invalid_job_cleanup")


@login_required
def timesheet_upload(request):
    """Handle the timesheet upload request and enforce the workflow rules for this operation."""
    if request.method == "POST":
        form = TimesheetImportForm(request.POST, request.FILES)
        if form.is_valid():
            upload = form.save(commit=False)
            upload.employee = request.user
            upload.save()

            invalid_jobs = find_invalid_time_entry_job_numbers(upload.uploaded_file.path)
            if invalid_jobs:
                upload.status = "pending"
                upload.message = "Import needs job number corrections."
                upload.save(update_fields=["status", "message"])
                messages.warning(request, "Please correct invalid job numbers before the timesheet is imported.")
                return redirect("timesheet_upload_job_corrections", upload_pk=upload.pk)

            try:
                timesheet = import_timesheet_upload(upload)
            except Exception as exc:
                upload.status = "failed"
                upload.message = str(exc)
                upload.save(update_fields=["status", "message"])
                messages.error(request, f"Import failed: {exc}")
                return redirect("timesheet_upload")
            messages.success(request, upload.message)
            return redirect(timesheet)
    else:
        form = TimesheetImportForm()
    return render(request, "timesheets/upload.html", {"form": form})


@login_required
def timesheet_upload_job_corrections(request, upload_pk):
    """Handle the timesheet upload job corrections request and enforce the workflow rules for this operation."""
    upload = get_object_or_404(TimesheetImport, pk=upload_pk, employee=request.user)
    invalid_jobs = find_invalid_time_entry_job_numbers(upload.uploaded_file.path)

    if not invalid_jobs:
        messages.info(request, "No invalid job numbers were found. Continuing import.")
        try:
            timesheet = import_timesheet_upload(upload)
        except Exception as exc:
            upload.status = "failed"
            upload.message = str(exc)
            upload.save(update_fields=["status", "message"])
            messages.error(request, f"Import failed: {exc}")
            return redirect("timesheet_upload")
        messages.success(request, upload.message)
        return redirect(timesheet)

    valid_jobs = valid_time_entry_job_qs().order_by("job_number")
    invalid_items = [
        {
            "index": index,
            "job_number": job_number,
            "count": data["count"],
            "descriptions": data["descriptions"],
        }
        for index, (job_number, data) in enumerate(sorted(invalid_jobs.items()), start=1)
    ]

    if request.method == "POST":
        corrections = {}
        has_errors = False
        for item in invalid_items:
            field_name = f"correction_{item['index']}"
            correction = (request.POST.get(field_name) or "").strip()
            if not correction:
                messages.error(request, f"Choose a correction for job {item['job_number']}.")
                has_errors = True
                continue
            if correction == "__CLEAR__":
                corrections[item["job_number"]] = ""
                continue
            if not valid_jobs.filter(job_number__iexact=correction).exists():
                messages.error(request, f"Replacement job {correction} is not available for time entry.")
                has_errors = True
                continue
            corrections[item["job_number"]] = correction

        if not has_errors:
            try:
                timesheet = import_timesheet_upload(upload, job_corrections=corrections)
            except Exception as exc:
                upload.status = "failed"
                upload.message = str(exc)
                upload.save(update_fields=["status", "message"])
                messages.error(request, f"Import failed: {exc}")
                return redirect("timesheet_upload")
            messages.success(request, upload.message)
            return redirect(timesheet)

    return render(
        request,
        "timesheets/upload_job_corrections.html",
        {
            "upload": upload,
            "invalid_items": invalid_items,
            "valid_jobs": valid_jobs,
        },
    )

@login_required
def timesheet_download(request, pk):
    """Download the current timesheet without changing its status."""
    timesheet = get_timesheet_for_request_user(request, pk)
    requested_format = request.GET.get("format") or Timesheet.ExportFormat.EXCEL

    if requested_format not in {Timesheet.ExportFormat.EXCEL, Timesheet.ExportFormat.PDF}:
        requested_format = Timesheet.ExportFormat.EXCEL

    # Excel cannot represent more than the official template row limit.
    # In that case, fall back to PDF instead of failing the download.
    if requested_format == Timesheet.ExportFormat.EXCEL and not timesheet.can_export_excel:
        requested_format = Timesheet.ExportFormat.PDF

    try:
        artifact = create_timesheet_artifact(
            timesheet=timesheet,
            created_by=request.user,
            export_format=requested_format,
            submitted=False,
        )
    except Exception as exc:
        messages.error(request, f"Download failed: {exc}")
        return redirect(timesheet)

    return redirect("timesheet_download_ready", artifact_pk=artifact.pk)


@login_required
def timesheet_submit(request, pk):
    """Handle the timesheet submit request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(Timesheet, pk=pk, employee=request.user, deleted_at__isnull=True)
    if not timesheet.can_submit:
        messages.error(request, "Only draft, rejected, or reopened timesheets can be submitted.")
        return redirect(timesheet)

    if request.method == "POST":
        try:
            submitted_timesheet = submit_timesheet(timesheet, request.user)
        except Exception as exc:
            messages.error(request, f"Submit failed: {exc}")
            return redirect(timesheet)

        queue_email_job(
            job_type=EmailJob.JobType.TIMESHEET_SUBMITTED_SUPERVISOR,
            timesheet=submitted_timesheet,
            actor=request.user,
        )

        messages.success(
            request,
            "Timesheet submitted successfully. Supervisor notification queued.",
        )
        return redirect("timesheet_submitted", pk=submitted_timesheet.pk)

    return render(request, "timesheets/submit.html", {
        "timesheet": timesheet,
        "missing_work_code_entries": missing_work_code_entries(timesheet),
    })


@login_required
def timesheet_submitted(request, pk):
    """Handle the timesheet submitted request and enforce the workflow rules for this operation."""
    timesheet = get_timesheet_for_request_user(request, pk)
    if timesheet.status == Timesheet.Status.DRAFT:
        return redirect(timesheet)

    return render(
        request,
        "timesheets/submitted_download.html",
        {
            "timesheet": timesheet,
            "redirect_url": timesheet.get_absolute_url(),
        },
    )



@login_required
def timesheet_download_ready(request, artifact_pk):
    """Intermediate page that starts a normal download then redirects."""
    artifact = get_object_or_404(
        TimesheetSubmissionArtifact.objects.select_related("timesheet", "timesheet__employee"),
        pk=artifact_pk,
    )

    if not can_view_timesheet(request.user, artifact.timesheet):
        raise Http404()

    return render(
        request,
        "timesheets/download_ready.html",
        {
            "artifact": artifact,
            "timesheet": artifact.timesheet,
            "redirect_url": artifact.timesheet.get_absolute_url(),
        },
    )


@login_required
def timesheet_submitted_download(request, artifact_pk):
    """Intermediate page that starts download then redirects."""
    artifact = get_object_or_404(
        TimesheetSubmissionArtifact.objects.select_related("timesheet", "timesheet__employee"),
        pk=artifact_pk,
    )

    if not can_view_timesheet(request.user, artifact.timesheet):
        raise Http404()

    return render(
        request,
        "timesheets/submitted_download.html",
        {
            "artifact": artifact,
            "timesheet": artifact.timesheet,
            "redirect_url": artifact.timesheet.get_absolute_url(),
        },
    )


@login_required
def timesheet_artifact_download(request, artifact_pk):
    """Handle the timesheet artifact download request and enforce the workflow rules for this operation."""
    artifact = get_object_or_404(
        TimesheetSubmissionArtifact.objects.select_related("timesheet", "timesheet__employee"),
        pk=artifact_pk,
    )

    # Regular users may only download their own submitted artifacts.
    # Management staff can download artifacts for reviewed timesheets.
    if not can_view_timesheet(request.user, artifact.timesheet):
        raise Http404()

    return attachment_response(artifact)



@login_required
def timesheet_package_download(request, pk):
    """Handle the timesheet package download request and enforce the workflow rules for this operation."""
    timesheet = get_timesheet_for_request_user(request, pk)

    try:
        zip_bytes = _build_timesheet_package_bytes(timesheet)
    except Exception as exc:
        messages.error(request, f"Package download failed: {exc}")
        return redirect("timesheet_submitted", pk=timesheet.pk)

    base_filename = _timesheet_download_base_filename(timesheet)
    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Length"] = str(len(zip_bytes))
    response["Content-Disposition"] = f'attachment; filename="{base_filename}.zip"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def timesheet_receipt_upload(request, pk):
    """Handle the timesheet receipt upload request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(Timesheet, pk=pk, employee=request.user, deleted_at__isnull=True)

    if not timesheet.can_edit:
        messages.error(request, "Receipts can only be uploaded while the timesheet is editable.")
        return redirect(timesheet)

    if request.method != "POST":
        return redirect(timesheet)

    files = request.FILES.getlist("receipt_files")
    description = request.POST.get("receipt_description", "").strip()

    if not files:
        messages.error(request, "Please choose at least one receipt file to upload.")
        return redirect(timesheet)

    for uploaded_file in files:
        TimesheetReceipt.objects.create(
            timesheet=timesheet,
            uploaded_by=request.user,
            file=uploaded_file,
            original_filename=uploaded_file.name,
            description=description,
        )

    messages.success(request, f"Uploaded {len(files)} receipt file(s).")
    return redirect(timesheet)


@login_required
def timesheet_receipt_download(request, receipt_pk):
    """Handle the timesheet receipt download request and enforce the workflow rules for this operation."""
    receipt = get_object_or_404(
        TimesheetReceipt.objects.select_related("timesheet", "timesheet__employee"),
        pk=receipt_pk,
    )

    if not can_view_timesheet(request.user, receipt.timesheet):
        raise Http404()

    try:
        if not receipt.file.name:
            raise FileNotFoundError("Receipt has no stored file.")
        receipt_file = receipt.file.open("rb")
    except OSError:
        logger.warning("Receipt %s could not be opened.", receipt.pk, exc_info=True)
        response = HttpResponse(
            "This receipt file is unavailable. Please contact an administrator.",
            status=404,
            content_type="text/plain; charset=utf-8",
        )
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    response = FileResponse(
        receipt_file,
        as_attachment=False,
        filename=receipt.filename(),
    )
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def timesheet_receipts_pdf(request, pk):
    """Handle the timesheet receipts pdf request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(
        Timesheet.objects.select_related("employee"),
        pk=pk,
        deleted_at__isnull=True,
    )

    if not can_view_timesheet(request.user, timesheet):
        raise Http404()

    try:
        pdf_bytes = build_receipts_pdf_bytes(timesheet)
    except Exception:
        logger.exception("Receipt PDF generation failed for timesheet %s.", timesheet.pk)
        messages.error(
            request,
            "The combined receipts PDF could not be generated. Please contact an administrator.",
        )
        return redirect(timesheet)

    filename = receipts_pdf_filename(timesheet)

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def timesheet_receipt_delete(request, receipt_pk):
    """Handle the timesheet receipt delete request and enforce the workflow rules for this operation."""
    receipt = get_object_or_404(
        TimesheetReceipt.objects.select_related("timesheet", "timesheet__employee"),
        pk=receipt_pk,
    )

    if receipt.timesheet.employee_id != request.user.id:
        raise Http404()

    if not receipt.timesheet.can_edit:
        messages.error(request, "Receipts can only be deleted while the timesheet is editable.")
        return redirect(receipt.timesheet)

    if request.method != "POST":
        return redirect(receipt.timesheet)

    timesheet = receipt.timesheet
    receipt.file.delete(save=False)
    receipt.delete()

    messages.success(request, "Receipt deleted.")
    return redirect(timesheet)



@login_required
def timesheet_approvals(request):
    """Handle the timesheet approvals request and enforce the workflow rules for this operation."""
    if not is_supervisor(request.user):
        messages.error(request, "Only supervisors can view timesheet approvals.")
        return redirect("timesheet_list")

    timesheets = Timesheet.objects.filter(
        status=Timesheet.Status.SUBMITTED,
        deleted_at__isnull=True,
    ).select_related("employee", "employee__employee_profile").order_by(
        "employee__last_name",
        "employee__first_name",
        "-week_start",
    )

    if not is_management_staff(request.user):
        timesheets = timesheets.filter(employee__employee_profile__supervisor=request.user, submitted_at__isnull=False).exclude(employee=request.user)

    return render(request, "timesheets/approvals.html", {"timesheets": timesheets})

@login_required
def quickbooks_timesheets(request):
    """Handle the quickbooks timesheets request and enforce the workflow rules for this operation."""
    if not is_business_admin(request.user):
        messages.error(
            request,
            "Only Business Admin users can view the QuickBooks export queue.",
        )
        return redirect("timesheet_list")

    awaiting_export = (
        Timesheet.objects.filter(
            status=Timesheet.Status.APPROVED,
            deleted_at__isnull=True,
        )
        .select_related(
            "employee",
            "approved_by",
        )
        .annotate(
            total_hours=Coalesce(
                Sum(
                    ExpressionWrapper(
                        F("entries__regular_hours")
                        + F("entries__overtime_hours")
                        + F("entries__doubletime_hours"),
                        output_field=DecimalField(
                            max_digits=8,
                            decimal_places=2,
                        ),
                    )
                ),
                0,
                output_field=DecimalField(
                    max_digits=8,
                    decimal_places=2,
                ),
            )
        )
        .order_by("approved_at", "week_start")
    )

    recently_exported = (
        Timesheet.objects.filter(
            status=Timesheet.Status.EXPORTED_TO_QUICKBOOKS,
            deleted_at__isnull=True,
        )
        .select_related(
            "employee",
            "approved_by",
            "quickbooks_exported_by",
        )
        .annotate(
            total_hours=Coalesce(
                Sum(
                    ExpressionWrapper(
                        F("entries__regular_hours")
                        + F("entries__overtime_hours")
                        + F("entries__doubletime_hours"),
                        output_field=DecimalField(
                            max_digits=8,
                            decimal_places=2,
                        ),
                    )
                ),
                0,
                output_field=DecimalField(
                    max_digits=8,
                    decimal_places=2,
                ),
            )
        )
        .order_by("-quickbooks_exported_at", "-week_start")[:50]
    )

    return render(
        request,
        "timesheets/quickbooks.html",
        {
            "awaiting_export": awaiting_export,
            "recently_exported": recently_exported,
        },
    )



@login_required
def timesheet_reopen(request, pk):
    """Handle the timesheet reopen request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(Timesheet, pk=pk, employee=request.user, deleted_at__isnull=True)
    if not timesheet.can_reopen:
        messages.error(request, "Only submitted timesheets can be reopened.")
        return redirect(timesheet)

    if request.method == "POST":
        form = TimesheetReopenForm(request.POST)
        if form.is_valid():
            try:
                reopened_timesheet = reopen_timesheet(timesheet, request.user, form.cleaned_data["reason"])
            except Exception as exc:
                messages.error(request, f"Reopen failed: {exc}")
                return redirect(timesheet)

            queue_email_job(
                job_type=EmailJob.JobType.TIMESHEET_REOPENED_ADMIN,
                timesheet=reopened_timesheet,
                actor=request.user,
            )

            messages.success(
                request,
                "Timesheet reopened and admin team notification queued.",
            )

            return redirect("timesheet_edit", pk=timesheet.pk)
    else:
        form = TimesheetReopenForm()
    return render(request, "timesheets/reopen.html", {"timesheet": timesheet, "form": form})

# Helper function
def user_can_manage_reopen_requests(user):
    """Handle the user can manage reopen requests request and enforce the workflow rules for this operation."""
    return is_management_staff(user)

@login_required
def timesheet_reopen_request(request, pk):
    """Handle the timesheet reopen request request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(Timesheet, pk=pk, employee=request.user)

    allowed = {
        Timesheet.Status.SUBMITTED,
        Timesheet.Status.APPROVED,
        Timesheet.Status.EXPORTED_TO_QUICKBOOKS,
        Timesheet.Status.INVOICED,
    }

    if timesheet.status in {Timesheet.Status.DRAFT, Timesheet.Status.REOPENED}:
        messages.info(request, "This timesheet is already editable.")
        return redirect("timesheet_edit", pk=timesheet.pk)

    if timesheet.status not in allowed:
        messages.info(request, "This timesheet cannot be reopened from its current status.")
        return redirect(timesheet.get_absolute_url())

    if TimesheetReopenRequest.objects.filter(timesheet=timesheet, status="pending").exists():
        messages.warning(request, "A reopen request is already pending for this timesheet.")
        return redirect(timesheet.get_absolute_url())

    if request.method == "POST":
        form = TimesheetReopenRequestForm(request.POST)

        if form.is_valid():
            reopen_request = form.save(commit=False)
            reopen_request.timesheet = timesheet
            reopen_request.requested_by = request.user
            profile = getattr(request.user, "employee_profile", None)
            reopen_request.supervisor = getattr(profile, "supervisor", None) if profile else None

            if reopen_request.supervisor:
                reopen_request.status = "pending"
                reopen_request.save()

                queue_email_job(
                    job_type=EmailJob.JobType.TIMESHEET_REOPEN_REQUEST,
                    timesheet=timesheet,
                    actor=request.user,
                    payload={
                        "reopen_request_id": reopen_request.pk,
                    },
                )

                messages.success(
                    request,
                    "Your reopen request has been submitted and your supervisor will be notified.",
                )
            else:
                reopen_request.save()
                reopen_request.approve(request.user, "Automatically approved because no supervisor is assigned.")

                queue_email_job(
                    job_type=EmailJob.JobType.TIMESHEET_REOPEN_APPROVED_EMPLOYEE,
                    timesheet=reopen_request.timesheet,
                    actor=request.user,
                    payload={
                        "reopen_request_id": reopen_request.pk,
                    },
                )

                queue_email_job(
                    job_type=EmailJob.JobType.TIMESHEET_REOPENED_ADMIN,
                    timesheet=reopen_request.timesheet,
                    actor=request.user,
                )

                messages.success(
                    request,
                    "Timesheet reopened and notifications queued.",
                )

            return redirect(timesheet.get_absolute_url())
    else:
        form = TimesheetReopenRequestForm()

    return render(
        request,
        "timesheets/reopen_request.html",
        {
            "timesheet": timesheet,
            "form": form,
        },
    )



@login_required
def reopen_request_list(request):

    """Handle the reopen request list request and enforce the workflow rules for this operation."""
    if not user_can_manage_reopen_requests(request.user):
        messages.error(request, "You do not have permission to manage reopen requests.")
        return redirect("timesheet_list")

    requests = (
        TimesheetReopenRequest.objects
        .select_related("timesheet", "requested_by", "supervisor")
        .filter(status="pending")
        .order_by("priority", "created_at")
    )

    return render(
        request,
        "timesheets/reopen_request_list.html",
        {"requests": requests},
    )

@login_required
def reopen_request_review(request, pk):

    """Handle the reopen request review request and enforce the workflow rules for this operation."""
    if not user_can_manage_reopen_requests(request.user):
        messages.error(request, "You do not have permission to manage reopen requests.")
        return redirect("timesheet_list")

    reopen_request = get_object_or_404(
        TimesheetReopenRequest.objects.select_related(
            "timesheet",
            "requested_by",
            "supervisor",
        ),
        pk=pk,
    )

    return render(
        request,
        "timesheets/reopen_request_review.html",
        {
            "reopen_request": reopen_request,
            "timesheet": reopen_request.timesheet,
        },
    )

@login_required
def reopen_request_approve(request, pk):

    """Handle the reopen request approve request and enforce the workflow rules for this operation."""
    if not user_can_manage_reopen_requests(request.user):
        messages.error(request, "You do not have permission to manage reopen requests.")
        return redirect("timesheet_list")

    reopen_request = get_object_or_404(TimesheetReopenRequest, pk=pk, status="pending")

    if request.method != "POST":
        return redirect("reopen_request_review", pk=reopen_request.pk)

    notes = request.POST.get("decision_notes", "").strip()
    reopen_request.approve(request.user, notes)

    queue_email_job(
        job_type=EmailJob.JobType.TIMESHEET_REOPEN_APPROVED_EMPLOYEE,
        timesheet=reopen_request.timesheet,
        actor=request.user,
        payload={
            "reopen_request_id": reopen_request.pk,
        },
    )

    queue_email_job(
        job_type=EmailJob.JobType.TIMESHEET_REOPENED_ADMIN,
        timesheet=reopen_request.timesheet,
        actor=request.user,
    )

    messages.success(
        request,
        "Timesheet reopen request approved and notifications queued.",
    )
    return redirect("reopen_request_list")


@login_required
def reopen_request_reject(request, pk):

    """Handle the reopen request reject request and enforce the workflow rules for this operation."""
    if not user_can_manage_reopen_requests(request.user):
        messages.error(request, "You do not have permission to manage reopen requests.")
        return redirect("timesheet_list")
        
    reopen_request = get_object_or_404(TimesheetReopenRequest, pk=pk, status="pending")

    if request.method != "POST":
        return redirect("reopen_request_review", pk=reopen_request.pk)

    notes = request.POST.get("decision_notes", "").strip()
    reopen_request.reject(request.user, notes)

    queue_email_job(
        job_type=EmailJob.JobType.TIMESHEET_REOPEN_REJECTED_EMPLOYEE,
        timesheet=reopen_request.timesheet,
        actor=request.user,
        payload={
            "reopen_request_id": reopen_request.pk,
        },
    )

    messages.success(
        request,
        "Timesheet reopen request rejected and employee notification queued.",
    )
    return redirect("reopen_request_list")


@login_required
def timesheet_approve(request, pk):
    """Handle the timesheet approve request and enforce the workflow rules for this operation."""
    timesheet = get_timesheet_for_request_user(request, pk)
    if not can_approve_timesheet(request.user, timesheet):
        messages.error(request, "You do not have permission to approve this timesheet.")
        return redirect("timesheet_approvals")
    if request.method != "POST":
        return redirect(timesheet)
    try:
        approved_timesheet = approve_timesheet(timesheet, request.user)
    except Exception as exc:
        messages.error(request, f"Approve failed: {exc}")
    else:
        queue_email_job(
            job_type=EmailJob.JobType.TIMESHEET_APPROVED_ADMIN,
            timesheet=approved_timesheet,
            actor=request.user,
        )

        queue_email_job(
            job_type=EmailJob.JobType.TIMESHEET_APPROVED_EMPLOYEE,
            timesheet=approved_timesheet,
            actor=request.user,
        )

        messages.success(
            request,
            "Timesheet approved. Notification emails queued.",
        )

    return redirect("timesheet_approvals")


@login_required
def timesheet_reject(request, pk):
    """Handle the timesheet reject request and enforce the workflow rules for this operation."""
    timesheet = get_timesheet_for_request_user(request, pk)
    if not can_approve_timesheet(request.user, timesheet):
        messages.error(request, "You do not have permission to reject this timesheet.")
        return redirect("timesheet_approvals")
    if timesheet.status != Timesheet.Status.SUBMITTED:
        messages.error(request, "Only submitted timesheets can be rejected.")
        return redirect(timesheet)

    if request.method == "POST":
        form = TimesheetRejectForm(request.POST)
        if form.is_valid():
            try:
                reject_timesheet(timesheet, request.user, form.cleaned_data["reason"])
            except Exception as exc:
                messages.error(request, f"Reject failed: {exc}")
                return redirect(timesheet)
            queue_email_job(
                job_type=EmailJob.JobType.TIMESHEET_REJECTED_EMPLOYEE,
                timesheet=timesheet,
                actor=request.user,
                payload={
                    "reason": form.cleaned_data["reason"],
                },
            )

            messages.success(
                request,
                "Timesheet rejected. Employee notification queued.",
            )

            return redirect("timesheet_approvals")
    else:
        form = TimesheetRejectForm()

    return render(request, "timesheets/reject.html", {"timesheet": timesheet, "form": form})

@login_required
def timesheet_mark_exported_to_quickbooks(request, pk):
    """Handle the timesheet mark exported to quickbooks request and enforce the workflow rules for this operation."""
    if not is_business_admin(request.user):
        messages.error(
            request,
            "Only Business Admin users can mark timesheets exported to QuickBooks.",
        )
        return redirect("timesheet_list")

    timesheet = get_timesheet_for_request_user(request, pk)

    if request.method != "POST":
        return redirect(timesheet)

    try:
        mark_timesheet_exported_to_quickbooks(timesheet, request.user)
    except Exception as exc:
        messages.error(request, f"QuickBooks export status update failed: {exc}")
    else:
        messages.success(request, "Timesheet marked exported to QuickBooks.")

    return redirect(timesheet)

@login_required
def timesheet_mark_invoiced(request, pk):
    """Handle the timesheet mark invoiced request and enforce the workflow rules for this operation."""
    if not is_management_staff(request.user):
        messages.error(request, "Only management staff can mark timesheets invoiced.")
        return redirect("timesheet_list")
    timesheet = get_timesheet_for_request_user(request, pk)
    if request.method != "POST":
        return redirect(timesheet)
    try:
        mark_timesheet_invoiced(timesheet, request.user)
    except Exception as exc:
        messages.error(request, f"Mark invoiced failed: {exc}")
    else:
        messages.success(request, "Timesheet marked invoiced.")
    return redirect(timesheet)


@login_required
def timesheet_delete(request, pk):
    """Handle the timesheet delete request and enforce the workflow rules for this operation."""
    timesheet = get_object_or_404(Timesheet, pk=pk, employee=request.user, deleted_at__isnull=True)
    if request.method == "POST":
        form = TimesheetDeleteForm(request.POST)
        if form.is_valid():
            try:
                delete_or_void_timesheet(timesheet, request.user, form.cleaned_data["reason"])
            except Exception as exc:
                messages.error(request, f"Delete failed: {exc}")
                return redirect(timesheet)
            messages.success(request, "Timesheet deleted." if timesheet.status in {Timesheet.Status.DRAFT, Timesheet.Status.REJECTED} else "Timesheet voided.")
            return redirect("timesheet_list")
    else:
        form = TimesheetDeleteForm()
    return render(request, "timesheets/delete.html", {"timesheet": timesheet, "form": form})