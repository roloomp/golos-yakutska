import os
from contextlib import contextmanager
from datetime import timedelta
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalog.corrections import request_correction
from apps.catalog.models import Category, Comment, CommentReport, Favorite, Initiative, Photo, StatusEvent, Territory
from apps.polls.models import VotingRound
from apps.surveys.models import Survey
from apps.testing import CityCase, account, create_round

WIDTHS = (320, 375, 390, 430)


@skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "1", "Set RUN_BROWSER_TESTS=1 to run Chromium checks.")
@override_settings(
    PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True, AI_BACKEND="example",
    PASSWORD_RESET_ORIGIN="https://accounts.example.com", SECURE_SSL_REDIRECT=False,
    SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False,
)
class ResponsiveTests(StaticLiveServerTestCase):
    @contextmanager
    def browser(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright, playwright.chromium.launch(
            channel=os.environ.get("PLAYWRIGHT_CHANNEL"),
        ) as browser:
            yield browser

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.author = account(201)
        self.moderator = account(202, role=Role.MODERATOR)
        self.organizer = account(203, role=Role.ORGANIZER)
        self.admin = User.objects.create_superuser("+79140000204")
        self.moderator.user_permissions.add(Permission.objects.get(codename="view_statistics"))
        territory = Territory.objects.create(key="mobile", name="Микрорайон с длинным вымышленным названием")
        category = Category.objects.create(slug="mobile", name="Благоустройство вымышленного двора")
        self.published, self.draft, self.pending = [
            Initiative.objects.create(
                title=f"Освещение вымышленной дорожки · {state.label}",
                description="Добавить фонари у пешеходной дорожки.",
                address="Вымышленная улица, длинное название двора",
                solution="Установить освещение", status=state, territory=territory, category=category,
                author=self.author, latitude=62, longitude=129,
            )
            for state in (Initiative.Status.PUBLISHED, Initiative.Status.DRAFT, Initiative.Status.IN_MODERATION)
        ]
        StatusEvent.objects.create(
            initiative=self.pending, actor=self.author, previous_status=Initiative.Status.DRAFT,
            next_status=Initiative.Status.IN_MODERATION,
        )
        Photo.objects.create(initiative=self.draft, image=CityCase.upload("JPEG").read())
        Favorite.objects.create(account=self.author, initiative=self.published)
        request_correction(
            self.published.pk, self.author, title=self.published.title,
            description="Уточнить место установки фонарей.", solution=self.published.solution,
            reason="В сообщении уточнили длину дорожки.",
        )
        self.correction = self.published.corrections.get()
        self.comment = Comment.objects.create(
            initiative=self.published, author=self.author, text="Здесь пригодятся фонари.",
            state=Comment.State.APPROVED,
        )
        Comment.objects.create(initiative=self.published, author=self.author, text="Заявка на проверке.")
        CommentReport.objects.create(
            initiative=self.published, comment=self.comment, reporter=self.organizer, reason="Проверьте комментарий.",
        )
        now = timezone.now()
        self.active_round = create_round(self.organizer, self.published, now - timedelta(minutes=7))
        self.active_round.state = VotingRound.State.SCHEDULED
        self.active_round.save(update_fields=["state"])
        self.results_round = create_round(self.organizer, self.published, now - timedelta(days=1))
        self.results_round.state = VotingRound.State.RESULTS_PUBLISHED
        self.results_round.published_counts = {str(self.results_round.options.first().pk): 2}
        self.results_round.save(update_fields=["state", "published_counts"])
        self.draft_round = create_round(self.organizer, self.published, now)
        self.survey = Survey.objects.create(
            initiative=self.published, organizer=self.organizer, organizer_name="Команда демо",
            purpose="Собрать мнения", results_use="Подготовить сводку",
            starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=1),
        )

    def session_cookie(self, user):
        client = Client()
        client.force_login(user)
        name = settings.SESSION_COOKIE_NAME
        return {"name": name, "value": client.cookies[name].value, "url": self.live_server_url}

    def context(self, browser, width, cookie=None):
        mobile = width in WIDTHS
        browser_context = browser.new_context(
            viewport={"width": width, "height": 850}, is_mobile=mobile, has_touch=mobile, locale="ru-RU",
        )
        browser_context.set_default_timeout(5000)
        if cookie is not None:
            browser_context.add_cookies([cookie])
        return browser_context

    def open(self, page, location):
        response = page.goto(self.live_server_url + location)
        self.assertEqual(response.status, 200)
        self.assertTrue(page.locator("h1:visible, #login-form").first.is_visible())

    def assert_fits(self, page, width):
        dimensions = page.evaluate("""
            () => {
                const root = document.documentElement;
                const outside = Array.from(document.querySelectorAll("main *"))
                    .filter(element => element.getBoundingClientRect().right > root.clientWidth + 1)
                    .slice(0, 5).map(element => element.id || element.className || element.tagName);
                return {width: root.clientWidth, document: root.scrollWidth, outside};
            }
        """)
        self.assertEqual(dimensions["width"], width, dimensions)
        self.assertLessEqual(dimensions["document"], width + 1, dimensions)

    def assert_touch_targets(self, page):
        short = page.locator(
            ".account-link, .menu-toggle, .head-search button, .head-search input, .nav-band a, "
            "main button, main .button, .discussion-jump, "
            ".form-actions > a, .pagination a, .page-action, .vote-option label, .count-rules summary, "
            ".form-field label:has(input[type=checkbox]), label[for=id_citywide]",
        ).evaluate_all("""
            elements => elements.filter(element => {
                const {height, width} = element.getBoundingClientRect();
                return height > 0 && (height < 44 || width < 44);
            }).map(element => element.innerText.trim() || element.className)
        """)
        self.assertEqual(short, [])

    def pages_by_role(self):
        public = self.published.pk
        comment = [public, self.comment.pk]
        correction = ("catalog:correction_review", [public, self.correction.pk])
        return (
            (None, (
                "catalog:index", ("catalog:detail", [public]), ("accounts:public_profile", [self.author.pk]),
                "polls:index", ("polls:detail", [self.active_round.pk]), ("polls:detail", [self.results_round.pk]),
                ("surveys:detail", [self.survey.pk]), "guide", "about", "accounts:login", "accounts:register",
                "accounts:password_reset", "accounts:password_recover", "admin:login",
            )),
            (self.author, (
                "catalog:mine", "catalog:favorites", "accounts:profile", "accounts:notifications",
                "accounts:password_change", "accounts:recovery_code", "accounts:data_export",
                "catalog:create", ("catalog:edit", [self.draft.pk]), ("catalog:submission_preview", [self.draft.pk]),
                ("catalog:corrections", [public]), correction, ("catalog:edit_comment", comment),
                ("surveys:detail", [self.survey.pk]), ("polls:detail", [self.active_round.pk]),
            )),
            (self.moderator, (
                "catalog:queue", ("catalog:detail", [self.pending.pk]), "catalog:comment_reports", correction,
                "catalog:statistics",
            )),
            (self.organizer, (
                "polls:organize", ("polls:manage", [self.draft_round.pk]), ("surveys:create", [public]),
                ("catalog:report_comment", comment),
            )),
            (self.admin, (
                "admin:index", "admin:accounts_user_changelist", ("admin:accounts_user_change", [self.author.pk]),
                ("admin:catalog_category_delete", [self.published.category_id]),
            )),
        )

    def test_page_layouts(self):
        roles = [(self.session_cookie(user) if user else None, pages) for user, pages in self.pages_by_role()]
        with self.browser() as browser:
            for width in (*WIDTHS, 1280):
                for cookie, pages in roles:
                    with self.context(browser, width, cookie) as context:
                        page = context.new_page()
                        for location in pages:
                            route, args = (location, []) if isinstance(location, str) else location
                            with self.subTest(width=width, route=route):
                                self.open(page, reverse(route, args=args))
                                self.assert_fits(page, width)
                                if width in WIDTHS and not route.startswith("admin:"):
                                    self.assert_touch_targets(page)

    def test_touch_navigation_and_vote_confirmation(self):
        voters = [(width, self.session_cookie(account(300 + width))) for width in WIDTHS]
        with self.browser() as browser:
            for width, cookie in voters:
                with self.subTest(width=width), self.context(browser, width, cookie) as context:
                    page = context.new_page()
                    self.open(page, reverse("catalog:index"))
                    menu = page.get_by_role("button", name="Меню")
                    menu.tap()
                    self.assertEqual(menu.get_attribute("aria-expanded"), "true")
                    self.assert_fits(page, width)
                    page.keyboard.press("Escape")
                    self.assertEqual(menu.get_attribute("aria-expanded"), "false")
                    menu.tap()
                    page.get_by_role("navigation", name="Основная навигация").get_by_text("Голосования").tap()
                    page.wait_for_url(self.live_server_url + reverse("polls:index"))
                    page.get_by_role("heading", name="Голосования", exact=True).wait_for()
                    page.locator(f'a[href="{reverse("polls:detail", args=[self.active_round.pk])}"]').tap()
                    page.get_by_text("Условия участия и организатор").tap()
                    self.assertTrue(page.get_by_text("Зачем проводится", exact=True).is_visible())
                    page.get_by_text("Голосовать", exact=True).tap()
                    page.locator(".vote-option label").first.tap()
                    self.assert_fits(page, width)
                    action = page.get_by_role("button", name="Проголосовать")
                    page.once("dialog", lambda dialog: dialog.dismiss())
                    action.tap()
                    self.assertTrue(action.is_enabled())
                    page.once("dialog", lambda dialog: dialog.accept())
                    action.tap()
                    page.get_by_text("Вы уже голосовали", exact=True).wait_for()
                    self.assert_fits(page, width)
                    self.assertEqual(page.get_by_role("link", name="Личный кабинет", exact=True).count(), 1)

    def test_mobile_author_and_moderator_actions(self):
        password = "Mobile-test-account-49"
        self.author.set_password(password)
        self.author.save(update_fields=["password"])
        moderator = self.session_cookie(self.moderator)
        edit = reverse("catalog:edit", args=[self.draft.pk])
        detail = reverse("catalog:detail", args=[self.draft.pk])
        with self.browser() as browser, self.context(browser, 320) as context:
            page = context.new_page()
            self.open(page, reverse("accounts:login"))
            page.locator("[name=username]").fill(self.author.phone)
            page.get_by_label("Пароль").fill(password)
            page.get_by_role("button", name="Войти").tap()
            page.wait_for_url(self.live_server_url + reverse("accounts:profile"))
            self.open(page, edit)
            page.route("https://unpkg.com/**", lambda route: route.abort())
            page.get_by_role("button", name="Открыть карту").tap()
            page.get_by_text("Не удалось загрузить карту.", exact=False).wait_for()
            self.assert_fits(page, 320)
            self.assertTrue(page.locator("fieldset").filter(has_text="Удалить ранее добавленные фото").is_visible())
            page.get_by_label("Широта объекта").fill("62.030000")
            page.get_by_label("Долгота объекта").fill("129.730000")
            page.get_by_role("button", name="На модерацию").tap()
            page.get_by_role("heading", name="Похожие инициативы").wait_for()
            self.assert_touch_targets(page)
            page.get_by_role("button", name="Всё равно отправить на модерацию").tap()
            page.get_by_text("Идея отправлена на модерацию.", exact=False).wait_for()
            with self.context(browser, 320, moderator) as review_context:
                review = review_context.new_page()
                self.open(review, reverse("catalog:queue"))
                review.locator(f'main a[href="{detail}"]').tap()
                review.get_by_label("Причина решения", exact=False).fill("Уточните место.")
                self.assert_fits(review, 320)
                self.assert_touch_targets(review)
                review.get_by_role("button", name="Вернуть на доработку").tap()
                review.get_by_text("Возвращена на доработку", exact=True).wait_for()
            self.open(page, detail)
            self.assertTrue(page.get_by_text("Уточните место.").is_visible())
            self.assert_fits(page, 320)
            self.open(page, reverse("surveys:detail", args=[self.survey.pk]))
            page.get_by_text("Каждый день", exact=True).tap()
            page.get_by_role("button", name="Отправить ответ").tap()
            page.get_by_text("Ваш ответ уже сохранён.", exact=True).wait_for()
            self.assert_fits(page, 320)
