(function () {
  window.formatMoney = function (cents, symbol) {
    return (symbol || "") + Math.floor(cents / 100) + "." + String(cents % 100).padStart(2, "0");
  };
})();
