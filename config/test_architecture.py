import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

FORBIDDEN = {"views", "forms"}
CHECKED_APPS = ("polls", "accounts")


def foreign_imports(path, own_app):
    """Yield (line, module) for imports of `views`/`forms` of another app."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            targets = [node.module or "", *(f"{node.module}.{alias.name}" for alias in node.names)]
        else:
            continue
        for target in targets:
            parts = target.split(".")
            if len(parts) >= 3 and parts[0] == "apps" and parts[1] != own_app and parts[2] in FORBIDDEN:
                yield node.lineno, target


class ArchitectureTests(SimpleTestCase):
    def test_polls_and_accounts_do_not_import_views_or_forms_of_other_apps(self):
        found = []
        for app in CHECKED_APPS:
            for path in sorted(Path(settings.BASE_DIR, "apps", app).rglob("*.py")):
                if "migrations" in path.parts or path.name.startswith("test"):
                    continue
                found += [f"{path.relative_to(settings.BASE_DIR)}:{line} {target}"
                          for line, target in foreign_imports(path, app)]
        self.assertEqual(found, [])
