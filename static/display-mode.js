// Применяет режим для слабовидящих до отрисовки страницы, чтобы она не «прыгала». Подключается в <head> без defer.
(function () {
  try {
    if (localStorage.getItem("golos-low-vision") === "on") document.documentElement.classList.add("low-vision");
  } catch {
    // Без хранилища браузера режим включается только кнопкой на текущей странице.
  }
})();
