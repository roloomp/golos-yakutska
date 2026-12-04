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
        integrity: "sha256-M3v8pcq9A7OYFbJwD+vis7ft9VkhxZzUn4jssyghIwM=",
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
  const yandex = container.querySelector(".initiative-map-attribution:not(.osm-credit)");
  const osm = container.querySelector(".osm-credit");
  container.querySelectorAll(".initiative-map-attribution").forEach(link => L.DomEvent.disableClickPropagation(link));
  const osmUrl = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const key = container.dataset.tilesKey;
  const tileUrl = key ? "https://tiles.api-maps.yandex.ru/v1/tiles/"
    + `?x={x}&y={y}&z={z}&lang=ru_RU&l=map&projection=web_mercator&apikey=${encodeURIComponent(key)}`
    : osmUrl;
  const tiles = L.tileLayer(tileUrl, {
    maxZoom: 20, maxNativeZoom: key ? 20 : 19, referrerPolicy: "strict-origin-when-cross-origin",
  });
  let canSwitch = Boolean(yandex && osm);
  let tileLoaded = false;
  tiles.on("loading", () => { tileLoaded = false; });
  tiles.on("tileload", () => { tileLoaded = true; });
  tiles.on("load", () => {
    // Частично загруженная подложка остаётся видимой. Переключаемся, если тайлы недоступны.
    if (tileLoaded || container.querySelector(".leaflet-tile-loaded")) return;
    if (!canSwitch) {
      tiles.fire("basemaperror");
      return;
    }
    canSwitch = false;
    yandex.hidden = true;
    osm.hidden = false;
    tiles.remove();
    tiles.options.maxNativeZoom = 19;
    tiles.setUrl(osmUrl, true).addTo(map);
  });
  return {map, tiles};
}
