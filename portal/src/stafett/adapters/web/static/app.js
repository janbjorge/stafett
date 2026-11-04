/* Progressive enhancement for the control plane.
 *
 * Deliberately tiny and framework-free: all real state lives on the server.
 * Lives in a file rather than inline so the CSP needs no 'unsafe-inline'.
 */
(function () {
  "use strict";

  /* Copy a block's text, such as the quickstart. Falls back silently on
   * insecure origins where navigator.clipboard is unavailable; the text is
   * selectable anyway. */
  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-copy]");
    if (!button) return;
    event.preventDefault();

    var source = document.querySelector(button.getAttribute("data-copy"));
    if (!source || !navigator.clipboard) return;

    navigator.clipboard.writeText(source.textContent.trim()).then(function () {
      var original = button.textContent;
      button.textContent = "Copied";
      setTimeout(function () {
        button.textContent = original;
      }, 1200);
    });
  });

  /* Confirm destructive posts. htmx has hx-confirm, but these are plain form
   * submits so they need their own guard. */
  document.addEventListener("submit", function (event) {
    var message = event.target.getAttribute("data-confirm");
    if (message && !window.confirm(message)) event.preventDefault();
  });
})();
