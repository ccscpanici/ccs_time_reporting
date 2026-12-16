# Company holidays and recurring support jobs

Release base: b8666fa620d0dda3a3f8c71c793fb3251b739e7c

## Holiday calendar

Open Company Holidays from Home or the Absence menu. Select the calendar year.
The ten company-wide holidays are calculated automatically. A weekend's
observed date remains unset until an administrator selects it. Under
Django Admin > Absence > Company holiday observed dates, add an entry with
the holiday's nominal year, holiday name, and observed date. The calendar
also has a yearly floating holiday (date to be determined until configured).
Each employee can see only their own birthday, not the original birth year
or other employees' birthdays. A weekend or Feb. 29 in a non-leap year
does not invent a birthday observance.

This is an informational calendar. No time entries, absence requests, PTO
balances, reimbursements, or emails are automatically created or changed.

## Employee financial profiles

Annual paid hours retains the existing annual_working_hours field and its
values. The new annual paid holiday hours field defaults to 96 (12 paid
days at 8 hours each, including birthday and floating holiday). The allowance
is editable by the superuser for individual schedules. It remains independent
of the observed date, including holidays whose dates are not yet set.
No vacation or sick leave allowance is subtracted by this change.

Productive annual hours = annual paid hours - annual paid holiday hours.
Default: 2080 - 96 = 1984. Burn rate = direct annual employee cost plus allocated
annual overhead, divided by productive annual hours. Current profitability
estimates use this new cost denominator; historical timesheet records and
actual payroll are untouched. If an older profile has annual paid hours
less than or equal to its allowance, the rate is unavailable and the report
flags incomplete costs rather than reporting an invalid rate. Correct
that profile in the restricted financial admin.

## Recurring job configuration

In Django Admin > Timesheets > Recurring job series, create a configuration
for each desired support series. Suggested prefixes from the requested
list: MCM, MCK, MCW, MCP, SCL, DSC, NDC, and NDN if applicable.

Select the exact existing customer, enter the intended description and
optional job type, work type and location. Use literal descriptions, or
optional tokens {month}, {year}, and {mm}. For example, "Monthly Support -
{month} {year}" becomes "Monthly Support - January 2027". Series are disabled
by default until explicitly enabled. There are no automatically seeded
customer assignments, descriptions or enabled series.

Management Staff and superusers can open Jobs > Recurring Jobs, select
the year, and preview all 12 monthly job numbers for each enabled series.
Use the confirmation checkbox and Run Now to create missing jobs. A changed
or expired preview requires renewed review. Jobs are created active;
existing records (including inactive and case-variant job numbers) are
never overwritten. Inactive customers and overlong descriptions block
the affected new jobs. Repeating a generation skips existing jobs.
Normal employees and ordinary supervisors cannot access the action.

## Manual and scheduled generation

The management command previews by default:
```bash
venv/bin/python manage.py generate_recurring_jobs --year 2027
```
It creates jobs only with explicit --apply. Use the correct environment and
database; a production invocation should use --expected-database
ccs_time_reporting and a demo PostgreSQL invocation should use
--expected-database ccs_time_reporting_demo. The optional guard verifies
the configured and actual connected database.

Automatic generation is opt-in per enabled series. Set Auto Generate and
Auto Generate Date to the first day of the first month to generate. The
processor creates only the scheduled month, preserves existing jobs, and
advances the date after success. Missed months are processed in order, up
to 12 per series per execution. Blocked months retain their date and retry.
The admin shows the latest attempt, success, status and message. Unexpected
transaction failures are logged to the journal and leave the date unchanged.
Manual annual generation remains available and does not change the schedule.

The included systemd units are installation templates only. Do not install
on production until the new migration 0027 is applied, configuration is
reviewed and testing is approved. The timer checks every 15 minutes Central
time, with persistent catch-up. The command writes due jobs immediately:

```bash
venv/bin/python manage.py process_recurring_jobs --expected-database ccs_time_reporting_demo
```

Use the demo environment for this command during testing. The production
unit specifies the production database. Review journalctl for the service;
failed schedules produce a nonzero exit status. Stop and disable the timer
to suspend automatic generation. Existing jobs are not removed.

## Test/rollout

Apply to the weekly test repository first. The three additive migrations
are absence.0003_companyholidayoverride, accounts.0010_paid_holiday_hours,
and timesheets.0026_recurringjobseries. No dependency changes.
Use the SQLite test_settings suite for automated tests and the isolated
PostgreSQL demo database for migration/interactive review. Back up the
database before migrations, confirm the actual connection, and do not
restart production services for the demo deployment.

Verify:
- Holiday schedule for 2026 and 2027, including weekend and floating dates.
- Admin-only editing and birthday privacy; no timesheet/PTO side effects.
- Financial profile displays 2080 / 96 / 1984 for default values.
- Job preview is non-mutating; generate one series and rerun it to verify
  duplicates are skipped. Test with an existing job before generation.
- A stale preview will not generate jobs; ordinary employee access is denied.
- Home lists both features as recent updates and search remains planned last.

For a code-only rollback, the new financial field includes a PostgreSQL
database default for writes from legacy code. The new tables are additive.
Do not reverse or drop migrations on production without a separate
data-preserving rollback review and backup, particularly once holiday
overrides or recurring series have been configured.
