import {createInitiativeMap} from "./initiative-map.js";

const container = document.getElementById("catalog-map");
const error = document.getElementById("catalog-map-error");
const panel = container.closest("details");
async function openMap() {
  if (!panel.open) return;
  panel.removeEventListener("toggle", openMap);
  try {
    const {map, tiles} = await createInitiativeMap(container, [62.0281, 129.7325], 12);
    tiles.on("loading", () => { error.hidden = true; })
      .on("basemaperror", () => { error.hidden = false; });
    const bounds = [];
    const groups = new Map();
    for (const point of JSON.parse(document.getElementById("catalog-points").textContent)) {
      const coords = [Number(point.latitude), Number(point.longitude)];
      const key = coords.join(",");
      if (!groups.has(key)) groups.set(key, {coords, points: []});
      groups.get(key).points.push(point);
    }
    for (const group of groups.values()) {
      const title = group.points.length === 1 ? group.points[0].title : `${group.points.length} инициатив`;
      const content = document.createElement("div");
      for (const point of group.points) {
        const link = document.createElement("a");
        link.href = point.url;
        link.textContent = point.title;
        content.append(link, document.createElement("br"));
      }
      L.marker(group.coords, {title}).addTo(map).bindPopup(content);
      bounds.push(group.coords);
    }
    map.fitBounds(bounds, {padding: [28, 28], maxZoom: 16});
    tiles.addTo(map);
  } catch {
    error.hidden = false;
  }
}
panel.addEventListener("toggle", openMap);
openMap();
