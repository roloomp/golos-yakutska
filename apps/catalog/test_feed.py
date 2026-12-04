from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qsl

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.polls import rounds as polls
from apps.polls.models import Ballot, ContestCycle, ContestWinner, Vote, VotingRound
from apps.testing import CatalogCase, CheckpointCase, CityCase

from .models import Comment, Initiative, Photo, Territory

Status = Initiative.Status


class CatalogFeedTemplateTests(SimpleTestCase):
    def test_home_shows_panorama_and_one_proposal_button(self):
        request = RequestFactory().get(reverse("catalog:index"))
        html = render_to_string("catalog/index.html", {"write_enabled": True}, request=request)

        hero = html.split('<section class="hero">', 1)[1].split("</section>", 1)[0]
        self.assertEqual(hero.count('class="button'), 1)
        self.assertIn(f'href="{reverse("catalog:create")}"', hero)
        self.assertIn("Расскажите, что можно улучшить во дворе, районе или во всём Якутске.", hero)
        self.assertIn("brand/yakutsk-banner.webp", html)
        self.assertIn('id="mascot-tip"', html)
        self.assertIn('id="mascot-tip-close"', html)
        self.assertIn('id="mascot-tip-reopen"', html)
        self.assertIn('class="cards home-cards"', html)

    def test_filtered_catalog_keeps_proposal_and_search_filters(self):
        request = RequestFactory().get(
            reverse("catalog:index"), {"q": "фонари", "topic": "light", "sort": "oldest", "territory": ""},
        )
        html = render_to_string("catalog/index.html", {"write_enabled": True}, request=request)

        self.assertIn("Каталог инициатив", html)
        self.assertNotIn("brand/yakutsk-banner.webp", html)
        create = reverse("catalog:create")
        self.assertIn(f'href="{create}?kind=local"', html)
        self.assertIn(f'href="{create}?kind=contest"', html)
        self.assertIn('class="catalog-search"', html)
        self.assertNotIn("header-search", html)
        self.assertIn('name="q" value="фонари"', html)
        self.assertIn('name="topic" value="light"', html)
        self.assertIn('name="sort" value="oldest"', html)
        self.assertIn('name="territory" value=""', html)


class CatalogFeedTests(CatalogCase):
    def test_city_cover_has_no_source_caption_and_yields_to_an_approved_photo(self):
        idea = self.initiative(status=Status.PUBLISHED)
        photo = Photo.objects.create(initiative=idea, image=b"test photo")
        response = self.client.get(self.url("index"))
        row = response.context["page"][0]
        self.assertIn("/static/city/yakutsk-", row["cover"])
        self.assertNotContains(response, "commons.wikimedia.org")
        self.assertNotContains(response, "Иллюстрация · Якутск")
        self.assertNotContains(response, self.url("photo", photo.pk))

        detail_url = self.url("detail", idea.pk)
        detail = self.client.get(detail_url)
        self.assertContains(detail, f'src="{row["cover"]}"')
        self.assertNotContains(detail, "Фото Якутска")
        self.assertNotContains(detail, "commons.wikimedia.org")
        self.assertNotContains(detail, self.url("photo", photo.pk))

        photo.approved = True
        photo.save(update_fields=["approved"])
        response = self.client.get(self.url("index"))
        self.assertContains(response, self.url("photo", photo.pk))
        detail = self.client.get(detail_url)
        self.assertContains(detail, self.url("photo", photo.pk))
        self.assertNotContains(detail, row["cover"])

    @override_settings(YANDEX_TILES_API_KEY="browser-test-key")
    def test_detail_map_loads_with_saved_point(self):
        idea = self.initiative(status=Status.PUBLISHED, latitude="0", longitude="129.732501")
        response = self.client.get(self.url("detail", idea.pk))
        self.assertContains(response, "Место инициативы")
        self.assertContains(response, "initiative-detail-map.js")
        self.assertNotContains(response, 'id="open-detail-map"')
        self.assertContains(response, 'id="detail-map-fallback"')
        self.assertContains(response, 'data-latitude="0.000000" data-longitude="129.732501"')
        self.assertContains(response, 'data-tiles-key="browser-test-key"')
        self.assertContains(response, "pt=129.732501%2C0.000000")
        self.assertNotContains(response, "https://unpkg.com/")
        self.assertNotContains(response, "https://tiles.api-maps.yandex.ru/")

    @override_settings(YANDEX_TILES_API_KEY="", MAP_LOCAL_FALLBACK=False)
    def test_detail_map_link_is_available_without_tiles_key(self):
        idea = self.initiative(status=Status.PUBLISHED)
        response = self.client.get(self.url("detail", idea.pk))
        self.assertContains(response, "Открыть точку в Яндекс Картах")
        self.assertNotContains(response, 'id="detail-map"')

    def test_detail_with_an_address_and_no_point_uses_address_search(self):
        idea = self.initiative(status=Status.PUBLISHED, latitude=None, longitude=None, address="Тестовая улица")
        response = self.client.get(self.url("detail", idea.pk))
        self.assertContains(response, "Точка на карте не указана.")
        self.assertContains(response, "Найти адрес в Яндекс Картах")
        self.assertNotContains(response, 'id="detail-map"')

    @override_settings(YANDEX_TILES_API_KEY="", MAP_LOCAL_FALLBACK=True)
    def test_catalog_and_poll_list_query_counts_do_not_grow_with_rows(self):
        for start, size in ((0, 1), (1, 5)):
            for _ in range(start, size):
                idea = self.initiative(status=Status.PUBLISHED)
                self.catalog_round(idea, VotingRound.State.OPEN)
                Comment.objects.create(initiative=idea, author=self.author, state=Comment.State.APPROVED)
                Comment.objects.create(initiative=idea, author=self.author, state=Comment.State.PENDING)
            with self.subTest(size=size):
                with self.assertNumQueries(6):
                    catalog = self.client.get(self.url("index"))
                with self.assertNumQueries(3):
                    voting = self.client.get(reverse("polls:index"))
                self.assertEqual([item["comment_count"] for item in catalog.context["page"]], [1] * size)
                self.assertEqual(len(voting.context["rounds"]), size)

    def test_detail_queries_do_not_grow_with_rounds_and_comments(self):
        idea = self.initiative(status=Status.PUBLISHED, category=self.yards)
        url = self.url("detail", idea.pk)
        self.client.force_login(self.other)
        live = self.catalog_round(idea, VotingRound.State.OPEN)
        Vote.objects.create(round=live, account=self.other, option=live.options.first())
        first = Comment.objects.create(
            initiative=idea, author=self.author, state=Comment.State.APPROVED, text="Первый комментарий",
        )
        with self.assertNumQueries(11):
            initial = self.client.get(url)
        self.assertEqual(len(initial.context["rounds"]), 1)

        other_live = self.catalog_round(idea, VotingRound.State.OPEN)
        frozen = self.catalog_round(idea, VotingRound.State.RESULTS_PUBLISHED, count=7)
        legacy = self.catalog_round(idea, VotingRound.State.RESULTS_PUBLISHED)
        Vote.objects.create(round=legacy, account=self.author, option=legacy.options.first())
        Comment.objects.bulk_create(
            Comment(initiative=idea, author=self.author, state=Comment.State.APPROVED, text=f"Комментарий {index}")
            for index in range(4)
        )
        with self.assertNumQueries(11):
            expanded = self.client.get(url)
        rounds = {round_["round_id"]: round_ for round_ in expanded.context["rounds"]}
        self.assertEqual({pk: row["participants"] for pk, row in rounds.items()}, {
            live.pk: 1, other_live.pk: 0, frozen.pk: 7, legacy.pk: 1,
        })
        self.assertEqual([pk for pk, row in rounds.items() if row["participation"]["hasVoted"]], [live.pk])
        self.assertIsNotNone(rounds[frozen.pk]["summary"])
        self.assertIsNone(rounds[legacy.pk]["summary"])
        self.assertEqual(len(expanded.context["comments"]), 5)

        with self.assertNumQueries(10):
            focused = self.client.get(reverse("catalog:comment_detail", args=[idea.pk, first.pk]))
        self.assertContains(focused, first.text)
        self.assertContains(focused, self.yards.name)
        self.assertEqual(len(focused.context["comments"]), 1)

    def test_search_and_territory_filter_hide_unpublished_and_keep_back_link(self):
        published = self.initiative(status=Status.PUBLISHED, title="Свет на площади", description="Новые ФОНАРИ")
        other_territory = self.initiative(
            status=Status.PUBLISHED, title="ФОНАРИ у школы", territory=self.second_territory.pk,
        )
        self.initiative(title="ФОНАРИ скрытая заявка")
        listing = self.url("index")
        response = self.client.get(listing, {"q": "фонари", "territory": self.territory.pk})
        self.assertContains(response, published.title)
        self.assertNotContains(response, other_territory.title)
        self.assertNotContains(response, "скрытая заявка")
        self.assertContains(response, self.url("detail", published.pk) + "?q=")
        detail = self.client.get(self.url("detail", published.pk), {"q": "фонари", "territory": self.territory.pk})
        self.assertContains(detail, listing + "?q=")
        empty = self.client.get(listing, {"q": "нет такого"})
        self.assertContains(empty, "По этим фильтрам ничего не найдено")
        invalid = self.client.get(listing, {"territory": "missing"})
        self.assertNotContains(invalid, published.title)
        self.assertIn("territory", invalid.context["form"].errors)

    def test_empty_catalog_and_pagination(self):
        listing = self.url("index")
        self.initiative()
        self.assertContains(self.client.get(listing), "Пока нет опубликованных инициатив")
        for index in range(21):
            self.initiative(status=Status.PUBLISHED, title=f"Двор {index:02}")
        page_one = self.client.get(listing, {"q": "Двор"})
        self.assertContains(page_one, "Двор 20")
        self.assertNotContains(page_one, "Двор 00")
        page_two = self.client.get(listing, {"q": "Двор", "page": "2"})
        self.assertContains(page_two, "Двор 00")
        self.assertContains(page_two, "&amp;page=2")

    def test_catalog_filters_separately_and_in_combination(self):
        first = self.initiative(status=Status.PUBLISHED, title="Ёлки на площади", category=self.yards)
        second = self.initiative(
            status=Status.PUBLISHED, title="Сквер", description="Посадить ЁЛКИ",
            territory=self.second_territory.pk, category=self.yards,
        )
        third = self.initiative(status=Status.PUBLISHED, title="Парковка", category=self.transport)
        self.catalog_round(first, VotingRound.State.OPEN)
        self.catalog_round(third, VotingRound.State.OPEN)
        self.catalog_round(second, VotingRound.State.DRAFT)

        for params, expected in (
            ({"q": "ёлки"}, {first.pk, second.pk}),
            ({"territory": self.territory.pk}, {first.pk, third.pk}),
            ({"topic": "yards"}, {first.pk, second.pk}),
            ({"voting": "open"}, {first.pk, third.pk}),
            ({"voting": "discussion"}, {second.pk}),
            ({"q": "ёлки", "territory": self.territory.pk, "topic": "yards", "voting": "open"}, {first.pk}),
        ):
            with self.subTest(params=params):
                response = self.client.get(self.url("index"), params)
                self.assertEqual({row["id"] for row in response.context["page"]}, expected)

    def test_old_draft_reaches_first_page_when_moderator_publishes_it(self):
        pending = self.initiative(status=Status.IN_MODERATION, title="Новая площадка для занятий спортом")
        Initiative.objects.filter(pk=pending.pk).update(created_at=timezone.now() - timedelta(days=30))
        existing = [self.initiative(status=Status.PUBLISHED).pk for _ in range(20)]
        listing = self.url("index")
        self.assertNotContains(self.client.get(listing), pending.title)

        moderator = Client()
        moderator.force_login(self.moderator)
        detail = self.url("detail", pending.pk)
        submission_id = moderator.get(detail).context["moderation_form"]["submission_id"].value()
        self.assertRedirects(moderator.post(self.url("moderate", pending.pk), {
            "action": "publish", "submission_id": submission_id or "",
        }), detail)

        response = self.client.get(listing)
        first = response.context["page"][0]
        self.assertEqual(first["id"], pending.pk)
        self.assertEqual(first["catalog_date"], pending.status_events.get(next_status=Status.PUBLISHED).created_at)
        self.assertContains(response, pending.title)
        self.assertEqual(self.client.get(listing, {"page": 2}).context["page"][0]["id"], existing[0])

    def test_catalog_sorts_by_actual_date_and_published_vote_totals(self):
        first = self.initiative(status=Status.PUBLISHED)
        second = self.initiative(status=Status.PUBLISHED)
        third = self.initiative(status=Status.PUBLISHED)
        Initiative.objects.filter(pk=second.pk).update(created_at=first.created_at - timedelta(days=1))
        Initiative.objects.filter(pk=third.pk).update(created_at=None)
        self.catalog_round(first, VotingRound.State.RESULTS_PUBLISHED, count=2)
        self.catalog_round(second, VotingRound.State.RESULTS_PUBLISHED, count=1)
        self.catalog_round(second, VotingRound.State.RESULTS_PUBLISHED, count=2)
        open_round = self.catalog_round(third, VotingRound.State.OPEN)
        option = open_round.options.first()
        for account in (self.author, self.other, self.organizer, self.moderator):
            Vote.objects.create(round=open_round, option=option, account=account)
        for _ in range(2):
            Comment.objects.create(initiative=first, author=self.author, state=Comment.State.APPROVED, text="Мнение")

        for sort, expected in (
            ("", [first.pk, second.pk, third.pk]),
            ("oldest", [second.pk, first.pk, third.pk]),
            ("votes", [second.pk, first.pk, third.pk]),
        ):
            with self.subTest(sort=sort):
                response = self.client.get(self.url("index"), {"sort": sort})
                self.assertEqual([row["id"] for row in response.context["page"]], expected)

    def test_catalog_pagination_retains_combined_parameters(self):
        listing = self.url("index")
        params = {
            "q": "Двор", "territory": self.territory.pk, "topic": "yards", "voting": "discussion", "sort": "oldest",
        }
        ids = [self.initiative(status=Status.PUBLISHED, category=self.yards).pk for _ in range(21)]
        first = self.client.get(listing, params)
        query = first.context["query_string"]
        self.assertEqual(dict(parse_qsl(query)), params)
        self.assertContains(first, f'?{query.replace("&", "&amp;")}&amp;page=2')
        self.assertEqual([row["id"] for row in first.context["page"]], ids[:20])
        second = self.client.get(f"{listing}?{query}&page=2")
        self.assertEqual(second.context["page"].number, 2)
        self.assertEqual([row["id"] for row in second.context["page"]], ids[20:])
        detail_url = f'{self.url("detail", ids[-1])}?{second.context["detail_query"]}'
        self.assertContains(second, f'href="{detail_url.replace("&", "&amp;")}#discussion"')
        detail = self.client.get(detail_url)
        self.assertEqual(detail.context["back_url"], f"{listing}?{query}&page=2")
        invalid_page = self.client.get(listing, {**params, "page": "invalid"})
        self.assertEqual(invalid_page.context["page"].number, 1)

    def test_catalog_invalid_choices_show_errors(self):
        self.initiative(status=Status.PUBLISHED)
        for field in ("territory", "topic", "voting", "sort"):
            with self.subTest(field=field):
                response = self.client.get(self.url("index"), {field: "invalid"})
                self.assertEqual(response.context["form"].errors.as_data()[field][0].code, "invalid_choice")
                self.assertContains(response, 'role="alert"')
                self.assertFalse(response.context["page"].object_list)

    def test_card_reuses_poll_endpoint_and_shows_only_published_results(self):
        initiative = self.initiative(status=Status.PUBLISHED)
        start = timezone.now() + timedelta(hours=1)

        def create_round(question):
            return polls.create_draft(
                organizer=self.organizer, initiative=initiative, question=question,
                organizer_name="Тестовый организатор", demo_review=True, purpose="Сбор мнений",
                results_use="Подготовить сводку", starts_at=start, ends_at=start + timedelta(hours=1),
            )

        round_ = create_round("Поставить фонари?")
        create_round("Скрытый черновик голосования")
        self.assertIsNone(polls.transition(round_id=round_.pk, organizer=self.organizer, action="schedule"))
        detail = self.url("detail", initiative.pk)
        self.author.gosuslugi_linked_at = timezone.now()
        self.author.save(update_fields=["gosuslugi_linked_at"])
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.author)
        target = f"{detail}#round-{round_.pk}"
        with patch("apps.polls.services.timezone.now", return_value=start):
            response = browser.get(detail)
            self.assertContains(response, "Поставить фонари?")
            self.assertNotContains(response, "Скрытый черновик голосования")
            self.assertContains(response, "Проголосовать")
            self.assertContains(Client().get(detail), "Войти, чтобы голосовать")
            self.assertContains(response, f'data-detail-url="{target}"')
            vote_url = reverse("polls:vote", args=[round_.pk])
            self.assertContains(response, 'name="csrfmiddlewaretoken"')
            data = {
                "option": round_.options.first().pk,
                "return_to": "initiative",
                "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            }
            self.assertRedirects(browser.post(vote_url, data), target)
            repeat = browser.post(vote_url, data, HTTP_ACCEPT="application/json")
            self.assertEqual(repeat.json()["code"], "ALREADY_VOTED")
            self.assertContains(browser.get(detail), "Вы уже голосовали")
            self.assertEqual(Vote.objects.filter(round=round_).count(), 1)
        with patch("apps.polls.services.timezone.now", return_value=round_.ends_at):
            for action in ("sync", "publish"):
                self.assertContains(Client().get(detail), "Итоги ещё не опубликованы")
                self.assertIsNone(polls.transition(
                    round_id=round_.pk, organizer=self.organizer, action=action,
                ))
        result = Client().get(detail)
        self.assertContains(result, "Участников: 1")
        self.assertNotContains(result, self.author.phone)
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, Status.PUBLISHED)


class CheckpointFeedTests(CheckpointCase):
    def test_change_district_and_override_filter(self):
        profile = reverse("accounts:profile")
        for key in ("gagarinsky", "gubinsky"):
            self.assertRedirects(self.client.post(profile, {"territory": key}), profile)
            self.user.refresh_from_db()
            self.assertEqual(self.user.territory_id, key)
        self.client.post(profile, {"territory": "unknown", "role": "MODERATOR"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.territory_id, "gubinsky")
        self.assertEqual(self.user.role, "RESIDENT")
        for url, local, other in (
            ("catalog:index", self.idea.title, self.other.title),
            ("polls:index", self.round.ballot.question, "Добавить дорожку?"),
        ):
            page = self.client.get(reverse(url))
            self.assertContains(page, local)
            self.assertNotContains(page, other)
            self.assertContains(self.client.get(reverse(url), {"territory": ""}), other)
            city = self.client.get(reverse(url), {"territory": "citywide"})
            self.assertContains(city, local)
            self.assertNotContains(city, other)
        self.client.post(profile, {"territory": ""})
        self.assertContains(self.client.get(reverse("catalog:index")), self.other.title)

    def test_vote_confirmation_storage_then_published_totals(self):
        endpoint = reverse("polls:vote", args=[self.round.pk])
        detail = reverse("catalog:detail", args=[self.idea.pk])
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            self.assertContains(self.client.get(detail), endpoint)
            form = {"option": self.round.options.first().pk, "return_to": "initiative"}
            page = self.client.post(endpoint, form, follow=True)
            self.assertContains(page, "Ваш голос учтён")
            self.assertEqual(self.client.post(endpoint, form).status_code, 409)
            self.assertEqual(Vote.objects.filter(round=self.round, account=self.user).count(), 1)
        self.client.force_login(self.organizer)
        endpoint = reverse("polls:transition", args=[self.round.pk])
        with patch("apps.polls.services.timezone.now", return_value=self.round.ends_at):
            self.client.post(endpoint, {"action": "sync"})
            self.client.post(endpoint, {"action": "publish"})
        self.assertContains(Client().get(detail), "Участников: 1")

    def test_limits_ignore_forwarded_identity_and_protect_accounts_across_peers(self):
        url = reverse("polls:status", args=[self.round.pk])
        with patch.dict("config.limits.RULES", {"polls:status": (10, 1)}):
            self.assertEqual(self.client.get(url).status_code, 200)
            with self.assertLogs("golos.security", level="WARNING") as logs:
                denied = self.client.get(url, REMOTE_ADDR="192.0.2.10")
            self.assertEqual(denied.status_code, 429)
            self.assertIn("Retry-After", denied)
            self.assertNotIn(self.user.phone, str(logs.output))
        register = reverse("accounts:register")
        anon = Client()
        with patch.dict("config.limits.RULES", {"accounts:register": (1, 0)}):
            anon.post(register, {})
            denied = anon.post(register, {}, HTTP_X_FORWARDED_FOR="192.0.2.10")
            self.assertEqual(denied.status_code, 429)
        self.assertEqual(anon.post(register, {"x": "a" * 65536}).status_code, 413)


class CityFeedTests(CityCase):
    def test_expanded_demo_creates_both_types_and_a_repeatable_contest(self):
        call_command("seed_city_demo", stdout=StringIO())
        for _ in range(2):
            call_command("seed_city_demo", expanded=True, stdout=StringIO())
        demo = Initiative.objects.filter(demo_slug__startswith="direction-")
        self.assertEqual(demo.filter(kind=Initiative.Kind.LOCAL).count(), 12)
        self.assertEqual(demo.filter(kind=Initiative.Kind.CONTEST).count(), 10)
        self.assertEqual(VotingRound.objects.filter(ballot__kind=Ballot.Kind.LOCAL).count(), 12)
        cycle = ContestCycle.objects.get(finished_at__isnull=True)
        self.assertEqual(cycle.qualifying_round.options.count(), 10)
        self.assertEqual(cycle.finalist_limit, 5)
        self.assertEqual(cycle.entries.filter(admitted=True).count(), 10)
        winners = ContestWinner.objects.select_related("cycle__final_round", "entry")
        self.assertEqual(winners.count(), 4)
        self.assertEqual(set(winners.values_list("status", flat=True)), set(ContestWinner.Status.values))
        winners_page = self.client.get(reverse("polls:winners"))
        for winner in winners:
            final = winner.cycle.final_round
            winning_option = final.options.get(candidate=winner.entry)
            self.assertEqual(final.published_counts[str(winning_option.pk)], winner.votes)
            self.assertContains(winners_page, winner.entry.title)
            self.assertContains(winners_page, winner.get_status_display())
        self.assertFalse(Vote.objects.exists())
        local = demo.filter(kind=Initiative.Kind.LOCAL).first()
        response = self.client.get(reverse("catalog:detail", args=[local.pk]))
        self.assertContains(response, "Демонстрационный пример")
        self.assertContains(response, "Поддержка локальной инициативы")

    def test_repeatable_demo_and_vote_count(self):
        for _ in range(2):
            call_command("seed_city_demo", stdout=StringIO())
        self.assertEqual(Initiative.objects.count(), 5)
        self.assertEqual(VotingRound.objects.count(), 2)
        round_ = VotingRound.objects.get(state="OPEN")
        self.author.gosuslugi_linked_at = timezone.now()
        self.author.save(update_fields=["gosuslugi_linked_at"])
        detail = reverse("catalog:detail", args=[round_.ballot.initiative_id])
        result = self.client.post(reverse("polls:vote", args=[round_.pk]),
                                  {"return_to": "initiative", "option": round_.options.first().pk}, follow=True)
        self.assertContains(result, "Ваш голос учтён")
        self.assertContains(self.client.get(detail), "Участников: 1")
        self.assertContains(self.client.get(detail), "Итоги ещё не опубликованы")
        self.assertNotContains(self.client.get(detail), self.author.phone)

    def test_demo_commands_work_after_unused_territories_are_deleted(self):
        keys = ("gagarinsky", "avtodorozhny")
        Territory.objects.filter(pk__in=keys).delete()
        call_command("seed_city_demo", stdout=StringIO())
        organizer = get_user_model().objects.get(role="ORGANIZER")
        call_command("seed_poll_initiative", organizer.pk, stdout=StringIO())
        self.assertIsNone(Initiative.objects.get(demo_slug="gagarina").territory_id)
        self.assertIsNone(Initiative.objects.get(title__startswith="Демо: ").territory_id)
        self.assertFalse(Territory.objects.filter(pk__in=keys).exists())

    def test_public_voting_filter(self):
        call_command("seed_city_demo", stdout=StringIO())
        open_idea = VotingRound.objects.get(state="OPEN").ballot.initiative
        url = reverse("catalog:index")
        response = self.client.get(url, {"territory": "", "voting": "open"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.context["page"]], [open_idea.pk])
        response = self.client.get(url, {"territory": "", "voting": "discussion"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(open_idea.pk, [row["id"] for row in response.context["page"]])
