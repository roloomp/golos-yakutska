const toggle = document.querySelector(".menu-toggle");
const menu = document.getElementById("navigation");
const compact = window.matchMedia("(max-width: 46rem)");

function layout() {
  toggle.hidden = !compact.matches;
  menu.hidden = compact.matches;
  toggle.setAttribute("aria-expanded", String(!menu.hidden));
}
toggle.addEventListener("click", () => {
  menu.hidden = !menu.hidden;
  toggle.setAttribute("aria-expanded", String(!menu.hidden));
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && compact.matches && !menu.hidden) {
    layout();
    toggle.focus();
  }
});
compact.addEventListener("change", layout);
layout();

