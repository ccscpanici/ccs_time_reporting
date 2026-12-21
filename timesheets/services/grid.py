"""Service-layer operations for grid workflows.

Business rules live here so views and commands can share the same behavior.
"""

from decimal import Decimal
from .helpers import as_decimal
from .descriptions import format_time_entry_description


def build_timesheet_grid(timesheet):
    """Return seven date groups, padded to the configured rows per day."""
    grid = []
    for work_date in timesheet.week_dates:
        entries = list(timesheet.entries.filter(work_date=work_date).select_related("job", "work_code", "description_prefix", "expense", "part_entry").order_by("row_order"))
        rows = []
        for row_order in range(1, timesheet.entries_per_day + 1):
            entry = next((item for item in entries if item.row_order == row_order), None)
            rows.append({
                "row_order": row_order,
                "entry": entry,
                "display_description": format_time_entry_description(entry) if entry else "",
            })
        total_regular = sum((entry.regular_hours or Decimal("0")) for entry in entries)
        total_overtime = sum((entry.overtime_hours or Decimal("0")) for entry in entries)
        total_doubletime = sum((entry.doubletime_hours or Decimal("0")) for entry in entries)
        total_hours = total_regular + total_overtime + total_doubletime

        grid.append({
            "work_date": work_date,
            "overnight_stay": any(entry.overnight_stay for entry in entries),
            "rows": rows,
            "entry_count": len(entries),
            "total_regular": total_regular,
            "total_overtime": total_overtime,
            "total_doubletime": total_doubletime,
            "total_hours": total_hours,
        })
    return grid


def is_blank_row(row):
    """Provide the is blank row operation used by the application service layer."""
    keys = ["job_number", "work_code", "regular_hours", "overtime_hours", "doubletime_hours", "description", "description_prefix_id"]
    return not any(row.get(key) for key in keys)
