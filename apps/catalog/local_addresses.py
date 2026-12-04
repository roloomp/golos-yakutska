"""Small offline address index for the Yakutsk demo, derived from OpenStreetMap."""
import csv
import gzip
import re
from collections import defaultdict
from functools import lru_cache
from math import cos, radians

from django.conf import settings


def normalized(value):
    value = value.casefold().replace("ё", "е")
    value = re.sub(r"\b(?:г|город|якутск|ул|улица|дом|д)\b[.,]?", " ", value)
    for short, full in (("пр-т", "проспект"), ("просп.", "проспект "), ("пер.", "переулок ")):
        value = value.replace(short, full)
    return " ".join(re.sub(r"[,.;]", " ", value).split())


@lru_cache(maxsize=1)
def address_index():
    by_name, squares = defaultdict(list), defaultdict(list)
    with gzip.open(settings.BASE_DIR / "data/geocoding/yakutsk.tsv.gz", "rt", encoding="utf-8") as source:
        for street, house, latitude, longitude in csv.reader(source, delimiter="\t"):
            lat, lon = float(latitude), float(longitude)
            row = {"address": f"Якутск, {street}, {house}", "latitude": lat, "longitude": lon}
            by_name[normalized(f"{street} {house}")].append(row)
            squares[int(lat * 100), int(lon * 100)].append(row)
    return by_name, squares


def find_address(query):
    matches = address_index()[0].get(normalized(query), ())
    # Several distinct buildings can share a label. Ask the user to select a point.
    if len(matches) == 1:
        return matches[0]
    return None


def nearest_address(lat, lon):
    x, y = int(lat * 100), int(lon * 100)
    squares = address_index()[1]
    near = (row for i in range(x-1, x+2) for j in range(y-1, y+2) for row in squares.get((i, j), ()))
    scale = cos(radians(lat))

    def distance(row):
        return ((row["latitude"] - lat) ** 2 + ((row["longitude"] - lon) * scale) ** 2) * 111320**2

    best = min(near, key=distance, default=None)
    if best and distance(best) <= 80**2:
        return {**best, "latitude": lat, "longitude": lon}
    return None
