from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bookmarks", "0056_access_tracking"),
    ]

    operations = [
        migrations.AddField(
            model_name="bookmark",
            name="link_status",
            field=models.CharField(
                blank=True, default="", editable=False, max_length=12
            ),
        ),
        migrations.AddField(
            model_name="bookmark",
            name="link_http_status",
            field=models.PositiveSmallIntegerField(
                blank=True, editable=False, null=True
            ),
        ),
        migrations.AddField(
            model_name="bookmark",
            name="link_checked_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
