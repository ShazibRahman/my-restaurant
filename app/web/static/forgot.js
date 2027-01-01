(function () {
  const cooldown = document.getElementById("forgot-cooldown");
  const live = document.getElementById("forgot-cooldown-live");
  const form = document.getElementById("forgot-form");
  const button = document.getElementById("forgot-submit");
  let seconds = cooldown ? (parseInt(cooldown.dataset.seconds || "0", 10) || 0) : 0;
  let submitting = false;
  let timer = null;

  function renderCountdown() {
    if (seconds <= 0) {
      if (cooldown) cooldown.hidden = true;
      if (button && !submitting) {
        button.disabled = false;
        button.textContent = "Send reset link";
      }
      if (live && !submitting) live.textContent = "You can request another reset link now.";
      return;
    }
    if (cooldown) {
      const minutes = Math.floor(seconds / 60);
      const rest = String(seconds % 60).padStart(2, "0");
      cooldown.textContent = "You can request another link in " + minutes + ":" + rest + ".";
    }
    if (button && !submitting) {
      button.disabled = true;
      button.textContent = "Send reset link";
    }
    seconds -= 1;
    timer = window.setTimeout(renderCountdown, 1000);
  }

  if (form && button) {
    form.addEventListener("submit", function (event) {
      if (button.disabled || submitting) {
        event.preventDefault();
        return;
      }
      submitting = true;
      if (timer) window.clearTimeout(timer);
      button.disabled = true;
      button.textContent = "Sending…";
    });
  }
  renderCountdown();
})();
