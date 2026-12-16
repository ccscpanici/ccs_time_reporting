"""Employee-facing release notes and roadmap for the Home dashboard.

Maintain this file alongside the feature changes in the same release.
The first group always describes the current application build. Move it into
a dated group when preparing a later release, using the actual rollout date.
Keep future work separate from shipped improvements. Do not include private
financial data, internal audit details, credentials, or unconfirmed dates.
"""

RELEASE_NOTES = (
    {
        "heading": "Latest release",
        "updates": (
            {
                "title": "Company holiday calendar",
                "description": (
                    "View the annual company holiday schedule, observed dates and your birthday "
                    "from Home or the Absence menu. Holiday dates do not automatically modify your timesheet."
                ),
            },
            {
                "title": "Recurring job number generation",
                "description": (
                    "Management can preview and generate monthly support jobs for configured customer "
                    "series, without changing existing jobs."
                ),
            },
        ),
    },
    {
        "heading": "December 16, 2026",
        "updates": (
            {
                "title": "Work code validation",
                "description": (
                    "Job entries with hours now require a work code before submission. "
                    "Missing codes are highlighted in the Today, Yesterday and weekly editors. "
                    "Drafts still save, and internal hours without a job are unaffected."
                ),
            },
            {
                "title": "New Home dashboard",
                "description": (
                    "Find recent application updates, upcoming improvements and quick access "
                    "to your timesheets in one place."
                ),
            },
            {
                "title": "Weekly expense totals",
                "description": (
                    "The Expenses tab now shows totals for the week, including the total reimbursement."
                ),
            },
            {
                "title": "Optional description prefixes",
                "description": (
                    "Choose an available description prefix when entering time. "
                    "The prefix is optional."
                ),
            },
            {
                "title": "Startup Bonus",
                "description": "The Overnight Stay option has been renamed Startup Bonus.",
            },
            {
                "title": "Supervisor timesheet review",
                "description": (
                    "Supervisors can review previously submitted timesheets for their assigned "
                    "employees, including uploaded receipts."
                ),
            },
            {
                "title": "Receipt and PDF handling",
                "description": "Receipt export handling has been improved when a receipt is missing or unreadable.",
            },
        ),
    },
    {
        "heading": "October 20, 2026",
        "updates": (
            {
                "title": "Mileage reimbursement protection",
                "description": (
                    "Mileage reimbursements are calculated on editable timesheets and locked after "
                    "approval to protect historical reimbursements."
                ),
            },
        ),
    },
)

# Only employee-facing work belongs here. These are plans, not release promises.
IN_PROGRESS_UPDATES = ()

PLANNED_UPDATES = (
    "Improved time-entry search and filtering",
)
