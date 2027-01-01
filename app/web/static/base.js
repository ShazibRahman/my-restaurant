(function () {
  const summary = document.querySelector(".flash.err[role='alert']");
  if (!summary) return;
  summary.tabIndex = -1;
  try { summary.focus({preventScroll: true}); } catch (e) { summary.focus(); }
})();
