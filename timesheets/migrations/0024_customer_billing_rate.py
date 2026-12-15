from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("timesheets", "0023_descriptionprefix_timeentry_description_prefix")]
    operations = [
        migrations.AddField(model_name="customer", name="customer_billing_rate", field=models.DecimalField(max_digits=9, decimal_places=2, default=140)),
        migrations.AddConstraint(model_name="customer", constraint=models.CheckConstraint(condition=models.Q(customer_billing_rate__gte=0), name="ts_customer_billing_gte0")),
    ]
