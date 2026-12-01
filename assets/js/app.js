/* =========================================================
   媒介场 MEDIA FIELD — app.js
   页面渲染、载入动画、筛选、作品浮层、光标与滚动交互
   ========================================================= */
(function () {
  "use strict";

  var MF = window.MF;
  if (!MF) return;

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var isCoarse = window.matchMedia("(pointer: coarse)").matches;

  function esc(str) {
    return String(str == null ? "" : str).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  var works = MF.works || [];
  var bySlug = {};
  works.forEach(function (w) { bySlug[w.slug] = w; });
  var featured = works.filter(function (w) { return w.featured; });
  var state = { filter: "all", list: works.slice() };

  /* ---------------------------------------------------------
     渲染
     --------------------------------------------------------- */
  function renderHeroFacts() {
    var box = document.getElementById("heroFacts");
    if (!box) return;
    var facts = [
      ["展期", MF.site.dateRange],
      ["地点", MF.site.location],
      ["收录", works.length + " 件作品 / " + (MF.disciplines || []).length + " 个方向"]
    ];
    box.innerHTML = facts.map(function (f) {
      return "<div><dt>" + esc(f[0]) + "</dt><dd>" + esc(f[1]) + "</dd></div>";
    }).join("");
  }

  function renderPrologue() {
    var box = document.getElementById("prologueBody");
    if (!box) return;
    var p = (MF.site && MF.site.prologue) || {};
    var paras = p.paragraphs || [];
    var stats = (p.stats || []).map(function (s) {
      return '<div class="stat"><b>' + esc(s.num) + "</b><small>" + esc(s.label) + "</small></div>";
    }).join("");
    box.innerHTML =
      '<p class="prologue__lead" data-reveal>' + esc(p.lead || "") + "</p>" +
      '<div class="prologue__cols" data-reveal>' +
      paras.map(function (t) { return "<p>" + esc(t) + "</p>"; }).join("") +
      "</div>" +
      '<div class="prologue__stats" data-reveal>' + stats + "</div>";
  }

  function cardMarkup(w, opts) {
    opts = opts || {};
    var img = opts.thumb ? w.thumb : w.cover;
    var alt = w.title + "，" + w.author + "，" + w.medium;
    return (
      '<a class="work-card" href="#work=' + esc(w.slug) + '" data-slug="' + esc(w.slug) +
      '" data-cursor="查看作品" aria-label="查看作品：' + esc(w.title) + '">' +
        '<span class="work-card__media">' +
          '<span class="work-card__num">' + String(w.index).padStart(2, "0") + "</span>" +
          '<img src="' + esc(img) + '" alt="' + esc(alt) + '" width="1500" height="1875" loading="lazy" decoding="async">' +
          '<span class="work-card__cta">查看作品 <span aria-hidden="true">↗</span></span>' +
        "</span>" +
        '<span class="work-card__caption">' +
          "<span>" +
            '<span class="work-card__title">' + esc(w.title) + "</span>" +
            '<span class="work-card__sub">' + esc(w.titleEn) + "</span>" +
          "</span>" +
          '<span class="work-card__author">' + esc(w.author) + " / " + esc(w.className) + "</span>" +
        "</span>" +
      "</a>"
    );
  }

  function renderSelected() {
    var grid = document.getElementById("selectedGrid");
    if (!grid) return;
    grid.innerHTML = featured.slice(0, 4).map(function (w) {
      return cardMarkup(w, { thumb: false });
    }).join("");
  }

  function renderFilters() {
    var box = document.getElementById("filters");
    if (!box) return;
    var cats = MF.categories || [];
    box.innerHTML = cats.map(function (c) {
      var count = c.key === "all"
        ? works.length
        : works.filter(function (w) { return w.catKey === c.key; }).length;
      return '<button type="button" class="filter' + (c.key === "all" ? " is-active" : "") +
        '" data-filter="' + esc(c.key) + '" aria-pressed="' + (c.key === "all") + '">' +
        esc(c.name) + "<small>" + count + "</small></button>";
    }).join("");
  }

  function renderWorks() {
    var grid = document.getElementById("worksGrid");
    var empty = document.getElementById("worksEmpty");
    if (!grid) return;
    var list = state.filter === "all"
      ? works
      : works.filter(function (w) { return w.catKey === state.filter; });
    state.list = list;
    grid.innerHTML = list.map(function (w, i) {
      return cardMarkup(w, { thumb: true }).replace(
        'class="work-card"',
        'class="work-card" style="--d:' + i + '"'
      );
    }).join("");
    if (empty) empty.hidden = list.length > 0;
  }

  function renderCurriculum() {
    var list = document.getElementById("curriculumList");
    if (!list) return;
    list.innerHTML = (MF.disciplines || []).map(function (d, i) {
      return (
        '<li class="curriculum__item" data-reveal>' +
          '<span class="curriculum__idx">' + String(i + 1).padStart(2, "0") + "</span>" +
          '<span class="curriculum__name">' + esc(d.name) + '<em class="curriculum__en">' + esc(d.en) + "</em></span>" +
          '<span class="curriculum__course">' + esc(d.course) + "</span>" +
          '<p class="curriculum__desc">' + esc(d.desc) + "</p>" +
          '<span class="curriculum__arrow" aria-hidden="true">↗</span>' +
        "</li>"
      );
    }).join("");
  }

  function renderVisit() {
    var box = document.getElementById("visitInfo");
    if (!box) return;
    var v = MF.visit || {};
    var rows = [
      ["时间", v.hours],
      ["地址", v.address],
      ["票务", v.admission]
    ].map(function (r) {
      return '<div class="visit__row"><dt>' + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd></div>";
    }).join("");
    box.innerHTML =
      '<p class="visit__lead">' + esc(MF.site.tagline) + "<em>。</em></p>" +
      '<dl class="visit__rows">' + rows + "</dl>" +
      '<p class="visit__note">' + esc(v.note) + "</p>" +
      '<a class="visit__cta" href="mailto:visit@media-field.example">预约参观 <span aria-hidden="true">↗</span></a>';
  }

  function renderCredits() {
    var box = document.getElementById("creditsGrid");
    if (!box) return;
    var c = MF.credits || {};
    var cells = [
      ["学术主持 / 指导教师", c.advisor],
      ["策展", c.curator],
      ["技术支持", c.support],
      ["致谢", c.thanks]
    ];
    box.innerHTML = cells.map(function (cell) {
      return "<div><h3>" + esc(cell[0]) + "</h3><p>" + esc(cell[1]) + "</p></div>";
    }).join("");
  }

  /* ---------------------------------------------------------
     作品浮层
     --------------------------------------------------------- */
  var overlay = document.getElementById("overlay");
  var lastFocus = null;

  function setOverlayContent(w) {
    var img = $("#ovImg");
    var media = img.parentNode;
    if (w.isVideo) {
      var v = media.querySelector("video");
      if (!v) {
        v = document.createElement("video");
        v.muted = true; v.loop = true; v.playsInline = true; v.autoplay = true;
        img.replaceWith(v);
        img = v;
      }
      img.src = w.cover;
      img.setAttribute("aria-label", w.title);
    } else {
      var vid = media.querySelector("video");
      if (vid) vid.replaceWith(img);
      img.src = w.cover;
      img.alt = w.title + "，" + w.author + "，" + w.medium;
    }
    $("#ovIndex").textContent = String(w.index).padStart(2, "0") + " / " + works.length;
    $("#ovCat").textContent = w.category;
    $("#ovTitle").textContent = w.title;
    $("#ovTitleEn").textContent = w.titleEn;
    $("#ovStatement").textContent = w.statement;
    $("#ovCaption").textContent = w.title + " · " + w.medium + " · " + w.dimensions;
    var rows = [
      ["作者", w.author],
      ["班级", w.className],
      ["课程", w.course],
      ["媒介", w.medium],
      ["尺寸 / 时长", w.dimensions],
      ["年份", w.year],
      ["指导教师", w.advisor]
    ];
    $("#ovMeta").innerHTML = rows.map(function (r) {
      return "<div><dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd></div>";
    }).join("");
    $("#ovTags").innerHTML = (w.tags || []).map(function (t) {
      return "<span>" + esc(t) + "</span>";
    }).join("");
    overlay.dataset.slug = w.slug;
  }

  function currentIndex() {
    var slug = overlay.dataset.slug;
    return state.list.findIndex ? state.list.findIndex(function (w) { return w.slug === slug; }) : -1;
  }

  function step(dir) {
    var i = currentIndex();
    if (i < 0) return;
    var next = (i + dir + state.list.length) % state.list.length;
    var w = state.list[next];
    setOverlayContent(w);
    try {
      history.replaceState(history.state, "", "#work=" + w.slug);
    } catch (e) {}
    $(".overlay__scroll").scrollTop = 0;
  }

  function showOverlay(slug) {
    var w = bySlug[slug];
    if (!w || !overlay) return;
    if (!overlay.hidden) {
      setOverlayContent(w);
      $(".overlay__scroll").scrollTop = 0;
      return;
    }
    lastFocus = document.activeElement;
    setOverlayContent(w);
    overlay.hidden = false;
    document.body.classList.add("overlay-open");
    requestAnimationFrame(function () {
      overlay.classList.add("is-open");
    });
    var closeBtn = overlay.querySelector(".overlay__close");
    if (closeBtn) closeBtn.focus({ preventScroll: true });
  }

  function hideOverlay() {
    if (!overlay || overlay.hidden) return;
    overlay.classList.remove("is-open");
    document.body.classList.remove("overlay-open");
    var done = function () {
      overlay.hidden = true;
      if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
    };
    if (reduceMotion) done();
    else setTimeout(done, 420);
  }

  function openWork(slug) {
    if (location.hash !== "#work=" + slug) {
      try { history.pushState({ work: slug }, "", "#work=" + slug); } catch (e) {}
    }
    showOverlay(slug);
  }

  function closeWork() {
    if (location.hash.indexOf("#work=") === 0) {
      try { history.replaceState(null, "", location.pathname + location.search); } catch (e) {}
    }
    hideOverlay();
  }

  function syncFromHash() {
    var m = location.hash.match(/^#work=([\w-]+)$/);
    if (m && bySlug[m[1]]) showOverlay(m[1]);
    else hideOverlay();
  }

  function bindOverlay() {
    if (!overlay) return;
    overlay.addEventListener("click", function (e) {
      if (e.target.closest("[data-close]")) closeWork();
    });
    $("#ovPrev").addEventListener("click", function () { step(-1); });
    $("#ovNext").addEventListener("click", function () { step(1); });

    document.addEventListener("keydown", function (e) {
      if (overlay.hidden) return;
      if (e.key === "Escape") { e.preventDefault(); closeWork(); return; }
      if (e.key === "ArrowRight") { e.preventDefault(); step(1); return; }
      if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); return; }
      if (e.key === "Tab") {
        var focusables = $$('button, [href], input, video, [tabindex]:not([tabindex="-1"])', overlay)
          .filter(function (el) { return el.offsetParent !== null; });
        if (!focusables.length) return;
        var first = focusables[0];
        var last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });

    document.addEventListener("click", function (e) {
      var card = e.target.closest(".work-card");
      if (!card) return;
      e.preventDefault();
      openWork(card.dataset.slug);
    });

    window.addEventListener("popstate", syncFromHash);
  }

  /* ---------------------------------------------------------
     光标
     --------------------------------------------------------- */
  function bindCursor() {
    if (isCoarse) return;
    var cursor = $(".cursor");
    if (!cursor) return;
    var label = cursor.querySelector(".cursor__label");
    var tx = window.innerWidth / 2;
    var ty = window.innerHeight / 2;
    var cx = tx;
    var cy = ty;
    var shown = false;

    window.addEventListener("pointermove", function (e) {
      tx = e.clientX;
      ty = e.clientY;
      if (!shown) { shown = true; cursor.classList.add("is-live"); }
      var target = e.target.closest("a, button, [data-cursor]");
      if (target) {
        cursor.classList.add("is-hover");
        var text = target.getAttribute("data-cursor");
        if (text) {
          label.textContent = text;
          cursor.classList.add("has-label");
        } else {
          cursor.classList.remove("has-label");
        }
      } else {
        cursor.classList.remove("is-hover");
        cursor.classList.remove("has-label");
      }
    }, { passive: true });

    document.addEventListener("mouseleave", function () {
      cursor.classList.remove("is-live");
      shown = false;
    });

    (function loop() {
      cx += (tx - cx) * 0.22;
      cy += (ty - cy) * 0.22;
      cursor.style.transform = "translate3d(" + cx.toFixed(2) + "px," + cy.toFixed(2) + "px,0)";
      requestAnimationFrame(loop);
    })();
  }

  /* ---------------------------------------------------------
     滚动 / 入场 / 导航
     --------------------------------------------------------- */
  function bindScroll() {
    var head = document.getElementById("siteHead");
    var bar = document.getElementById("progressBar");
    var ticking = false;

    function update() {
      ticking = false;
      var y = window.scrollY || document.documentElement.scrollTop;
      var h = document.documentElement.scrollHeight - window.innerHeight;
      if (head) head.classList.toggle("is-scrolled", y > 40);
      if (bar) bar.style.transform = "scaleX(" + (h > 0 ? Math.min(1, y / h) : 0) + ")";
    }
    window.addEventListener("scroll", function () {
      if (!ticking) { ticking = true; requestAnimationFrame(update); }
    }, { passive: true });
    update();
  }

  function bindReveal() {
    var items = $$("[data-reveal]");
    if (!("IntersectionObserver" in window) || reduceMotion) {
      items.forEach(function (el) { el.classList.add("is-in"); });
      return;
    }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          en.target.classList.add("is-in");
          io.unobserve(en.target);
        }
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    items.forEach(function (el) { io.observe(el); });
  }

  function bindSectionNav() {
    var links = $$("[data-nav]");
    if (!links.length || !("IntersectionObserver" in window)) return;
    var map = {};
    links.forEach(function (a) { map[a.getAttribute("href").slice(1)] = a; });
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        links.forEach(function (a) { a.classList.remove("is-active"); });
        var a = map[en.target.id];
        if (a) a.classList.add("is-active");
      });
    }, { rootMargin: "-42% 0px -52% 0px", threshold: 0 });
    $$("section[id]").forEach(function (s) { io.observe(s); });
  }

  function bindFilters() {
    var box = document.getElementById("filters");
    if (!box) return;
    box.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-filter]");
      if (!btn) return;
      var key = btn.dataset.filter;
      if (key === state.filter) return;
      state.filter = key;
      $$(".filter", box).forEach(function (b) {
        var on = b.dataset.filter === key;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", String(on));
      });
      renderWorks();
    });
  }

  /* ---------------------------------------------------------
     载入
     --------------------------------------------------------- */
  function boot() {
    renderHeroFacts();
    renderPrologue();
    renderSelected();
    renderFilters();
    renderWorks();
    renderCurriculum();
    renderVisit();
    renderCredits();

    bindScroll();
    bindReveal();
    bindSectionNav();
    bindFilters();
    bindOverlay();
    bindCursor();
    syncFromHash();

    var num = document.getElementById("loaderNum");
    var bar = document.getElementById("loaderBar");
    var loader = document.getElementById("loader");
    var start = performance.now();
    var MIN = reduceMotion ? 380 : 1450;
    var done = false;
    var progress = 0;

    var fontsReady = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
    var assetsReady = new Promise(function (resolve) {
      if (document.readyState === "complete") resolve();
      else window.addEventListener("load", resolve, { once: true });
    });

    function finish() {
      if (done) return;
      done = true;
      document.body.classList.add("is-ready");
      document.body.classList.remove("is-loading");
      if (window.MFStartField) window.MFStartField();
      setTimeout(function () {
        if (loader) loader.style.display = "none";
        bindReveal();
      }, reduceMotion ? 80 : 1250);
    }

    function tick(now) {
      var elapsed = now - start;
      var cap = 92;
      progress += (cap - progress) * 0.045;
      var pct = Math.min(cap, progress + (elapsed / MIN) * 8);
      if (num) num.textContent = String(Math.round(pct)).padStart(2, "0");
      if (bar) bar.style.transform = "scaleX(" + (pct / 100) + ")";
      if (!done) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);

    Promise.all([assetsReady, fontsReady]).then(function () {
      var wait = Math.max(0, MIN - (performance.now() - start));
      setTimeout(function () {
        if (num) num.textContent = "100";
        if (bar) bar.style.transform = "scaleX(1)";
        setTimeout(finish, reduceMotion ? 40 : 300);
      }, wait);
    });

    /* 兜底：网络异常时 6 秒后也进入站点 */
    setTimeout(finish, 6000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
