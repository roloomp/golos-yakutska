import {createInitiativeMap} from "./initiative-map.js";

const openMap = document.getElementById("open-detail-map");
const container = document.getElementById("detail-map");
const error = document.getElementById("detail-map-error");
openMap.hidden = false;
document.getElementById("detail-map-privacy").hidden = false;

openMap.addEventListener("click", async () => {
  openMap.disabled = true;
  error.hidden = true;
  const point = [Number(container.dataset.latitude), Number(container.dataset.longitude)];
  try {
    const {map, tiles} = await createInitiativeMap(container, point, 16);
    tiles.on("loading", () => { error.hidden = true; })
      .on("tileerror", ({tile}) => {
        console.warn("Яндекс Карты: тайл не загрузился", tile?.src?.replace(/apikey=[^&]*/, "apikey=***"));
        error.hidden = false;
      })
      .addTo(map);
    L.circleMarker(point, {radius: 9, color: "#fff", weight: 3, fillColor: "#154d91", fillOpacity: 1})
      .addTo(map);
    openMap.hidden = true;
    container.focus();
  } catch (reason) {
    console.error("Карта не открылась:", reason);
    error.hidden = false;
    openMap.disabled = false;
  }
});
