import {createInitiativeMap} from "./initiative-map.js";

const input = document.getElementById("id_photos");
const preview = document.getElementById("photo-preview");
let urls = [];
input?.addEventListener("change", () => {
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

async function initLocationMap(container, retry) {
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
  tiles.on("loading", () => {
    error.hidden = true;
    retry.hidden = true;
  })
    .on("tileload", () => { selectCenter.disabled = false; })
    .on("tileerror", () => {
      error.hidden = false;
      retry.hidden = false;
    })
    .addTo(map);

  const marker = L.circleMarker(point ?? [0, 0], {
    radius: 8, color: "#fff", weight: 2, fillColor: "#154d91", fillOpacity: 1, interactive: false,
  });
  function setPoint(latlng) {
    const position = latlng.wrap();
    latitude.value = position.lat.toFixed(6);
    longitude.value = position.lng.toFixed(6);
    latitude.dispatchEvent(new Event("change", {bubbles: true}));
    marker.setLatLng(position).addTo(map);
    status.textContent = status.dataset.selected;
  }
  function selectPoint(latlng) {
    if (!selectCenter.disabled) setPoint(latlng);
  }
  if (point && latitude.value && longitude.value) {
    marker.addTo(map);
    status.textContent = status.dataset.selected;
  }
  map.on("click", ({latlng}) => selectPoint(latlng));
  selectCenter.addEventListener("click", () => selectPoint(map.getCenter()));
  selectCenter.hidden = false;
  document.getElementById("initiative-map-help").hidden = false;
  return {
    retryTiles() {
      tiles.redraw();
      container.focus();
    },
    clearPoint() {
      marker.remove();
      status.textContent = "";
    },
    showAddress({latitude, longitude}) {
      const position = L.latLng(latitude, longitude);
      map.setView(position, 17);
      setPoint(position);
    },
  };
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

const mapContainer = document.getElementById("initiative-map");
const mapRetry = document.getElementById("retry-initiative-map");
let mapRequest;
let locationMap;

async function openLocationMap() {
  if (mapRequest) return mapRequest;
  const error = document.getElementById("initiative-map-error");
  error.hidden = true;
  mapRetry.hidden = true;
  mapContainer.hidden = false;
  mapContainer.setAttribute("aria-busy", "true");
  mapRequest = initLocationMap(mapContainer, mapRetry).then(controls => {
    locationMap = controls;
    return controls;
  }).catch(() => {
    error.hidden = false;
    mapContainer.hidden = true;
    mapRetry.hidden = false;
    mapRequest = undefined;
    return null;
  }).finally(() => {
    mapContainer.removeAttribute("aria-busy");
  });
  return mapRequest;
}

mapRetry?.addEventListener("click", () => {
  if (locationMap) locationMap.retryTiles();
  else openLocationMap();
});
if (mapContainer) openLocationMap();

const findAddress = document.getElementById("find-initiative-address");
if (findAddress) {
  const form = findAddress.form;
  const address = form.elements.namedItem("address");
  const latitude = form.elements.namedItem("latitude");
  const longitude = form.elements.namedItem("longitude");
  const status = document.getElementById("address-search-status");
  let revision = 0;

  findAddress.hidden = false;
  document.getElementById("address-search-help").hidden = false;
  latitude.addEventListener("change", () => {
    revision++;
    status.textContent = "";
  });
  address.addEventListener("input", () => {
    revision++;
    if (status.textContent === findAddress.dataset.loading) status.textContent = "";
    if (latitude.value || longitude.value) {
      latitude.value = "";
      longitude.value = "";
      locationMap?.clearPoint();
      status.textContent = findAddress.dataset.changed;
    }
  });
  findAddress.addEventListener("click", async () => {
    const query = address.value.trim();
    if (!query) {
      status.textContent = findAddress.dataset.empty;
      address.focus();
      return;
    }
    const searchRevision = revision;
    findAddress.disabled = true;
    status.textContent = findAddress.dataset.loading;
    try {
      const body = new FormData();
      body.set("address", query);
      body.set("csrfmiddlewaretoken", form.elements.namedItem("csrfmiddlewaretoken").value);
      const response = await fetch(findAddress.dataset.url, {method: "POST", body});
      const match = await response.json();
      if (searchRevision !== revision) return;
      if (!response.ok) {
        status.textContent = match.message || findAddress.dataset.error;
        return;
      }
      const controls = await openLocationMap();
      if (searchRevision !== revision) return;
      if (!controls) throw new Error();
      controls.showAddress(match);
      status.textContent = match.address;
    } catch {
      if (searchRevision === revision) status.textContent = findAddress.dataset.error;
    } finally {
      findAddress.disabled = false;
    }
  });
}
