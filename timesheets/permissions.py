"""Centralized authorization rules used by views and service workflows."""


def is_management_staff(user):
    """Evaluate whether the current user satisfies the is management staff permission rule."""
    return bool(
        user.is_authenticated
        and (user.is_superuser or user.groups.filter(name="Management Staff").exists())
    )


def is_business_admin(user):
    """Evaluate whether the current user satisfies the is business admin permission rule."""
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name="Business Admin").exists()
        )
    )


def is_project_manager(user):
    """Evaluate whether the current user satisfies the is project manager permission rule."""
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name__in=["Management Staff", "ProjectManagers"]).exists()
        )
    )


def is_supervisor(user):
    return bool(user.is_authenticated and (
        is_management_staff(user) or user.groups.filter(name="Supervisors").exists()
    ))


def is_assigned_supervisor(user, timesheet):
    if not is_supervisor(user) or timesheet.employee_id == user.id:
        return False
    profile = getattr(timesheet.employee, "employee_profile", None)
    return bool(profile and profile.supervisor_id == user.id)


def can_view_timesheet(user, timesheet):
    if not user.is_authenticated or timesheet.deleted_at is not None:
        return False
    return bool(
        timesheet.employee_id == user.id
        or is_management_staff(user)
        or is_business_admin(user)
        or (timesheet.submitted_at is not None and is_assigned_supervisor(user, timesheet))
    )


def can_approve_timesheet(user, timesheet):
    return bool(
        user.is_authenticated and timesheet.deleted_at is None
        and timesheet.status == timesheet.Status.SUBMITTED
        and (is_management_staff(user) or (
            timesheet.submitted_at is not None and is_assigned_supervisor(user, timesheet)
        ))
    )
