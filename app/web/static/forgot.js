(function () {
  const cooldown = document.getElementById("forgot-cooldown");
  const form = document.getElementById("forgot-form");
  const button = document.getElementById("forgot-submit");
  let seconds = cooldown ? (parseInt(cooldown.dataset.seconds || "0", 10) || 0) : 0;
  let submitting = false;

  function renderCountdown() {
    if (!cooldown) return;
    if (seconds <= 0) {
      cooldown.hidden = true;
      if (button && !submitting) {
        button.disabled = false;
        button.textContent = "Send reset link";
      }
      return;
    }
    const minutes = Math.floor(seconds / 60);
    const rest = String(seconds % 60).padStart(2, "0");
    cooldown.textContent = "You can request another link in " + minutes + ":" + rest + ".";
    if (button && !submitting) {
      button.disabled = true;
      button.textContent = "Send reset link";
    }
    seconds -= 1;
    window.setTimeout(renderCountdown, 1000);
  }

  if (form && button) {
    form.addEventListener("submit", function (event) {
      if (button.disabled || submitting) {
        event.preventDefault();
        return;
      }
      submitting = true;
      button.disabled = true;
      button.textContent = "Sending…";
    });
  }
  renderCountdown();
})();
