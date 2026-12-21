"""Shared display formatting for time-entry descriptions."""


def format_time_entry_description(entry):
    """Render the optional description prefix without changing the time entry."""
    description = entry.description or ""
    if not entry.description_prefix_id:
        return description

    code = (entry.description_prefix.code or "").strip()
    # Support codes entered with or without their surrounding brackets.
    if code.startswith("[") and code.endswith("]"):
        code = code[1:-1].strip()
    if not code:
        return description

    prefix = f"[{code}]"
    description = description.lstrip()
    # Older/imported descriptions may already contain the selected prefix.
    # Only suppress an exact leading token, not a different bracketed prefix.
    if description.startswith(prefix):
        remainder = description[len(prefix):]
        if not remainder or remainder[0].isspace():
            return f"{prefix} {remainder.lstrip()}" if remainder.strip() else prefix

    return f"{prefix} {description}" if description else prefix
