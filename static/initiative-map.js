function loadAsset(element, attributes) {
  return new Promise((resolve, reject) => {
    Object.assign(element, attributes);
    element.addEventListener("load", resolve, {once: true});
    element.addEventListener("error", reject, {once: true});
    document.head.append(element);
  });
}

export async function createInitiativeMap(container, center, zoom) {
  const css = document.createElement("link");
  const script = document.createElement("script");
  try {
    await Promise.all([
      loadAsset(css, {
        rel: "stylesheet", href: new URL("./vendor/leaflet-1.9.4/leaflet.css", import.meta.url).href,
        integrity: "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=",
      }),
      loadAsset(script, {
        src: new URL("./vendor/leaflet-1.9.4/leaflet.js", import.meta.url).href,
        integrity: "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=",
      }),
    ]);
  } catch (error) {
    css.remove();
    script.remove();
    throw error;
  }

  container.hidden = false;
  const map = L.map(container, {scrollWheelZoom: false, attributionControl: false, maxZoom: 20})
    .setView(center, zoom);
  // Контейнер только что показан: пересчитываем размер, иначе Leaflet может не запросить тайлы.
  requestAnimationFrame(() => map.invalidateSize());
  L.DomEvent.disableClickPropagation(container.querySelector(".initiative-map-attribution"));
  const tileUrl = "https://tiles.api-maps.yandex.ru/v1/tiles/"
    + `?x={x}&y={y}&z={z}&lang=ru_RU&l=map&projection=web_mercator&apikey=${encodeURIComponent(container.dataset.tilesKey)}`;
  const tiles = L.tileLayer(tileUrl, {maxZoom: 20, referrerPolicy: "strict-origin-when-cross-origin"});
  return {map, tiles};
}
