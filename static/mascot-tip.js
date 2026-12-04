(() => {
  const helper = document.getElementById("mascot-tip");
  const closeButton = document.getElementById("mascot-tip-close");
  const reopenButton = document.getElementById("mascot-tip-reopen");
  if (!helper || !closeButton || !reopenButton) return;

  const storageKey = "golos-mascot-tip-dismissed";
  const setDismissed = (dismissed) => {
    helper.hidden = dismissed;
    reopenButton.hidden = !dismissed;
    try {
      if (dismissed) sessionStorage.setItem(storageKey, "1");
      else sessionStorage.removeItem(storageKey);
    } catch {
      // The close and reopen buttons still work when browser storage is disabled.
    }
  };

  try {
    if (sessionStorage.getItem(storageKey) === "1") {
      helper.hidden = true;
      reopenButton.hidden = false;
    } else if (helper.dataset.startExpanded !== "true") {
      helper.hidden = true;
      reopenButton.hidden = false;
    }
  } catch {
    // Keep the helper visible when browser storage is disabled.
  }

  closeButton.addEventListener("click", () => {
    setDismissed(true);
    reopenButton.focus();
  });
  reopenButton.addEventListener("click", () => {
    setDismissed(false);
    closeButton.focus();
  });
})();
