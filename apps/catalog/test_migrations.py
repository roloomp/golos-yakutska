import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

from apps.accounts.models import Role
from apps.testing import CatalogCase, user

from . import services
from .models import Category, Initiative, Territory

Status = Initiative.Status


class CatalogMigrationTests(CatalogCase):
    def test_migrations_load_exact_territory_names(self):
        data = json.loads(Path(settings.BASE_DIR, "data/source/data_Yakutsk.json").read_text(encoding="utf-8"))
        self.assertEqual(
            dict(Territory.objects.values_list("key", "name")),
            {item["value"]: item["label"] for item in data["districts"]},
        )


@override_settings(CATALOG_WRITE_ENABLED=True)
class CatalogConcurrencyTests(TransactionTestCase):
    def test_two_moderators_cannot_both_decide_the_same_submission(self):
        author = user(1)
        first = user(2, Role.MODERATOR)
        second = user(3, Role.MODERATOR)
        initiative = Initiative.objects.create(
            author=author, title="Заявка", description="Описание", status=Status.IN_MODERATION,
        )
        barrier = Barrier(2, timeout=5)

        def decide(moderator, action):
            try:
                barrier.wait()
                return services.moderate(initiative.pk, moderator, action, "Уточните место.")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            publish = pool.submit(decide, first, "publish")
            send_back = pool.submit(decide, second, "return")
            results = (publish.result(timeout=10), send_back.result(timeout=10))

        self.assertEqual(results.count(None), 1)
        event = initiative.status_events.get()
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, event.next_status)
        self.assertEqual(event.previous_status, Status.IN_MODERATION)


class CategoryMigrationTests(TransactionTestCase):
    def test_existing_topic_assignments_are_migrated(self):
        previous = [("catalog", "0009_submission_event_index")]
        connection = connections[DEFAULT_DB_ALIAS]
        author = user(1)
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(previous)
        old_model = executor.loader.project_state(previous).apps.get_model("catalog", "Initiative")
        expected = dict(old_model._meta.get_field("topic").choices)
        assignments = {}
        for topic in (*expected, ""):
            row = old_model.objects.create(author_id=author.pk, title="Старая инициатива", description="Описание",
                                           topic=topic)
            assignments[row.pk] = topic or None

        MigrationExecutor(connection).migrate(latest)
        self.assertEqual(dict(Category.objects.values_list("slug", "name")), expected)
        self.assertEqual(dict(Initiative.objects.values_list("pk", "category__slug")), assignments)
