import {createInitiativeMap} from "./initiative-map.js";

const container = document.getElementById("detail-map");
const error = document.getElementById("detail-map-error");
const retry = document.getElementById("retry-detail-map");
const fallback = document.getElementById("detail-map-fallback");
const point = [Number(container.dataset.latitude), Number(container.dataset.longitude)];
let tileLayer;

function showLoadError() {
  error.hidden = false;
  retry.hidden = false;
  fallback.hidden = false;
}

function startLoading() {
  error.hidden = true;
  retry.hidden = true;
  fallback.hidden = true;
}

async function showMap() {
  startLoading();
  container.hidden = false;
  try {
    const {map, tiles} = await createInitiativeMap(container, point, 16);
    tiles.on("loading", startLoading).on("basemaperror", showLoadError).addTo(map);
    L.circleMarker(point, {radius: 9, color: "#fff", weight: 3, fillColor: "#154d91", fillOpacity: 1})
      .addTo(map);
    tileLayer = tiles;
  } catch {
    container.hidden = true;
    showLoadError();
  }
}

retry.addEventListener("click", () => {
  if (tileLayer) tileLayer.redraw();
  else showMap();
});
showMap();
