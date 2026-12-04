import base64
import hashlib
import json
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from apps.testing import CityCase

from .models import Initiative


class GeocodingTests(CityCase):
    @override_settings(YANDEX_TILES_API_KEY="", YANDEX_GEOCODER_API_KEY="", MAP_LOCAL_FALLBACK=True)
    def test_offline_round_trip_and_manual_refinement(self):
        self.assertContains(self.client.get(reverse("catalog:create")), "Показать моё местоположение")
        url = reverse("catalog:geocode")
        result = self.client.post(url, {"address": "ул. Лермонтова, д. 42"}).json()
        point = {"latitude": result["latitude"] + 0.00001, "longitude": result["longitude"]}
        reverse_match = self.client.post(url, point).json()
        self.assertEqual(reverse_match, {**point, "address": result["address"]})
        self.assertEqual(self.client.post(url, {"latitude": 10, "longitude": 10}).status_code, 404)
        for args in ({"latitude": "nan", "longitude": 5}, {"latitude": 100}, {"longitude": "inf"}):
            self.assertEqual(self.client.post(url, args).status_code, 400)
        self.client.post(reverse("catalog:create"), {
            **self.fields, "address": "Дорожка во дворе", "latitude": f'{point["latitude"]:.6f}',
            "longitude": f'{point["longitude"]:.6f}',
        })
        idea = Initiative.objects.get()
        self.assertAlmostEqual(float(idea.latitude), point["latitude"])
        self.assertEqual(idea.address, "Дорожка во дворе")

    @override_settings(YANDEX_TILES_API_KEY="tiles", YANDEX_GEOCODER_API_KEY="server")
    @patch("apps.catalog.geocoding.urlopen")
    def test_provider_house_center_does_not_move_selected_pin(self, request):
        result = {"GeoObject": {"Point": {"pos": "129.74 62.04"}, "metaDataProperty": {
            "GeocoderMetaData": {"precision": "exact", "text": "Якутск, тестовый дом"}}}}
        request.return_value = BytesIO(json.dumps({
            "response": {"GeoObjectCollection": {"featureMember": [result]}}}).encode())
        point = {"longitude": 129.74012, "latitude": 62.04001}
        response = self.client.post(reverse("catalog:geocode"), point)
        self.assertEqual(response.json(), {**point, "address": "Якутск, тестовый дом"})
        self.assertIn("geocode=129.74012%2C62.04001", request.call_args.args[0])

    @override_settings(YANDEX_TILES_API_KEY="", MAP_LOCAL_FALLBACK=True)
    def test_map_respects_visibility_search_and_filters(self):
        self.client.post(reverse("catalog:create"), self.fields)
        idea = Initiative.objects.get()
        url = reverse("catalog:index")
        self.assertEqual(self.client.get(url, {"q": idea.title}).context["map_points"], [])
        idea.status = Initiative.Status.PUBLISHED
        idea.save()
        home = self.client.get(url)
        self.assertContains(home, 'id="catalog-map"')
        self.assertEqual([p["id"] for p in home.context["map_points"]], [idea.pk])
        points = self.client.get(url, {"topic": "light", "q": "свет"}).context["map_points"]
        self.assertEqual([p["id"] for p in points], [idea.pk])
        self.assertEqual(self.client.get(url, {"topic": "other"}).context["map_points"], [])


class MapAssetIntegrityTests(SimpleTestCase):
    def test_browser_integrity_matches_the_shipped_leaflet_files(self):
        static = settings.BASE_DIR / "static"
        loader = (static / "initiative-map.js").read_text()
        for filename in ("leaflet.js", "leaflet.css"):
            asset = (static / "vendor" / "leaflet-1.9.4" / filename).read_bytes()
            digest = base64.b64encode(hashlib.sha256(asset).digest()).decode()
            self.assertIn(f'sha256-{digest}', loader)
