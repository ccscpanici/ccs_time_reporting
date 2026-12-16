from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("timesheets", "0026_recurringjobseries")]
    operations = [
        migrations.AddField(model_name="recurringjobseries", name="auto_generate", field=models.BooleanField(default=False, db_default=False)),
        migrations.AddField(model_name="recurringjobseries", name="auto_generate_date", field=models.DateField(null=True, blank=True, help_text="Next month to generate; must be the first of the month.")),
        migrations.AddField(model_name="recurringjobseries", name="last_auto_generation", field=models.DateTimeField(null=True, blank=True, editable=False)),
        migrations.AddField(model_name="recurringjobseries", name="last_generation_attempt", field=models.DateTimeField(null=True, blank=True, editable=False)),
        migrations.AddField(model_name="recurringjobseries", name="last_generation_status", field=models.CharField(max_length=20, default="never", db_default="never", editable=False, choices=[("never", "Never Run"), ("success", "Success"), ("failed", "Failed")])),
        migrations.AddField(model_name="recurringjobseries", name="last_generation_message", field=models.TextField(blank=True, default="", db_default="", editable=False)),
    ]
