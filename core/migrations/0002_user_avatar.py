from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="avatar",
            field=models.FileField(blank=True, null=True,
                                   upload_to="avatars/"),
        ),
        migrations.AddField(
            model_name="user",
            name="avatar_consent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
