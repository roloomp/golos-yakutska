// Пока форма отправляется, повторная отправка недоступна.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!form.matches("form[data-once]")) return;
  if (form.dataset.sent) {
    event.preventDefault();
    return;
  }
  form.dataset.sent = "1";
  for (const button of form.querySelectorAll("button[type=submit]:enabled")) {
    // У выбранной кнопки значение должно попасть в данные формы.
    if (button === event.submitter && button.name) continue;
    button.dataset.disabledOnSubmit = "";
    button.disabled = true;
  }
});

window.addEventListener("pageshow", () => {
  for (const form of document.querySelectorAll("form[data-once]")) {
    delete form.dataset.sent;
    for (const button of form.querySelectorAll("[data-disabled-on-submit]")) {
      delete button.dataset.disabledOnSubmit;
      button.disabled = false;
    }
  }
});
