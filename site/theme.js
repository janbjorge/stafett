/* Color-scheme boot and toggle.
 *
 * Loaded synchronously from the <head> so data-theme lands on <html> before
 * first paint; a deferred or inline script would flash the wrong theme for
 * dark-theme visitors. The default is light, whatever the OS prefers;
 * clicking a [data-theme-toggle] button stores the choice in localStorage,
 * and that choice wins on every later visit.
 *
 * The click handler is delegated to document because this script runs before
 * <body> exists.
 */
(function () {
  function stored() {
    try {
      var v = localStorage.getItem("theme");
      return v === "dark" || v === "light" ? v : null;
    } catch (e) {
      return null;
    }
  }

  function apply() {
    var theme = stored() || "light";
    document.documentElement.setAttribute("data-theme", theme);
    return theme;
  }

  apply();

  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest("[data-theme-toggle]");
    if (!btn) return;
    var next = apply() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("theme", next);
    } catch (e) {
      /* Storage blocked (private mode): the flip above still holds for
       * this page; the next load falls back to light. */
    }
  });
})();