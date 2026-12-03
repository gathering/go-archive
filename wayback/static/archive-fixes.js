// Added by pywb to every replayed page (inject_scripts in config.yaml), after
// wombat and before the page's own scripts.
//
// gathering.org from 2021 to 2024 (tg21 to tg24) was one React app. Two things
// it does do not work in replay:
// - A click on a link loads the next page as JSON from its API, which the
//   crawls never fetched: the app shows its 404 page. A full page load of the
//   same link replays fine, so links are followed that way.
// - It asks about cookies until the answer is stored, in localStorage and a
//   cookie named consent-state. Replay keeps neither from one page to the
//   next, so the answer is stored before the app looks for it.
(function () {
  var info = window.wbinfo;
  if (!info || !/^https?:\/\/www\.gathering\.org\//.test(info.url || "")) return;

  try {
    var now = Date.now();
    var state = JSON.stringify({ consents: {}, completedOnboarding: now, updated: now });
    window.localStorage.setItem("consent-state", state);
  } catch (e) { /* the app then asks, as before */ }

  // Before the app's own handlers, which listen further down
  window.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
    var href = a.href;  // wombat gives the original URL, https://www.gathering.org/...
    if (!/^https?:\/\/www\.gathering\.org\//.test(href)) return;
    if (href.split("#")[0] === (info.url || "").split("#")[0] && href.indexOf("#") >= 0) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    // The archive's address for it. pywb does not rewrite this script, so
    // location.href = href would leave the archive for the live site.
    window.location.assign(info.prefix + (info.request_ts || info.timestamp) + (info.mod || "") + "/" + href);
  }, true);
})();
