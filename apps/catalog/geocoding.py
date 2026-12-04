import json
from math import isfinite
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from django.conf import settings


class GeocoderUnavailable(Exception):
    pass


class GeocoderAccessDenied(GeocoderUnavailable):
    pass


def find_address(address):
    return _lookup(address, ll="129.7325,62.0281", spn="1,0.5")


def reverse_address(latitude, longitude):
    match = _lookup(f"{longitude},{latitude}", kind="house", sco="longlat")
    if match:
        # Keep the selected point, even when the provider returns a building centroid.
        return {**match, "latitude": latitude, "longitude": longitude}
    return None


def _lookup(address, **params):
    query = urlencode({
        "apikey": settings.YANDEX_GEOCODER_API_KEY,
        "geocode": address,
        **params,
        "lang": "ru_RU",
        "format": "json",
        "results": 1,
    })
    try:
        with urlopen(f"https://geocode-maps.yandex.ru/v1/?{query}", timeout=5) as response:
            data = json.loads(response.read(65536))
        matches = data["response"]["GeoObjectCollection"]["featureMember"]
        if not matches:
            return None
        match = matches[0]["GeoObject"]
        metadata = match["metaDataProperty"]["GeocoderMetaData"]
        if metadata["precision"] != "exact":
            return None
        longitude, latitude = map(float, match["Point"]["pos"].split())
        label = metadata["text"]
        if not (
            isinstance(label, str) and label.strip() and isfinite(latitude) and isfinite(longitude)
            and len(label) <= 240 and abs(latitude) <= 90 and abs(longitude) <= 180
        ):
            raise GeocoderUnavailable
    except HTTPError as error:
        if error.code in (401, 403):
            raise GeocoderAccessDenied from None
        raise GeocoderUnavailable from None
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
        raise GeocoderUnavailable from None
    return {"latitude": latitude, "longitude": longitude, "address": label}
