document.querySelectorAll(".vote-form").forEach((form) => {
    function openDetails() {
        const target = new URL(form.dataset.detailUrl, window.location.href);
        if (target.pathname === window.location.pathname && target.search === window.location.search) {
            window.history.replaceState(null, "", target);
            window.location.reload();
        } else {
            window.location.assign(target);
        }
    }

    const button = form.querySelector("button");
    const message = form.querySelector(".vote-status");
    const refresh = form.querySelector(".vote-refresh");

    async function recoverStatus() {
        message.textContent = "Проверяем доступ...";
        try {
            const response = await fetch(form.dataset.statusUrl, {cache: "no-store", signal: AbortSignal.timeout(10000)});
            if (!response.ok) throw new Error();
            const status = await response.json();
            if (status.hasVoted === true || status.canVote === false) {
                openDetails();
            } else if (status.hasVoted === false && status.canVote === true) {
                message.textContent = "На сервере пока нет вашего голоса. Можно отправить его ещё раз.";
                button.disabled = false;
            } else {
                throw new Error();
            }
        } catch {
            message.textContent = "Не удалось проверить статус голосования.";
            refresh.hidden = false;
        }
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (button.disabled) return;
        const chosen = form.querySelector("input[name=option]:checked");
        if (!chosen || !window.confirm("Подтвердить голос «" + chosen.labels[0].textContent.trim() + "»? Изменить выбор после отправки нельзя.")) return;
        button.disabled = true;
        message.textContent = "Отправляем голос...";
        try {
            const response = await fetch(form.action, {
                method: "POST",
                signal: AbortSignal.timeout(18000),
                body: new FormData(form),
                headers: {Accept: "application/json"},
            });
            const result = await response.json();
            if (response.ok && result.saved === true) {
                openDetails();
                return;
            }
            if (result.code === "INVALID_OPTION" || result.code === "RATE_LIMITED") {
                message.textContent = result.message;
                button.disabled = false;
                return;
            }
        } catch {
            // Check server state before allowing another submission.
        }
        await recoverStatus();
    });

    refresh.addEventListener("click", (event) => {
        event.preventDefault();
        openDetails();
    });

    window.addEventListener("pageshow", (event) => {
        if (event.persisted && button.disabled) recoverStatus();
    });
});
