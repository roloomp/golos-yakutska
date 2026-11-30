from django.db import migrations

# Снимок data/source/data_Yakutsk.json. Для FK используются стабильные ключи.
TERRITORIES = (
    ('avtodorozhny', 'Автодорожный округ'),
    ('gagarinsky', 'Гагаринский округ'),
    ('gubinsky', 'Губинский округ'),
    ('oktyabrsky', 'Октябрьский округ'),
    ('promyshlenny', 'Промышленный округ'),
    ('saisarsky', 'Сайсарский округ'),
    ('stroitelny', 'Строительный округ'),
    ('tsentralny', 'Центральный округ'),
    ('kangalassy', 'Микрорайон Кангалассы'),
    ('markha', 'Микрорайон Марха'),
    ('magan', 'Село Маган'),
    ('prigorodny', 'Село Пригородный'),
    ('tabaga', 'Село Табага'),
    ('tulagino-kildyamsky', 'Тулагино-Кильдямский наслег'),
    ('khatassky', 'Хатасский наслег'),
)


def load_territories(apps, schema_editor):
    territory = apps.get_model("catalog", "Territory")
    territory.objects.using(schema_editor.connection.alias).bulk_create([
        territory(key=key, name=name) for key, name in TERRITORIES
    ], ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_catalog_fields")]

    operations = [migrations.RunPython(load_territories, migrations.RunPython.noop)]
