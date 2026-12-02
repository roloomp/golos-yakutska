const input = document.getElementById("id_photos");
const preview = document.getElementById("photo-preview");
let urls = [];
input.addEventListener("change", () => {
  urls.forEach(url => URL.revokeObjectURL(url));
  urls = [];
  preview.replaceChildren();
  const files = Array.from(input.files);
  const invalid = files.length > 4 || files.some(file => file.size > 4 * 1024 ** 2);
  input.setCustomValidity(invalid ? "Можно выбрать до четырёх фотографий по 4 МБ." : "");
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

function initLocationMap() {
  const container = document.getElementById("initiative-map");
  const error = document.getElementById("initiative-map-error");
  const latitude = document.getElementById("id_latitude");
  const longitude = document.getElementById("id_longitude");
  const fields = [latitude, longitude];
  const readPoint = () => fields.every(field => field.validity.valid)
    ? fields.map(field => field.valueAsNumber)
    : null;

  container.hidden = false;
  const point = readPoint();
  const map = L.map(container, {scrollWheelZoom: false}).setView(point ?? [62.0281, 129.7325], point ? 16 : 12);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    referrerPolicy: "strict-origin-when-cross-origin",
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).on("loading", () => { error.hidden = true; })
    .on("tileerror", () => { error.hidden = false; })
    .addTo(map);

  const marker = L.circleMarker([0, 0], {
    radius: 8, color: "#fff", weight: 2, fillColor: "#154d91", fillOpacity: 1, interactive: false,
  });
  function showPoint(position) {
    if (position) marker.setLatLng(position).addTo(map);
    else marker.remove();
  }

  showPoint(point);
  map.on("click", ({latlng}) => {
    const position = latlng.wrap();
    latitude.value = position.lat.toFixed(6);
    longitude.value = position.lng.toFixed(6);
    showPoint(readPoint());
  });
  for (const field of fields) {
    field.addEventListener("change", () => {
      const position = readPoint();
      showPoint(position);
      if (position && !map.getBounds().contains(position)) map.panTo(position);
    });
  }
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
      advice.textContent = "Сначала выберите категорию.";
      categoryField.focus();
      return;
    }
    helper.disabled = true;
    advice.textContent = "Готовим подсказку…";
    try {
      const body = new FormData();
      for (const name of ["category", "title", "description", "solution", "csrfmiddlewaretoken"]) {
        body.set(name, helper.form.elements.namedItem(name).value);
      }
      const response = await fetch(helper.formAction, {method: "POST", body, headers: {Accept: "application/json"}});
      if (!response.ok) throw new Error();
      const {advice: text, message} = await response.json();
      advice.textContent = text || message || "Подсказка недоступна. Можно продолжить вручную.";
      use.hidden = !text;
    } catch {
      advice.textContent = "Подсказка недоступна. Можно продолжить вручную.";
    } finally {
      helper.disabled = false;
    }
  });
  use.addEventListener("click", () => {
    const solution = document.getElementById("id_solution");
    solution.value = [solution.value.trim(), advice.textContent].filter(Boolean).join("\n\n");
    solution.focus();
    use.hidden = true;
  });
}

function loadMapAsset(element, attributes) {
  return new Promise((resolve, reject) => {
    Object.assign(element, attributes, {crossOrigin: "anonymous"});
    element.addEventListener("load", resolve, {once: true});
    element.addEventListener("error", reject, {once: true});
    document.head.append(element);
  });
}

const openMap = document.getElementById("open-initiative-map");
openMap.hidden = false;
openMap.addEventListener("click", async () => {
  const error = document.getElementById("initiative-map-error");
  const css = document.createElement("link");
  const script = document.createElement("script");
  openMap.disabled = true;
  error.hidden = true;
  try {
    await Promise.all([
      loadMapAsset(css, {
        rel: "stylesheet", href: "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
        integrity: "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=",
      }),
      loadMapAsset(script, {
        src: "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
        integrity: "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=",
      }),
    ]);
    initLocationMap();
    openMap.hidden = true;
  } catch {
    css.remove();
    script.remove();
    error.hidden = false;
    openMap.disabled = false;
  }
});
