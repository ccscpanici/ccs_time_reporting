from django.db import migrations, models


def verify_default_rates(apps, schema_editor):
    Profile = apps.get_model("accounts", "EmployeeFinancialProfile")
    if Profile.objects.using(schema_editor.connection.alias).exclude(customer_billing_rate=140).exists():
        raise RuntimeError("Custom employee billing rates exist; reconcile them before migrating.")


class Migration(migrations.Migration):
    dependencies = [("accounts", "0008_supervisors_group"), ("timesheets", "0024_customer_billing_rate")]
    operations = [
        migrations.RunPython(verify_default_rates, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="employeefinancialprofile", name="acct_fin_billing_gte0"),
        migrations.RemoveField(model_name="employeefinancialprofile", name="customer_billing_rate"),
        migrations.AddField(model_name="employeefinancialprofile", name="financial_configuration_complete", field=models.BooleanField(default=False, help_text="Confirm all employee cost assumptions have been reviewed.")),
    ]
