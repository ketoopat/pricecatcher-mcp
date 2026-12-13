// The only script on the site: remember the language choice, filter the item list,
// and copy the "Copy for AI" text. Every page works without it.
(function () {
  document.querySelectorAll("a.lang[data-lang]").forEach(function (a) {
    a.addEventListener("click", function () {
      try { localStorage.setItem("lang", a.dataset.lang); } catch (e) {}
    });
  });
  try { localStorage.setItem("lang", document.documentElement.lang === "ms" ? "ms" : "en"); } catch (e) {}

  var q = document.getElementById("q");
  if (q) {
    var items = Array.prototype.slice.call(document.querySelectorAll("li[data-search]"));
    var none = document.getElementById("q-none");
    q.addEventListener("input", function () {
      var words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
      var shown = 0;
      items.forEach(function (li) {
        var hit = words.every(function (w) { return li.dataset.search.indexOf(w) !== -1; });
        li.hidden = !hit;
        if (hit) shown++;
      });
      document.querySelectorAll("section.group").forEach(function (s) {
        s.hidden = !s.querySelector("li[data-search]:not([hidden])");
      });
      none.hidden = shown > 0;
    });
  }

  document.querySelectorAll("button.copy").forEach(function (b) {
    b.addEventListener("click", function (ev) {
      ev.preventDefault();  // don't toggle the <details> it sits in
      var text = document.getElementById(b.dataset.target).textContent;
      var label = b.textContent;
      navigator.clipboard.writeText(text).then(function () {
        b.textContent = b.dataset.done;
        setTimeout(function () { b.textContent = label; }, 2000);
      }, function () { b.closest("details").open = true; });
    });
  });
})();
