from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("timesheets", "0024_customer_billing_rate")]

    operations = [
        # Preserve customer creation compatibility with the legacy application.
        migrations.AlterField(
            model_name="customer",
            name="customer_billing_rate",
            field=models.DecimalField(
                max_digits=9, decimal_places=2, default=140, db_default=140
            ),
        ),
    ]
