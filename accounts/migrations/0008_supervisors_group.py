from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def seed_supervisors(apps, schema_editor):
    alias = schema_editor.connection.alias
    Group = apps.get_model("auth", "Group")
    Profile = apps.get_model("accounts", "EmployeeProfile")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    group, _ = Group.objects.using(alias).get_or_create(name="Supervisors")
    ids = Profile.objects.using(alias).exclude(supervisor_id=None).values_list("supervisor_id", flat=True).distinct()
    for user in User.objects.using(alias).filter(pk__in=ids):
        user.groups.add(group)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_employee_financial_profile")]
    operations = [
        migrations.RunPython(seed_supervisors, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="employeeprofile", name="supervisor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="direct_reports", to=settings.AUTH_USER_MODEL,
                limit_choices_to={"groups__name": "Supervisors"},
                help_text="Supervisor responsible for approving this employee's timesheets."),
        ),
    ]
