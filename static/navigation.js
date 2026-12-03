const toggle = document.querySelector(".menu-toggle");
const menu = document.getElementById("navigation");
const compact = window.matchMedia("(max-width: 46rem)");

const preferences = document.querySelector(".header-preferences");
const search = document.querySelector(".header-search");

function showMenu(open) {
  menu.hidden = !open;
  preferences.hidden = compact.matches && !open;
  toggle.setAttribute("aria-expanded", String(open));
}

function layout() {
  toggle.hidden = !compact.matches;
  showMenu(!compact.matches);
}
toggle.addEventListener("click", () => {
  search.open = false;
  showMenu(menu.hidden);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && search.open) {
    search.open = false;
    search.querySelector("summary").focus();
    return;
  }
  if (event.key === "Escape" && compact.matches && !menu.hidden) {
    layout();
    toggle.focus();
  }
});
compact.addEventListener("change", layout);
layout();

<<<<<<< Updated upstream
=======
const languageLink = document.querySelector(".language-switcher a");
const languageNote = document.getElementById("language-form-note");

function keepFormOpen() {
  languageLink.target = "_blank";
  languageLink.setAttribute("aria-describedby", languageNote.id);
  languageNote.hidden = false;
}

for (const eventName of ["input", "change"]) {
  document.addEventListener(eventName, event => {
    if (event.target.form) keepFormOpen();
  });
}
languageLink.addEventListener("click", () => { languageLink.hash = window.location.hash; });

const lowVisionButton = document.querySelector(".display-size");
const lowVisionKey = "golos-low-vision";

function setLowVision(enabled) {
  document.documentElement.classList.toggle("low-vision", enabled);
  lowVisionButton.setAttribute("aria-pressed", String(enabled));
}

try {
  setLowVision(localStorage.getItem(lowVisionKey) === "on");
} catch {
  setLowVision(document.documentElement.classList.contains("low-vision"));
}
lowVisionButton.hidden = false;
lowVisionButton.addEventListener("click", () => {
  const enabled = lowVisionButton.getAttribute("aria-pressed") !== "true";
  setLowVision(enabled);
  try {
    localStorage.setItem(lowVisionKey, enabled ? "on" : "off");
  } catch {
    // Режим действует на текущей странице, даже если хранилище браузера недоступно.
  }
});

search.addEventListener("toggle", () => {
  if (search.open) {
    if (compact.matches) showMenu(false);
    search.querySelector("input").focus();
  }
});
document.addEventListener("click", event => {
  if (search.open && !search.contains(event.target)) search.open = false;
});
>>>>>>> Stashed changes
