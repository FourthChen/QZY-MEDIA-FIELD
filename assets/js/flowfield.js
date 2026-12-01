/* =========================================================
   媒介场 MEDIA FIELD — hero flow field
   轻量 Canvas 粒子流场：无依赖、随鼠标/触摸产生斥力，
   不可见时暂停，prefers-reduced-motion 时只绘制一帧静态尘埃。
   ========================================================= */
(function () {
  "use strict";

  var canvas = document.getElementById("field");
  if (!canvas) return;
  var ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return;

  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  var W = 0;
  var H = 0;
  var dpr = 1;
  var particles = [];
  var rafId = 0;
  var visible = true;
  var started = false;
  var pointer = { x: -9999, y: -9999, active: false };

  var INK = "rgba(11,11,12,";
  var BONE = "rgba(237,233,224,";
  var LIME = "rgba(216,255,62,";

  /* ---- 便宜的二维值噪声（不追求物理正确，只要流动自然） ---- */
  function hash(x, y) {
    var n = Math.sin(x * 127.1 + y * 311.7) * 43758.5453123;
    return n - Math.floor(n);
  }
  function smooth(t) {
    return t * t * (3 - 2 * t);
  }
  function noise2(x, y) {
    var xi = Math.floor(x);
    var yi = Math.floor(y);
    var xf = x - xi;
    var yf = y - yi;
    var a = hash(xi, yi);
    var b = hash(xi + 1, yi);
    var c = hash(xi, yi + 1);
    var d = hash(xi + 1, yi + 1);
    var u = smooth(xf);
    var v = smooth(yf);
    return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v;
  }

  function fieldAngle(x, y, t) {
    var nx = x / 900;
    var ny = y / 900;
    return (
      noise2(nx + t, ny) * Math.PI * 2.4 +
      noise2(nx * 1.7 - t * 0.7, ny * 1.7 + 2.3) * Math.PI * 1.2
    );
  }

  function makeParticle() {
    return {
      x: Math.random() * W,
      y: Math.random() * H,
      px: 0,
      py: 0,
      vx: 0,
      vy: 0,
      life: 60 + Math.random() * 260,
      age: Math.random() * 200,
      bright: Math.random() < 0.06,
      weight: 0.5 + Math.random() * 0.9
    };
  }

  function resetParticle(p) {
    p.x = Math.random() * W;
    p.y = Math.random() * H;
    p.px = p.x;
    p.py = p.y;
    p.age = 0;
    p.life = 90 + Math.random() * 320;
    p.bright = Math.random() < 0.06;
    p.weight = 0.5 + Math.random() * 0.9;
  }

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = canvas.clientWidth || window.innerWidth;
    H = canvas.clientHeight || window.innerHeight;
    canvas.width = Math.floor(W * dpr);
    canvas.height = Math.floor(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = INK + "1)";
    ctx.fillRect(0, 0, W, H);

    var target = Math.round((W * H) / 1500);
    var count = Math.max(160, Math.min(1100, target));
    particles = [];
    for (var i = 0; i < count; i++) particles.push(makeParticle());
    if (reduceMotion) drawStill();
  }

  function drawStill() {
    ctx.fillStyle = INK + "1)";
    ctx.fillRect(0, 0, W, H);

    /* 一层极淡的场感底纹：几道大半径弧线 */
    ctx.save();
    ctx.strokeStyle = "rgba(237,233,224,0.045)";
    ctx.lineWidth = 1;
    for (var k = 0; k < 5; k++) {
      ctx.beginPath();
      ctx.arc(W * (0.28 + k * 0.12), H * 0.58, 180 + k * 120, Math.PI * 1.05, Math.PI * 1.95);
      ctx.stroke();
    }
    ctx.restore();

    for (var i = 0; i < particles.length; i++) {
      var p = particles[i];
      ctx.beginPath();
      if (p.bright) {
        ctx.fillStyle = LIME + (0.35 + Math.random() * 0.3).toFixed(2) + ")";
        ctx.arc(p.x, p.y, 1.6, 0, Math.PI * 2);
      } else {
        ctx.fillStyle = BONE + (0.1 + Math.random() * 0.26).toFixed(2) + ")";
        ctx.arc(p.x, p.y, 0.9 + Math.random() * 0.9, 0, Math.PI * 2);
      }
      ctx.fill();
    }
  }

  var t = 0;

  function frame() {
    rafId = 0;
    if (!visible) return;

    /* 拖尾：半透明覆盖而非清屏 */
    ctx.fillStyle = INK + "0.055)";
    ctx.fillRect(0, 0, W, H);

    t += 0.0016;

    var i, p, angle, speed, dx, dy, dist, alpha;

    ctx.lineCap = "round";

    for (i = 0; i < particles.length; i++) {
      p = particles[i];
      p.px = p.x;
      p.py = p.y;

      angle = fieldAngle(p.x, p.y, t);
      speed = 0.5 + p.weight * 0.75;
      p.vx += Math.cos(angle) * speed * 0.22;
      p.vy += Math.sin(angle) * speed * 0.22;

      /* 鼠标斥力：靠近时被推开并略微打旋 */
      if (pointer.active) {
        dx = p.x - pointer.x;
        dy = p.y - pointer.y;
        dist = dx * dx + dy * dy;
        if (dist < 42000 && dist > 0.01) {
          var d = Math.sqrt(dist);
          var force = (1 - d / 205) * 1.9;
          p.vx += (dx / d) * force;
          p.vy += (dy / d) * force;
          p.vx += (-dy / d) * force * 0.35;
          p.vy += (dx / d) * force * 0.35;
        }
      }

      p.vx *= 0.94;
      p.vy *= 0.94;
      p.x += p.vx;
      p.y += p.vy;
      p.age++;

      if (p.x < -20 || p.x > W + 20 || p.y < -20 || p.y > H + 20 || p.age > p.life) {
        resetParticle(p);
        continue;
      }

      alpha = Math.min(1, p.age / 24) * Math.min(1, (p.life - p.age) / 40);
      alpha *= 0.5;

      ctx.beginPath();
      if (p.bright) {
        ctx.strokeStyle = LIME + (alpha * 0.5).toFixed(3) + ")";
        ctx.lineWidth = 1;
      } else {
        ctx.strokeStyle = BONE + (alpha * 0.16).toFixed(3) + ")";
        ctx.lineWidth = 0.6;
      }
      ctx.moveTo(p.px, p.py);
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
    }

    rafId = requestAnimationFrame(frame);
  }

  function start() {
    if (started || reduceMotion) return;
    started = true;
    if (!rafId) rafId = requestAnimationFrame(frame);
  }
  function stop() {
    started = false;
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  var resizeTimer = 0;
  window.addEventListener(
    "resize",
    function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        resize();
        if (reduceMotion) drawStill();
      }, 180);
    },
    { passive: true }
  );

  window.addEventListener(
    "pointermove",
    function (e) {
      var rect = canvas.getBoundingClientRect();
      pointer.x = e.clientX - rect.left;
      pointer.y = e.clientY - rect.top;
      pointer.active = pointer.y > -100 && pointer.y < rect.height + 100;
    },
    { passive: true }
  );

  window.addEventListener("pointerleave", function () {
    pointer.active = false;
  });

  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (entries) {
      visible = entries[0].isIntersecting;
      if (visible) start();
      else stop();
    }).observe(canvas);
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stop();
    else if (visible) start();
  });

  resize();
  window.MFStartField = function () {
    resize();
    start();
  };
})();
