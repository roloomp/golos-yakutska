from django.db import migrations


def copy_topics_to_categories(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    Initiative = apps.get_model("catalog", "Initiative")
    database = schema_editor.connection.alias
    categories = Category.objects.using(database)
    initiatives = Initiative.objects.using(database)
    for slug, name in Initiative._meta.get_field("topic").choices:
        category, _ = categories.get_or_create(slug=slug, defaults={"name": name})
        initiatives.filter(topic=slug).update(category_id=category.pk)


def copy_categories_to_topics(apps, schema_editor):
    Initiative = apps.get_model("catalog", "Initiative")
    initiatives = Initiative.objects.using(schema_editor.connection.alias)
    initiatives.update(topic="")
    for slug, _ in Initiative._meta.get_field("topic").choices:
        initiatives.filter(category__slug=slug).update(topic=slug)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0010_initiative_category")]

    operations = [migrations.RunPython(copy_topics_to_categories, copy_categories_to_topics)]
