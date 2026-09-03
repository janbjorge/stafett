/* Progressive enhancement for the control plane.
 *
 * Deliberately tiny and framework-free: all real state lives on the server.
 * Lives in a file rather than inline so the CSP needs no 'unsafe-inline'.
 */
(function () {
  "use strict";

  /* DLQ bulk select: keep the "Replay selected (N)" button in step with the
   * checkboxes, and let the header checkbox toggle the visible rows. */
  function syncBulkReplay(root) {
    var form = root.querySelector("[data-bulk-replay]");
    if (!form) return;

    var boxes = Array.prototype.slice.call(
      form.querySelectorAll("input[name='job_id']")
    );
    var button = form.querySelector("[data-bulk-submit]");
    var toggle = form.querySelector("[data-bulk-toggle]");
    var selected = boxes.filter(function (box) {
      return box.checked;
    }).length;

    if (button) {
      button.textContent = "Replay selected (" + selected + ")";
      button.disabled = selected === 0;
    }
    if (toggle) {
      toggle.checked = boxes.length > 0 && selected === boxes.length;
      toggle.indeterminate = selected > 0 && selected < boxes.length;
    }
  }

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (!(target instanceof HTMLInputElement)) return;

    if (target.hasAttribute("data-bulk-toggle")) {
      var form = target.closest("[data-bulk-replay]");
      if (!form) return;
      form.querySelectorAll("input[name='job_id']").forEach(function (box) {
        box.checked = target.checked;
      });
    }

    if (target.name === "job_id" || target.hasAttribute("data-bulk-toggle")) {
      syncBulkReplay(document);
    }
  });

  /* Copy the one-time token secret. Falls back silently on insecure origins
   * where navigator.clipboard is unavailable; the secret is selectable anyway. */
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

  /* Confirm destructive posts. htmx has hx-confirm, but revoke and bulk
   * replay are plain form submits so they need their own guard. */
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var message = form.getAttribute("data-confirm");
    if (!message) return;

    if (form.hasAttribute("data-bulk-replay")) {
      var count = form.querySelectorAll("input[name='job_id']:checked").length;
      if (count === 0) {
        event.preventDefault();
        return;
      }
      message = message.replace("{n}", String(count));
    }

    if (!window.confirm(message)) event.preventDefault();
  });

  /* Keep "updated Ns ago" honest between pushes.
   *
   * The server only pushes this label when a job actually changes, so on a
   * quiet queue it would otherwise sit at "just now" indefinitely. Ticking
   * locally from the pushed timestamp costs no requests. */
  function humanise(seconds) {
    if (seconds < 60) return seconds + "s";
    if (seconds < 3600) return Math.floor(seconds / 60) + "m";
    if (seconds < 86400) return Math.floor(seconds / 3600) + "h";
    return Math.floor(seconds / 86400) + "d";
  }

  /* Ticks once a second, but writes far less often than that: past a minute the
   * label only changes once a minute, and a background tab has nobody reading
   * it at all. Skipping the assignment when the text is unchanged keeps the
   * timer from dirtying style on every tick for the whole session. */
  function tickTimestamps() {
    if (document.hidden) return;

    document.querySelectorAll("[data-since]").forEach(function (element) {
      var since = Date.parse(element.getAttribute("data-since"));
      if (Number.isNaN(since)) return;

      var elapsed = Math.floor((Date.now() - since) / 1000);
      var label =
        elapsed < 1 ? "updated just now" : "updated " + humanise(elapsed) + " ago";
      if (element.textContent !== label) element.textContent = label;
    });
  }

  /* Catch up on return: the ticks that fired while hidden did nothing, so the
   * label would otherwise show the age it had when the tab went away. */
  document.addEventListener("visibilitychange", tickTimestamps);

  /* Re-sync after htmx replaces a table body or pushes a new timestamp. */
  document.addEventListener("htmx:afterSwap", function () {
    syncBulkReplay(document);
    tickTimestamps();
  });

  syncBulkReplay(document);
  tickTimestamps();
  setInterval(tickTimestamps, 1000);
})();
