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

const helper = document.getElementById("assistant-button");
if (helper) {
  const advice = document.getElementById("advice-text");
  const use = document.getElementById("use-advice");
  helper.addEventListener("click", async event => {
    event.preventDefault();
    use.hidden = true;
    const topic = document.getElementById("id_topic").value;
    if (!topic) {
      advice.textContent = "Сначала выберите категорию.";
      document.getElementById("id_topic").focus();
      return;
    }
    helper.disabled = true;
    try {
      const body = new URLSearchParams({topic, csrfmiddlewaretoken: helper.form.elements.csrfmiddlewaretoken.value});
      const response = await fetch(helper.formAction, {method: "POST", body, headers: {Accept: "application/json"}});
      if (!response.ok) throw new Error();
      const {advice: text} = await response.json();
      advice.textContent = text || "Подсказка недоступна. Можно продолжить вручную.";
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
