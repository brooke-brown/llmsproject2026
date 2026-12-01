"""US-52 (#170): offline hours become whole numbers from 1 to 24.

Existing fractional values are rounded to the nearest whole hour (halves round up), and
anything under 1 becomes 1. Each contribution keeps its row, so its confirmations stay. Going
back turns the whole hours into decimals again, though the rounded-off fractions are gone.
"""

from decimal import ROUND_HALF_UP, Decimal

import django.core.validators
from django.db import migrations, models


def round_to_whole_hours(apps, schema_editor):
    Contribution = apps.get_model("contributions", "Contribution")
    for contribution in Contribution.objects.exclude(hours__isnull=True).only("pk", "hours"):
        whole = int(Decimal(contribution.hours).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        Contribution.objects.filter(pk=contribution.pk).update(hours_whole=max(whole, 1))


def back_to_decimals(apps, schema_editor):
    Contribution = apps.get_model("contributions", "Contribution")
    for contribution in Contribution.objects.exclude(hours_whole__isnull=True).only("pk", "hours_whole"):
        Contribution.objects.filter(pk=contribution.pk).update(hours=Decimal(contribution.hours_whole))


class Migration(migrations.Migration):

    dependencies = [
        ("contributions", "0002_limit_description_length"),
    ]

    operations = [
        migrations.AddField(
            model_name="contribution",
            name="hours_whole",
            field=models.PositiveSmallIntegerField(
                blank=True,
                null=True,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(24),
                ],
            ),
        ),
        migrations.RunPython(round_to_whole_hours, back_to_decimals),
        migrations.RemoveField(model_name="contribution", name="hours"),
        migrations.RenameField(model_name="contribution", old_name="hours_whole", new_name="hours"),
    ]
