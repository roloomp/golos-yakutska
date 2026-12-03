import {createInitiativeMap} from "./initiative-map.js";

const input = document.getElementById("id_photos");
const preview = document.getElementById("photo-preview");
let urls = [];
input.addEventListener("change", () => {
  urls.forEach(url => URL.revokeObjectURL(url));
  urls = [];
  preview.replaceChildren();
  const files = Array.from(input.files);
  const invalid = files.length > 4 || files.some(file => file.size > 4 * 1024 ** 2);
  input.setCustomValidity(invalid ? preview.dataset.invalid : "");
  if (invalid) {
    input.reportValidity();
    return;
  }
  files.forEach(file => {
    const img = document.createElement("img");
    img.alt = file.name;
    img.src = URL.createObjectURL(file);
    urls.push(img.src);
    preview.append(img);
  });
});

async function initLocationMap() {
  const container = document.getElementById("initiative-map");
  const error = document.getElementById("initiative-map-error");
  const latitude = document.getElementById("id_latitude");
  const longitude = document.getElementById("id_longitude");
  const selectCenter = document.getElementById("select-map-center");
  const status = document.getElementById("initiative-map-status");
  const lat = Number(latitude.value);
  const lng = Number(longitude.value);
  const point = latitude.value && longitude.value && Math.abs(lat) <= 90 && Math.abs(lng) <= 180
    ? [lat, lng] : null;

  const {map, tiles} = await createInitiativeMap(container, point ?? [62.0281, 129.7325], point ? 16 : 12);
  tiles.on("loading", () => { error.hidden = true; })
    .on("tileload", () => { selectCenter.disabled = false; })
    .on("tileerror", ({tile}) => {
      console.warn("Яндекс Карты: тайл не загрузился", tile?.src?.replace(/apikey=[^&]*/, "apikey=***"));
      error.hidden = false;
    })
    .addTo(map);

  const marker = L.circleMarker(point ?? [0, 0], {
    radius: 8, color: "#fff", weight: 2, fillColor: "#154d91", fillOpacity: 1, interactive: false,
  });
  function selectPoint(latlng) {
    if (selectCenter.disabled) return;
    const position = latlng.wrap();
    latitude.value = position.lat.toFixed(6);
    longitude.value = position.lng.toFixed(6);
    latitude.dispatchEvent(new Event("change", {bubbles: true}));
    marker.setLatLng(position).addTo(map);
    status.textContent = status.dataset.selected;
  }
  if (point) {
    marker.addTo(map);
    status.textContent = status.dataset.selected;
  }
  map.on("click", ({latlng}) => selectPoint(latlng));
  selectCenter.addEventListener("click", () => selectPoint(map.getCenter()));
  selectCenter.hidden = false;
  document.getElementById("initiative-map-help").hidden = false;
  container.focus();
}

const helper = document.getElementById("assistant-button");
if (helper) {
  const advice = document.getElementById("advice-text");
  const use = document.getElementById("use-advice");
  helper.addEventListener("click", async event => {
    event.preventDefault();
    use.hidden = true;
    const categoryField = document.getElementById("id_category");
    const category = categoryField.value;
    if (!category) {
      advice.textContent = helper.dataset.chooseCategory;
      categoryField.focus();
      return;
    }
    helper.disabled = true;
    advice.textContent = helper.dataset.loading;
    try {
      const body = new FormData();
      for (const name of ["category", "title", "description", "solution", "csrfmiddlewaretoken"]) {
        body.set(name, helper.form.elements.namedItem(name).value);
      }
      const response = await fetch(helper.formAction, {method: "POST", body, headers: {Accept: "application/json"}});
      if (!response.ok) throw new Error();
      const {advice: text, message} = await response.json();
      advice.textContent = text || message || helper.dataset.unavailable;
      use.hidden = !text;
    } catch {
      advice.textContent = helper.dataset.unavailable;
    } finally {
      helper.disabled = false;
    }
  });
  use.addEventListener("click", () => {
    const solution = document.getElementById("id_solution");
    solution.value = [solution.value.trim(), advice.textContent].filter(Boolean).join("\n\n");
    solution.dispatchEvent(new Event("input", {bubbles: true}));
    solution.focus();
    use.hidden = true;
  });
}

const openMap = document.getElementById("open-initiative-map");
if (openMap) openMap.hidden = false;
openMap?.addEventListener("click", async () => {
  const error = document.getElementById("initiative-map-error");
  openMap.disabled = true;
  error.hidden = true;
  try {
    await initLocationMap();
    openMap.hidden = true;
  } catch (reason) {
    console.error("Карта не открылась:", reason);
    error.hidden = false;
    openMap.disabled = false;
  }
});
