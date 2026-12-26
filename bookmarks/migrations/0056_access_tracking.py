from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bookmarks", "0055_tag_descriptions"),
    ]

    operations = [
        migrations.AddField(
            model_name="bookmark",
            name="access_count",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="enable_access_tracking",
            field=models.BooleanField(default=False),
        ),
    ]
