// Окно согласия на обработку персональных данных при регистрации.
// Без JavaScript остаётся обычный флажок в форме, сервер в любом случае требует согласие.
const form = document.querySelector("form[data-consent-form]");
const dialog = document.getElementById("consent-dialog");

if (form && dialog && typeof dialog.showModal === "function") {
  const checkbox = form.elements.personal_data_consent;
  const field = document.getElementById("consent-field");
  const submit = form.querySelector("button[type=submit]");
  let confirmed = false;

  // Флажок нужен только без JavaScript: окно ставит его само.
  field.hidden = true;

  form.addEventListener("submit", (event) => {
    if (confirmed) {
      confirmed = false;
      return;
    }
    // Не пропускаем событие к form-once.js, пока согласие не получено.
    event.preventDefault();
    event.stopPropagation();
    dialog.showModal();
  });

  dialog.querySelector("[data-consent-accept]").addEventListener("click", () => {
    checkbox.checked = true;
    confirmed = true;
    dialog.close();
    form.requestSubmit();
  });

  dialog.querySelector("[data-consent-decline]").addEventListener("click", () => {
    checkbox.checked = false;
    dialog.close();
    submit.focus();
  });
}
