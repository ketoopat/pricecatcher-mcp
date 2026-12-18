// The page script. Every page works without it (AI tools read the plain HTML); with it:
// the visitor's area and list (kept in this browser only, no account), filters, search and
// sharing. It shows only numbers from the published files: it picks and sorts, never calculates
// a new price.
(function () {
  "use strict";
  var T = JSON.parse(document.getElementById("i18n").textContent);
  var LANG = document.body.dataset.lang;

  // ---------- small helpers ----------
  function store(key, value) {
    try {
      if (value === undefined) return JSON.parse(localStorage.getItem(key) || "null");
      localStorage.setItem(key, JSON.stringify(value));
    } catch (e) { return null; }
  }
  function fill(s, values) {
    return s.replace(/\{(\w+)\}/g, function (m, k) { return values[k] !== undefined ? values[k] : m; });
  }
  function money(x) {
    return "RM" + Number(x).toLocaleString("en-MY", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function pct(x) {  // same rounding rule as the build: never -0.0%
    var s = (x * 100).toFixed(1);
    if (s === "0.0" || s === "-0.0") return "";
    return (s.charAt(0) === "-" ? "" : "+") + s + "%";
  }
  function trendText(x) {
    var s = pct(x);
    if (!s) return { text: T.trend_flat, dir: "flat" };
    var up = s.charAt(0) === "+";
    return { text: fill(up ? T.trend_up : T.trend_down, { pct: s.slice(1) }), dir: up ? "up" : "down" };
  }
  function trendEl(x, cls) {  // the ▲/▼ in its own span, nudged into line with the digits (CSS)
    var tr = trendText(x), span = el(cls || "span", "chg " + tr.dir), t = tr.text;
    if (t.charAt(0) === "▲" || t.charAt(0) === "▼") {
      var a = el("span", "arrow", t.charAt(0));
      a.setAttribute("aria-hidden", "true");
      span.appendChild(a);
      t = " " + t.slice(1).trim();
    }
    span.appendChild(document.createTextNode(t));
    return span;
  }
  // "Remove all" asks first: in the page's own dialog when the Base UI islands have loaded
  // (islands.js), else the browser's. Calls then() only on yes.
  function confirmThen(message, then) {
    var ask = window.HT && window.HT.confirm ? window.HT.confirm(message) : Promise.resolve(window.confirm(message));
    ask.then(function (yes) { if (yes) then(); });
  }
  // Set a native <select> from here and tell its Base UI twin (islands.js) to show the new value.
  function setSelect(sel, value) {
    sel.value = value;
    sel.dispatchEvent(new Event("ht:sync"));
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  var area = store("area");          // {state, stateSlug, district, districtSlug} or null
  var list = store("mylist") || [];  // item codes

  // ---------- language memory ----------
  // Saved only when the page is really shown: a page loaded ahead in the background (see
  // speculationrules in base.html) must not change the visitor's language before they tap.
  if (document.prerendering) {
    document.addEventListener("prerenderingchange", function () { store("lang", LANG); }, { once: true });
  } else {
    store("lang", LANG);
  }

  // ---------- light / dark switch ----------
  // With no choice saved, the page follows the phone's setting. A choice that matches the phone's
  // setting is forgotten, so the page goes back to following the phone.
  var root = document.documentElement, themeBtn = document.getElementById("theme");
  var darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function phoneIsDark() { return !!(darkQuery && darkQuery.matches); }
  function isDark() {
    var th = root.getAttribute("data-theme");
    return th ? th === "dark" : phoneIsDark();
  }
  function showTheme() {
    var dark = isDark();
    themeBtn.firstChild.textContent = dark ? "☀" : "☾";
    themeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
    document.querySelectorAll('meta[name="theme-color"]').forEach(function (m) { m.content = dark ? "#0d1117" : "#ffffff"; });
  }
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var want = isDark() ? "light" : "dark";
      if ((want === "dark") === phoneIsDark()) {
        root.removeAttribute("data-theme");
        try { localStorage.removeItem("theme"); } catch (e) {}
      } else {
        root.setAttribute("data-theme", want);
        store("theme", want);
      }
      showTheme();
    });
    showTheme();
    if (darkQuery && darkQuery.addEventListener) darkQuery.addEventListener("change", showTheme);
  }

  // ---------- install (add to home screen) ----------
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js").catch(function () {}); });
  }

  // ---------- Copy for AI ----------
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

  // ---------- Share: the phone's share menu if there is one, else WhatsApp (the link) ----------
  document.querySelectorAll("a.sharebtn").forEach(function (a) {
    a.addEventListener("click", function (ev) {
      if (navigator.share) {
        ev.preventDefault();
        navigator.share({ text: a.dataset.text, url: a.dataset.url }).catch(function () {});
      }
    });
  });

  // ---------- shop-type filter on each "cheapest shops" list ----------
  document.querySelectorAll(".chips button[data-type]").forEach(function (b) {
    b.addEventListener("click", function () {
      var box = b.closest(".card"), type = b.dataset.type;
      box.querySelectorAll(".chips button").forEach(function (x) { x.classList.toggle("on", x === b); });
      box.querySelectorAll("ol.shops li").forEach(function (li) {
        li.hidden = type ? li.dataset.type !== type : li.classList.contains("extra");
      });
    });
  });

  // ---------- my list button on item pages ----------
  document.querySelectorAll("button.listbtn").forEach(function (b) {
    var code = Number(b.dataset.code);
    function show() {
      var on = list.indexOf(code) !== -1;
      b.textContent = on ? T.in_list : T.add_to_list;
      b.classList.toggle("primary", !on);  // the page's one primary action, until it's done
    }
    b.addEventListener("click", function () {
      list = store("mylist") || [];
      var i = list.indexOf(code);
      if (i === -1) list.push(code); else list.splice(i, 1);
      store("mylist", list);
      show();
    });
    show();
  });

  // ---------- state page: the visitor's district first ----------
  var pick = document.getElementById("district-pick");
  if (pick) {
    var cards = Array.prototype.slice.call(document.querySelectorAll("#districts > .card"));
    var focusBox = document.getElementById("focus");
    var home = document.getElementById("districts");
    var focus = function (slug, save) {
      cards.forEach(function (c) {
        if (c.dataset.district === slug) { focusBox.appendChild(c); c.hidden = false; }
        else { home.appendChild(c); c.hidden = true; }
      });
      setSelect(pick, slug || "");
      if (save) {
        var opt = pick.options[pick.selectedIndex];
        area = { state: pick.dataset.stateName, stateSlug: pick.dataset.state,
                 district: slug ? opt.textContent : "", districtSlug: slug || "" };
        store("area", area);
      }
    };
    pick.addEventListener("change", function () {
      focus(pick.value, true);
      history.replaceState(null, "", pick.value ? "#" + pick.value : location.pathname);
    });
    window.addEventListener("hashchange", function () { focus(location.hash.slice(1), true); });
    var start = location.hash.slice(1);
    if (!start && area && area.stateSlug === pick.dataset.state) start = area.districtSlug;
    focus(start, false);
    // The district card is now at the top of the page, so stay at the top (with the item's name)
    // instead of the browser's jump to the anchor.
    if (start) window.addEventListener("load", function () { setTimeout(function () { window.scrollTo(0, 0); }, 0); });
  }

  // ---------- all-Malaysia item page: a button to the visitor's area ----------
  var go = document.getElementById("go-area");
  if (go && area && area.stateSlug) {
    var states = go.dataset.states ? go.dataset.states.split(",") : [];
    if (states.indexOf(area.stateSlug) !== -1) {
      go.href = location.pathname + area.stateSlug + "/" + (area.districtSlug ? "#" + area.districtSlug : "");
      go.textContent = fill(T.see_your_area, { area: area.district ? area.district + ", " + area.state : area.state });
      go.hidden = false;
    }
  }


  // ---------- my shops (kept in this browser only) ----------
  // Saved as [{code, state}] where state is the state's slug, which names its shop file.
  var myShops = store("myshops") || [];
  var MY_SHOPS_URL = document.body.dataset.myShops;
  var shopFiles = {}, areaFiles = {};
  function getJSON(cache, url) {
    if (!cache[url]) cache[url] = fetch(url).then(function (r) { if (!r.ok) throw r; return r.json(); });
    return cache[url];
  }
  function shopFile(state) { return getJSON(shopFiles, "/data/shops/" + state + ".json"); }
  function areaFile(state) { return getJSON(areaFiles, "/data/areas/" + state + ".json"); }
  function isMine(code) { return myShops.some(function (x) { return x.code === Number(code); }); }
  function toggleShop(code, state) {
    myShops = store("myshops") || [];
    code = Number(code);
    if (isMine(code)) myShops = myShops.filter(function (x) { return x.code !== code; });
    else myShops.push({ code: code, state: state });
    store("myshops", myShops);
    renderStars();
  }
  function renderStars() {
    document.querySelectorAll("button.star").forEach(function (b) {
      var on = isMine(b.dataset.shop);
      b.textContent = on ? "★" : "☆";
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.title = on ? T.in_shops : T.add_shop;
    });
  }
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest && ev.target.closest("button.star");
    if (!b || !b.dataset.state) return;
    toggleShop(b.dataset.shop, b.dataset.state);
    if (document.getElementById("ms-app")) renderMyShops();
  });
  renderStars();
  function clearShops(n, then) {  // "Remove all", after the visitor says yes
    if (!n) return;
    confirmThen(fill(T.confirm_clear_shops, { n: n }), function () {
      myShops = [];
      store("myshops", myShops);
      renderStars();
      then();
    });
  }
  function shopType(sh) { return LANG === "en" ? sh.te : sh.tb; }
  function shopsWithData() {  // [{code, state, shop}] for every saved shop still in the published data
    var states = {};
    myShops.forEach(function (x) { states[x.state] = true; });
    return Promise.all(Object.keys(states).map(function (st) {
      return shopFile(st).catch(function () { return null; });
    })).then(function (files) {
      var byState = {};
      files.forEach(function (f) { if (f) byState[f.slug] = f; });
      return myShops.map(function (x) {
        var f = byState[x.state];
        return { code: x.code, state: x.state, shop: f && f.shops[x.code] };
      }).filter(function (x) { return x.shop; });
    });
  }

  // ---------- the "My shops" page ----------
  var app = document.getElementById("ms-app"), msShown = 0, itemsIndex = null;
  function ITEMS_() {  // {code: [name, unit, page, group name, group order]}
    if (!itemsIndex) itemsIndex = JSON.parse(document.getElementById("items-index").textContent);
    return itemsIndex;
  }
  // one item at one shop: its name, this shop's own price, and the median price in the shop's district
  function shopItemRow(c, sh, ar) {
    var it = ITEMS_()[c], li = el("li"), nm = el("span"), name = el("a", "", it[0]);
    var ai = ar && ar.items[c];
    name.href = it[2] + (ai && ai.page ? ar.slug + "/#" + slugify(sh.d) : "");
    nm.appendChild(name);
    nm.appendChild(el("small", "muted", " " + it[1]));
    li.appendChild(nm);
    var price = el("span", "pr");
    var mine_ = sh.i[c];
    price.textContent = mine_ ? money(mine_[0]) : T.shop_no_price;
    if (!mine_) price.className = "muted";
    li.appendChild(price);
    if (mine_ && mine_[2] !== null && mine_[2] !== undefined) {  // latest report, when it differs (contract B7)
      var dt = mine_[3].split("-");
      li.appendChild(el("small", "muted typ", fill(T.latest_on, { price: money(mine_[2]),
        date: Number(dt[2]) + " " + T.months[Number(dt[1]) - 1] })));
    }
    var typical = ai && ((ai.d[sh.d] && ai.d[sh.d][0] !== null) ? [sh.d, ai.d[sh.d][0]] :
                         (ai.s[0] !== null ? [ar.state, ai.s[0]] : null));
    if (typical) li.appendChild(el("small", "muted typ", fill(T.typical_here, { area: typical[0], price: money(typical[1]) })));
    return li;
  }
  // every item this shop has a price for, by group, filled in only when opened
  function allItems(sh, state) {
    var ITEMS = ITEMS_();
    var codes = Object.keys(sh.i).filter(function (c) { return ITEMS[c]; });
    var box = el("details", "allitems"), sum = el("summary", "", fill(T.shop_all_items, { n: codes.length }));
    box.appendChild(sum);
    if (!codes.length) return box;
    codes.sort(function (a, b) {
      return (ITEMS[a][4] - ITEMS[b][4]) || ITEMS[a][0].localeCompare(ITEMS[b][0]);
    });
    box.addEventListener("toggle", function () {
      if (!box.open || box.dataset.filled) return;
      box.dataset.filled = "1";
      areaFile(state).catch(function () { return null; }).then(function (ar) {
        var group = null, ul = null;
        codes.forEach(function (c) {
          if (ITEMS[c][3] !== group) {
            group = ITEMS[c][3];
            box.appendChild(el("h3", "", group));
            ul = el("ul", "shopitems");
            box.appendChild(ul);
          }
          ul.appendChild(shopItemRow(c, sh, ar));
        });
      });
    });
    return box;
  }
  var msClear = document.getElementById("ms-clear");
  if (msClear) msClear.addEventListener("click", function () { clearShops(msShown, renderMyShops); });
  function renderMyShops() {
    var ITEMS = ITEMS_();
    list = store("mylist") || [];
    var codes = list.filter(function (c) { return ITEMS[c]; });
    shopsWithData().then(function (mine) {
      // one card per shop: every item in my list, with this shop's price and the area's median price
      var box = document.getElementById("ms-shops");
      box.textContent = "";
      msShown = mine.length;
      msClear.hidden = !mine.length;
      if (!mine.length) {
        var e = el("div", "empty");
        e.appendChild(el("p", "", T.my_shops_none));
        box.appendChild(e);
      }
      var areaJobs = mine.map(function (m) { return areaFile(m.state).catch(function () { return null; }); });
      Promise.all(areaJobs).then(function (areas) {
        mine.forEach(function (m, k) {
          var sh = m.shop, ar = areas[k];
          var card = el("section", "card shopcard");
          card.id = "shop-" + m.code;
          var head = el("div", "titlerow");
          head.appendChild(el("h2", "cardtitle", sh.n));
          var rm = el("button", "linkbtn", T.remove);
          rm.type = "button";
          rm.addEventListener("click", function () { toggleShop(m.code, m.state); renderMyShops(); });
          head.appendChild(rm);
          card.appendChild(head);
          card.appendChild(el("p", "muted", shopType(sh) + " · " + sh.d));
          if (!codes.length) {
            var none = el("p", "", T.my_list_none_for_shops + " ");
            var a = el("a", "", T.find_item);
            a.href = "/" + LANG + "/";
            none.appendChild(a);
            card.appendChild(none);
          } else {
            var ul = el("ul", "shopitems");
            codes.forEach(function (c) { ul.appendChild(shopItemRow(c, sh, ar)); });
            card.appendChild(ul);
          }
          card.appendChild(allItems(sh, m.state));
          box.appendChild(card);
        });
        renderCompare(mine, codes, ITEMS);
        if (location.hash.indexOf("#shop-") === 0) {
          var target = document.getElementById(location.hash.slice(1));
          if (target) target.scrollIntoView();
        }
      });
    });
  }
  // items × my shops, the lowest price of my shops marked on each row (only when 2 or more have one)
  function renderCompare(mine, codes, ITEMS) {
    var sec = document.getElementById("ms-compare"), table = document.getElementById("ms-table");
    table.textContent = "";
    sec.hidden = !(mine.length >= 2 && codes.length);
    if (sec.hidden) return;
    var head = el("tr");
    head.appendChild(el("th", "", ""));
    mine.forEach(function (m) {
      var th = el("th", "num"), a = el("a", "", m.shop.n);
      a.href = "#shop-" + m.code;
      th.appendChild(a);
      head.appendChild(th);
    });
    var thead = el("thead"); thead.appendChild(head); table.appendChild(thead);
    var body = el("tbody");
    codes.forEach(function (c) {
      var tr = el("tr"), prices = mine.map(function (m) { return m.shop.i[c] ? m.shop.i[c][0] : null; });
      var have = prices.filter(function (x) { return x !== null; });
      var low = have.length >= 2 ? Math.min.apply(null, have) : null;
      var name = el("td", "", ITEMS[c][0]);
      name.appendChild(el("small", "muted", " " + ITEMS[c][1]));
      tr.appendChild(name);
      prices.forEach(function (x) {
        var td = el("td", "num", x === null ? "–" : money(x));
        if (x !== null && x === low) { td.className = "num best"; td.title = T.cheapest_of_yours; td.textContent = "✓ " + money(x); }
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
  }
  function slugify(s) {
    return (s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/, "");
  }
  if (app) {
    var STATES = JSON.parse(document.getElementById("states-index").textContent);
    var selState = document.getElementById("ms-state"), msq = document.getElementById("ms-q"),
        found = document.getElementById("ms-found");
    STATES.forEach(function (s) { var o = el("option", "", s.name); o.value = s.slug; selState.appendChild(o); });
    selState.value = (area && area.stateSlug) || (myShops[0] && myShops[0].state) || "";
    var findShops = function () {
      found.textContent = "";
      if (!selState.value) { found.appendChild(el("li", "muted", T.set_area_first)); return; }
      var words = msq.value.toLowerCase().split(/\s+/).filter(Boolean);
      shopFile(selState.value).then(function (f) {
        var hits = Object.keys(f.shops).filter(function (code) {
          var sh = f.shops[code], text = (sh.n + " " + sh.d + " " + sh.tb + " " + sh.te).toLowerCase();
          return words.every(function (w) { return text.indexOf(w) !== -1; });
        });
        // the visitor's district first, then by name
        var dist = area && area.stateSlug === selState.value ? area.district : "";
        hits.sort(function (a, b) {
          var A = f.shops[a], B = f.shops[b];
          return ((B.d === dist) - (A.d === dist)) || A.n.localeCompare(B.n);
        });
        found.textContent = "";
        hits.slice(0, words.length ? 30 : 10).forEach(function (code) {  // a short start list until they type
          var sh = f.shops[code], li = el("li");
          var txt = el("span", "nm", sh.n);
          txt.appendChild(el("small", "", shopType(sh) + " · " + sh.d + " · " + fill(T.n_items_priced, { n: Object.keys(sh.i).length })));
          li.appendChild(txt);
          var b = el("button", "star");
          b.type = "button"; b.dataset.shop = code; b.dataset.state = f.slug;
          b.setAttribute("aria-label", T.add_shop + ": " + sh.n);
          li.appendChild(b);
          li.appendChild(allItems(sh, f.slug));  // look at a shop's items before adding it
          found.appendChild(li);
        });
        if (!hits.length) found.appendChild(el("li", "muted", T.no_shops_found));
        renderStars();
      });
    };
    selState.addEventListener("change", findShops);
    msq.addEventListener("input", findShops);
    findShops();
    renderMyShops();
    if (location.hash === "#ms-find") msq.focus();
  }

  // ---------- home page ----------
  var all = document.getElementById("all-items");
  if (!all) { document.documentElement.classList.remove("area-loading"); return; }
  var rows = Array.prototype.slice.call(all.querySelectorAll("li[data-code]"));
  var byCode = {};
  rows.forEach(function (li) { byCode[li.dataset.code] = li; });
  var areaData = null;

  function areaLabel() {
    if (!area || !area.state) return T.malaysia;
    return area.district ? area.district + ", " + area.state : area.state;
  }

  // The number to show for one item in the visitor's area: the district if it has one, else
  // the state (named), else Malaysia from the page itself.
  function cellFor(code) {
    var li = byCode[code];
    if (areaData && areaData.items[code]) {
      var it = areaData.items[code], base = li.dataset.url;
      var url = it.page ? base + areaData.slug + "/" + (area.districtSlug ? "#" + area.districtSlug : "") : base;
      var d = area.district && it.d[area.district];
      if (d && d[0] !== null) return { price: d[0], conf: d[1], n: d[2], change: d[3], where: "", url: url };
      if (it.s[0] !== null) return { price: it.s[0], conf: it.s[1], n: it.s[2], change: area.district ? null : it.s[3],
                                     where: area.district ? area.state : "", url: url };
      return { price: null, url: url };
    }
    if (areaData) return { price: null, url: li.dataset.url };
    return { price: li.dataset.price ? Number(li.dataset.price) : null, conf: li.dataset.conf, n: Number(li.dataset.n),
             change: li.dataset.change ? Number(li.dataset.change) : null, where: "",
             url: li.dataset.url };
  }

  function renderPrice(li, code, withChange) {
    var c = cellFor(code), p = li.querySelector(".p");
    li.querySelector("a").href = c.url;
    p.textContent = "";
    if (c.price === null) { p.appendChild(el("span", "muted", T.no_number_here)); return; }
    p.appendChild(document.createTextNode(money(c.price)));
    if (c.conf === "low") {
      var tag = el("span", "tag", "⚠");
      tag.title = fill(T.basis_low, { n: c.n });
      p.appendChild(document.createTextNode(" "));
      p.appendChild(tag);
    }
    if (c.where) p.appendChild(el("small", "muted", " (" + c.where + ")"));
    if (withChange && c.change !== null && c.change !== undefined) {
      p.appendChild(document.createTextNode(" "));
      p.appendChild(trendEl(c.change, "small"));
    }
  }

  function renderPrices() {
    var set = !!(area && area.state);
    document.querySelectorAll(".area-label").forEach(function (s) { s.textContent = "· " + areaLabel(); });
    document.getElementById("area-name").textContent = set ? areaLabel() : T.area_showing_all;
    // Before an area is set, "Set your area" is the page's one primary button; after, a quiet "Change".
    var open = document.getElementById("area-open");
    open.textContent = set ? T.change : T.set_area;
    open.classList.toggle("primary", !set);
    document.querySelectorAll("#popular li[data-code], #all-items li[data-code]").forEach(function (li) {
      renderPrice(li, li.dataset.code, false);
    });
    renderList();
    renderMoving();
    renderHearts();
    renderHomeShops();
    document.documentElement.classList.remove("area-loading");
  }

  var shopsClear = document.getElementById("myshops-clear"), homeShops = 0;
  shopsClear.addEventListener("click", function () { clearShops(homeShops, renderHomeShops); });
  function renderHomeShops() {
    var ul = document.getElementById("myshops-list");
    shopsWithData().then(function (mine) {
      ul.textContent = "";
      list = store("mylist") || [];
      homeShops = mine.length;
      shopsClear.hidden = !mine.length;
      mine.forEach(function (m) {
        var li = el("li"), info = el("div", "info"), a = el("a", "", m.shop.n);
        a.href = MY_SHOPS_URL + "#shop-" + m.code;
        info.appendChild(a);
        var n = list.filter(function (c) { return m.shop.i[c]; }).length;
        info.appendChild(el("small", "muted", shopType(m.shop) + " · " + m.shop.d +
                                              (list.length ? " · " + fill(T.n_items_priced, { n: n + "/" + list.length }) : "")));
        li.appendChild(info);
        var rm = el("button", "linkbtn", T.remove);
        rm.type = "button";
        rm.addEventListener("click", function () { toggleShop(m.code, m.state); renderHomeShops(); });
        li.appendChild(rm);
        ul.appendChild(li);
      });
      if (!mine.length) {  // empty state: what goes here, and one action
        var li = el("li", "empty"), a = el("a", "btn", T.find_shop_btn);
        li.appendChild(el("p", "", T.my_shops_none));
        a.href = MY_SHOPS_URL + "#ms-find";
        li.appendChild(a);
        ul.appendChild(li);
      }
    });
  }

  function renderHearts() {
    document.querySelectorAll("button.heart").forEach(function (h) {
      var on = list.indexOf(Number(h.dataset.code)) !== -1;
      h.textContent = on ? "♥" : "♡";
      h.classList.toggle("on", on);
      h.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  document.addEventListener("click", function (ev) {
    var h = ev.target.closest && ev.target.closest("button.heart");
    if (!h) return;
    var code = Number(h.dataset.code);
    list = store("mylist") || [];
    var i = list.indexOf(code);
    if (i === -1) list.push(code); else list.splice(i, 1);
    store("mylist", list);
    renderList();
    renderHearts();
    renderHomeShops();
  });

  var listClear = document.getElementById("mylist-clear"), listShown = 0;
  listClear.addEventListener("click", function () {
    if (!listShown) return;
    confirmThen(fill(T.confirm_clear_list, { n: listShown }), function () {
      list = [];
      store("mylist", list);
      renderList();
      renderHearts();
      renderHomeShops();
    });
  });
  // Cost of my list (contract B7b): one area only, every item must have a number there, never a
  // mix of areas; confidence is the lowest of its items. Sums published median prices only.
  function basketCell(code, level) {
    var li = byCode[code];
    if (level === "national") {
      return li.dataset.price ? { price: Number(li.dataset.price), conf: li.dataset.conf } : null;
    }
    var it = areaData && areaData.items[code];
    var c = it && (level === "district" ? it.d[area.district] : it.s);
    return c && c[0] !== null ? { price: c[0], conf: c[1] } : null;
  }
  function basketFor(codes, level) {
    var total = 0, low = false, missing = [];
    codes.forEach(function (code) {
      var c = basketCell(code, level);
      if (!c) { missing.push(byCode[code].dataset.name); return; }
      total += c.price;
      if (c.conf === "low") low = true;
    });
    return { total: total, low: low, missing: missing };
  }
  function renderBasket(codes) {
    var box = document.getElementById("basket");
    box.textContent = "";
    box.hidden = codes.length < 2;
    if (box.hidden) return;
    var level = !area || !area.stateSlug || !areaData ? "national" : (area.district ? "district" : "state");
    var where = level === "national" ? T.malaysia : (level === "district" ? area.district : area.state);
    box.appendChild(el("h3", "", fill(T.basket_title, { area: where })));
    var b = basketFor(codes, level);
    if (b.missing.length) {
      box.appendChild(el("p", "", fill(T.basket_missing, { area: where, items: b.missing.join(", ") })));
      if (level === "district") {
        var st = basketFor(codes, "state");
        if (!st.missing.length) {
          box.appendChild(el("p", "total", fill(T.basket_in_state, { state: area.state, total: money(st.total) })));
          if (st.low) box.appendChild(el("p", "small", T.basket_low));
        }
      }
    } else {
      box.appendChild(el("p", "total", fill(T.basket_total, { total: money(b.total), n: codes.length })));
      if (b.low) box.appendChild(el("p", "small", T.basket_low));
    }
    box.appendChild(el("p", "muted small", T.basket_note));
  }

  function renderList() {
    var box = document.getElementById("mylist"), ul = document.getElementById("mylist-items");
    list = store("mylist") || [];
    ul.textContent = "";
    box.hidden = false;
    document.getElementById("mylist-area").textContent = "· " + areaLabel();
    var shown = 0;
    list.forEach(function (code) {
      var src = byCode[code];
      if (!src) return;  // no longer priced
      var li = src.cloneNode(true);
      li.hidden = false;
      var rm = el("button", "linkbtn", T.remove);
      rm.type = "button";
      rm.addEventListener("click", function () {
        list = (store("mylist") || []).filter(function (c) { return c !== Number(code); });
        store("mylist", list);
        renderList();
        renderHearts();
        renderHomeShops();
      });
      ul.appendChild(li);
      renderPrice(li, code, true);
      li.appendChild(rm);
      shown++;
    });
    listShown = shown;
    listClear.hidden = !shown;
    renderBasket(list.filter(function (c) { return byCode[c]; }));
    if (!shown) {  // empty state: what goes here, and one action to start
      var li = el("li", "empty"), btn = el("button", "btn", T.find_item);
      li.appendChild(el("p", "", T.my_list_empty));
      btn.type = "button";
      btn.addEventListener("click", function () { q.focus(); q.scrollIntoView({ block: "center" }); });
      li.appendChild(btn);
      ul.appendChild(li);
    }
  }

  function renderMoving() {
    if (!areaData) return;  // the page already shows Malaysia
    document.getElementById("moving-title").textContent = fill(T.moving_title, { area: area.state });
    var moves = [];
    Object.keys(areaData.items).forEach(function (code) {
      var s = areaData.items[code].s;
      if (byCode[code] && s[3] !== null && s[4] === "normal" && pct(s[3])) moves.push({ code: code, change: s[3] });
    });
    [["moving-up", moves.filter(function (m) { return m.change > 0; }).sort(function (a, b) { return b.change - a.change; })],
     ["moving-down", moves.filter(function (m) { return m.change < 0; }).sort(function (a, b) { return a.change - b.change; })]]
      .forEach(function (pair) {
        var ul = document.getElementById(pair[0]);
        ul.textContent = "";
        pair[1].slice(0, 5).forEach(function (m) {
          var li = el("li"), a = el("a", "", byCode[m.code].dataset.name);
          a.href = cellFor(m.code).url;
          li.appendChild(a);
          li.appendChild(document.createTextNode(" "));
          li.appendChild(trendEl(m.change));
          ul.appendChild(li);
        });
        if (!pair[1].length) ul.appendChild(el("li", "muted", T.moving_none));
      });
  }

  function loadArea() {
    if (!area || !area.stateSlug) { areaData = null; renderPrices(); return; }
    fetch("/data/areas/" + area.stateSlug + ".json").then(function (r) { return r.json(); }).then(function (d) {
      areaData = d;
      renderPrices();
    }).catch(function () { areaData = null; renderPrices(); });
  }

  // area picker
  var AREAS = JSON.parse(document.getElementById("areas").textContent);
  var form = document.getElementById("area-form"), selS = document.getElementById("area-state"),
      selD = document.getElementById("area-district");
  AREAS.forEach(function (s) { var o = el("option", "", s.name); o.value = s.slug; selS.appendChild(o); });
  function fillDistricts() {
    selD.length = 1;
    var s = AREAS.filter(function (x) { return x.slug === selS.value; })[0];
    selD.disabled = !s;
    if (s) s.districts.forEach(function (d) { var o = el("option", "", d.name); o.value = d.slug; selD.appendChild(o); });
  }
  selS.addEventListener("change", fillDistricts);
  document.getElementById("area-open").addEventListener("click", function () {
    setSelect(selS, area ? area.stateSlug : "");
    fillDistricts();
    setSelect(selD, area ? area.districtSlug : "");
    // the Base UI dialog (islands.js) when it has loaded, else the plain form under the bar
    if (window.HT && window.HT.openArea) window.HT.openArea();
    else form.hidden = !form.hidden;
  });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var s = AREAS.filter(function (x) { return x.slug === selS.value; })[0];
    var d = s && s.districts.filter(function (x) { return x.slug === selD.value; })[0];
    area = s ? { state: s.name, stateSlug: s.slug, district: d ? d.name : "", districtSlug: d ? d.slug : "" } : null;
    store("area", area);
    form.hidden = true;
    loadArea();
  });

  // group chips
  document.querySelectorAll("#browse .chips button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll("#browse .chips button").forEach(function (x) { x.classList.toggle("on", x === b); });
      rows.forEach(function (li) { li.hidden = b.dataset.group && li.dataset.group !== b.dataset.group; });
    });
  });

  // search: results replace the home sections while typing
  var q = document.getElementById("q"), results = document.getElementById("results"),
      resultsList = document.getElementById("results-list"), sections = document.getElementById("home-sections");
  q.addEventListener("input", function () {
    var words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    resultsList.textContent = "";
    if (!words.length) { results.hidden = true; sections.hidden = false; return; }
    // each word must start a word in the item's names ("sawi" finds Sawi Hijau, not Vesawit)
    var starts = words.map(function (w) {
      return new RegExp("(^|[^a-z0-9])" + w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    });
    var hits = rows.filter(function (li) {
      return starts.every(function (re) { return re.test(li.dataset.search); });
    });
    hits.slice(0, 60).forEach(function (src) {
      var li = src.cloneNode(true);
      li.hidden = false;
      resultsList.appendChild(li);
    });
    renderHearts();  // the copies carry ♡ too: show which are already in My list
    document.getElementById("q-none-text").textContent = fill(T.search_none, { q: q.value.trim() });
    document.getElementById("q-none").hidden = hits.length > 0;
    results.hidden = false;
    sections.hidden = true;
  });

  document.getElementById("q-clear").addEventListener("click", function () {
    q.value = "";
    q.dispatchEvent(new Event("input"));
    document.getElementById("browse").scrollIntoView();
  });

  loadArea();
})();
