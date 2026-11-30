/* Job page: renders server JSON and polls it while the pipeline runs. */
(function () {
  const data0 = JSON.parse(document.getElementById("job-data").textContent);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtMs = (ms) => (ms == null ? "–" : ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(2) + " s");
  const fmtBytes = (b) => (b >= 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB");
  const num = (v, d = 1) => (typeof v === "number" ? String(+v.toFixed(d)) : esc(v));
  const CAT = { system: "System", noise: "Noise", color: "Color", tone: "Tone", detail: "Detail", geometry: "Geometry", pending: "Pending" };
  const STATUS = { queued: ["Queued", "live"], processing: ["Processing", "live"], done: ["Finished", "good"], failed: ["Failed", "bad"] };

  const cmp = PFCompare.init($("cmp"));
  let data = data0;
  let analysisSig = "", decisionsSig = "", downloadsDone = false;
  const stepEls = new Map();

  /* ---------- header chips ---------- */
  function renderMeta(d) {
    const [label, cls] = STATUS[d.status] || ["", ""];
    const size = d.out_width && (d.out_width !== d.width || d.out_height !== d.height)
      ? `${d.width} × ${d.height} → ${d.out_width} × ${d.out_height}` : `${d.width} × ${d.height}`;
    const chips = [
      `<span class="chip ${cls}">${d.status === "done" || d.status === "failed" ? "" : '<span class="dot"></span>'}${label}</span>`,
      `<span class="chip num">${esc(size)} px</span>`,
      `<span class="chip">${esc(d.source_format || "image")} · ${fmtBytes(d.original_bytes)}</span>`,
      `<span class="chip">${esc(d.intensity[0].toUpperCase() + d.intensity.slice(1))} strength</span>`,
    ];
    if (d.status === "done") chips.push(`<span class="chip num">${fmtMs(d.total_ms)} total</span>`);
    $("job-meta").innerHTML = chips.join("");
  }

  /* ---------- score + issues ---------- */
  function renderScore(d) {
    const b = d.analysis_before, a = d.analysis_after;
    if (!b) return;
    const before = d.quality_before, after = d.quality_after;
    const shown = after != null ? after : before;
    $("score-after").innerHTML = `${Math.round(shown)}<small>/100</small>`;
    $("score-rating").textContent = (a ? a.scores.rating : b.scores.rating) + (a ? "" : " · original");
    $("track-fill").style.width = shown + "%";
    const mark = $("track-mark");
    if (after != null) {
      mark.style.left = before + "%";
      mark.dataset.label = "Before " + Math.round(before);
      mark.style.display = "";
      const gain = d.quality_gain;
      $("score-before-label").textContent = "Quality score after enhancement";
      const el = $("score-delta");
      el.textContent = (gain > 0 ? "+" : "") + gain.toFixed(1) + " points";
      el.className = "num " + (gain > 0.4 ? "up" : gain < -0.4 ? "down" : "flat");
    } else {
      mark.style.display = "none";
      $("score-before-label").textContent = "Quality score of the original";
    }
  }

  function renderIssues(d) {
    const b = d.analysis_before;
    const box = $("issues");
    if (!b) return;
    const remaining = d.analysis_after ? new Set(d.analysis_after.issues.map((i) => i.key)) : null;
    const rows = b.issues.map((i) => {
      const fixed = remaining && !remaining.has(i.key);
      const state = remaining ? (fixed ? '<span class="chip good state">Resolved</span>' : '<span class="chip state">Still present</span>') : "";
      return `<div class="issue ${fixed ? "fixed" : ""}"><span class="sev ${esc(i.severity)}" title="${esc(i.severity)}"></span><b>${esc(i.label)}</b><small>${esc(i.detail)}</small>${state}</div>`;
    }).join("");
    box.innerHTML = `<h2>Issues found</h2>` + (rows || `<p class="empty">No defects crossed a threshold. This image already meets the quality bands.</p>`);
  }

  /* ---------- pipeline ---------- */
  function effectHTML(e) {
    if (!e) return "";
    if (!e.numeric) return `<div><h4>Measured effect · ${esc(e.label)}</h4><div class="effect"><b>${esc(e.before)}</b><span class="arrow">to</span><b>${esc(e.after)}</b></div></div>`;
    const delta = e.after - e.before;
    let cls = "flat";
    if (e.better === "lower") cls = delta < -1e-6 ? "up" : delta > 1e-6 ? "down" : "flat";
    if (e.better === "higher") cls = delta > 1e-6 ? "up" : delta < -1e-6 ? "down" : "flat";
    const word = e.better === "target" ? "moved toward target" : cls === "up" ? "improved" : cls === "down" ? "worse" : "no change";
    return `<div><h4>Measured effect · ${esc(e.label)}</h4><div class="effect"><b>${num(e.before, 2)}</b><span class="arrow">to</span><b>${num(e.after, 2)}</b><span class="${cls}">${delta > 0 ? "+" : ""}${num(delta, 2)} · ${word}</span></div></div>`;
  }

  function stepBody(s) {
    const parts = [];
    if (s.reason) parts.push(`<div><h4>Why it ran</h4><p>${esc(s.reason)}</p></div>`);
    parts.push(`<div><h4>What it does</h4><p>${esc(s.algorithm)}</p></div>`);
    parts.push(`<div><h4>Library</h4><p>${esc(s.library)}</p></div>`);
    if (s.function) parts.push(`<div><h4>Call</h4><code class="fn">${esc(s.function)}</code></div>`);
    if (s.params && s.params.length) parts.push(`<div><h4>Parameters used</h4><dl class="kv">${s.params.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl></div>`);
    parts.push(effectHTML(s.effect));
    return parts.join("");
  }

  function stepSummary(s, maxMs) {
    const bar = s.duration_ms != null ? Math.max(2, (s.duration_ms / maxMs) * 100) : 0;
    const time = { running: "running", queued: "queued", failed: "failed", skipped: "skipped" }[s.state] || fmtMs(s.duration_ms);
    const lib = s.library.split(" (")[0];
    return `<summary><span class="node"></span><span class="step-name">${esc(s.name)}<small>${esc(CAT[s.category] || s.category)}${s.state === "skipped" ? " · not needed after earlier steps" : ""}</small></span><span class="step-lib">${esc(lib)}</span><span class="step-bar"><i style="width:${bar}%"></i></span><span class="step-time">${esc(time)}</span></summary>`;
  }

  function renderPipeline(d) {
    const steps = d.steps;
    const timed = steps.filter((s) => s.duration_ms != null);
    const maxMs = Math.max(1, ...timed.map((s) => s.duration_ms));
    const ran = steps.filter((s) => s.state === "done" && s.category !== "system").length;
    $("pipe-sum").innerHTML =
      `<div><b>${fmtMs(d.algo_ms)}</b><span>algorithm time</span></div>` +
      (d.status === "done" ? `<div><b>${fmtMs(d.total_ms)}</b><span>wall-clock total</span></div>` : "") +
      `<div><b>${ran}</b><span>enhancement step${ran === 1 ? "" : "s"} run</span></div>`;

    $("strip").innerHTML = timed.map((s) => `<i style="flex-grow:${Math.max(s.duration_ms, 1)};background:var(--c-${esc(s.category)})" title="${esc(s.name)} · ${fmtMs(s.duration_ms)}"></i>`).join("");
    const cats = [...new Set(steps.map((s) => s.category).filter((c) => c !== "pending"))];
    $("legend").innerHTML = cats.map((c) => `<span><i style="background:var(--c-${esc(c)})"></i>${esc(CAT[c] || c)}</span>`).join("") +
      `<span class="dim">Bar width = share of algorithm time</span>`;

    const ol = $("steps");
    const keys = new Set(steps.map((s) => s.key));
    for (const [k, el] of stepEls) if (!keys.has(k)) { el.remove(); stepEls.delete(k); }
    steps.forEach((s, i) => {
      let li = stepEls.get(s.key);
      const sig = JSON.stringify([s.state, s.duration_ms, maxMs, s.effect, s.params]);
      if (!li) {
        li = document.createElement("li");
        li.className = "step";
        stepEls.set(s.key, li);
      }
      if (li.dataset.sig !== sig) {
        const wasOpen = li.querySelector("details")?.open || false;
        li.dataset.state = s.state;
        li.dataset.sig = sig;
        li.style.setProperty("--cat", `var(--c-${s.category})`);
        li.innerHTML = `<details${wasOpen ? " open" : ""}>${stepSummary(s, maxMs)}<div class="step-body">${stepBody(s)}</div></details>`;
      }
      if (ol.children[i] !== li) ol.insertBefore(li, ol.children[i] || null);
    });
  }

  /* ---------- analysis tab ---------- */
  const ROWS = [
    ["Mean brightness", "mean", "/255", 0],
    ["Contrast (luma deviation)", "std", "", 1],
    ["Tonal range (P1–P99)", "dynamic_range", " levels", 0],
    ["Shadow clipping", "shadow_clip", "%", 1],
    ["Highlight clipping", "highlight_clip", "%", 1],
    ["Mean saturation", "saturation", "/255", 0],
    ["Color cast (chroma offset)", "cast", "", 1],
    ["Colorfulness", "colorfulness", "", 1],
    ["Sharpness index", "sharpness", "/100", 0],
    ["Noise (sigma)", "noise", "", 2],
    ["JPEG block-edge ratio", "blockiness", "", 3],
  ];

  function renderAnalysis(d) {
    const b = d.analysis_before, a = d.analysis_after;
    const panel = $("p-analysis");
    if (!b) { panel.innerHTML = `<p class="muted">Analysis appears as soon as the image is decoded.</p>`; return; }
    const sig = JSON.stringify([!!a, d.histograms && Object.keys(d.histograms)]);
    if (sig === analysisSig) return;
    analysisSig = sig;
    const cell = (m, key, unit, dec) => (m ? (typeof m[key] === "number" ? num(m[key], dec) + unit : "–") : "–");
    const rows = ROWS.map(([label, key, unit, dec]) => `<tr><td>${label}</td><td class="n">${cell(b.metrics, key, unit, dec)}</td><td class="n">${a ? cell(a.metrics, key, unit, dec) : "–"}</td></tr>`).join("");
    const res = `<tr><td>Resolution</td><td class="n">${d.width} × ${d.height}</td><td class="n">${a ? d.out_width + " × " + d.out_height : "–"}</td></tr>`;
    const parts = Object.keys(b.scores.parts).map((k) => {
      const bv = b.scores.parts[k], av = a ? a.scores.parts[k] : null;
      return `<div class="part"><span>${esc(d.labels[k] || k)}</span><span class="bars"><i class="b" style="width:${bv}%"></i>${av != null ? `<i class="a" style="width:${av}%"></i>` : ""}</span><span class="vals">${Math.round(bv)}${av != null ? " → " + Math.round(av) : ""}</span></div>`;
    }).join("");
    panel.innerHTML = `<div class="grid2">
      <div><h3 style="margin-bottom:10px">Measurements</h3><div class="scroll-x"><table class="data"><thead><tr><th>Metric</th><th class="n">Before</th><th class="n">After</th></tr></thead><tbody>${rows}${res}</tbody></table></div>
        <p class="muted" style="margin-top:10px;font-size:.82rem">Sharpness after upscaling is measured at the input scale, so enlarging does not count as lost detail.</p></div>
      <div style="display:grid;gap:22px;align-content:start">
        <div><h3 style="margin-bottom:10px">Quality components <span class="muted" style="font-weight:450;font-size:.8rem">· grey = before${a ? ", blue = after" : ""}</span></h3><div class="parts">${parts}</div></div>
        <div class="hist"><h3 style="margin-bottom:10px">Histograms</h3><div class="hists"><figure><figcaption>Before</figcaption><canvas id="h-before"></canvas></figure>${a ? `<figure><figcaption>After</figcaption><canvas id="h-after"></canvas></figure>` : ""}</div></div>
      </div></div>`;
    drawHists();
  }

  function drawHist(canvas, h) {
    if (!canvas || !h) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, ht = canvas.clientHeight;
    canvas.width = w * dpr; canvas.height = ht * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, ht);
    const n = h.l.length, bw = w / n;
    ctx.globalCompositeOperation = "lighter";
    [["r", "rgba(255,111,125,.4)"], ["g", "rgba(82,214,164,.4)"], ["b", "rgba(122,162,255,.45)"]].forEach(([k, col]) => {
      ctx.fillStyle = col;
      h[k].forEach((v, i) => { const bh = (v / 1000) * (ht - 6); ctx.fillRect(i * bw, ht - bh, bw + 0.5, bh); });
    });
    ctx.globalCompositeOperation = "source-over";
    ctx.strokeStyle = "rgba(231,234,241,.9)"; ctx.lineWidth = 1.4; ctx.beginPath();
    h.l.forEach((v, i) => { const x = i * bw + bw / 2, y = ht - (v / 1000) * (ht - 6); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
  }
  function drawHists() {
    const h = data.histograms || {};
    drawHist($("h-before"), h.before);
    drawHist($("h-after"), h.after);
  }
  let rz;
  window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(drawHists, 120); });

  /* ---------- decisions tab ---------- */
  function renderDecisions(d) {
    const panel = $("p-decisions");
    const dec = d.analysis_before && d.analysis_before.decisions;
    if (!dec) { panel.innerHTML = `<p class="muted">The planner runs right after analysis.</p>`; return; }
    const sig = String(dec.length);
    if (sig === decisionsSig) return;
    decisionsSig = sig;
    const rows = dec.map((x) => `<tr class="decision ${x.triggered ? "on" : "off"}"><td>${esc(x.label)}</td><td>${esc(x.value)}</td><td>${esc(x.threshold)}</td><td>${x.triggered ? `<span class="tag-on">Selected</span> · ${esc(x.action)}` : "Not needed"}</td></tr>`).join("");
    panel.innerHTML = `<p class="muted" style="margin-bottom:14px;max-width:70ch">Every rule is a plain comparison between a measured number and a fixed threshold. There is no model and no training data. Rules that did not trigger are listed too.</p>
      <div class="scroll-x"><table class="data"><thead><tr><th>Check</th><th>Measured</th><th>Triggers when</th><th>Decision</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  /* ---------- downloads tab ---------- */
  function renderDownloads(d) {
    const panel = $("p-downloads");
    if (d.status !== "done") {
      panel.innerHTML = `<p class="muted">Downloads unlock when processing finishes.</p>`;
      return;
    }
    if (downloadsDone) return;
    downloadsDone = true;
    const u = d.urls;
    panel.innerHTML = `<div class="dl-grid">
      <div class="panel dl"><h3>PNG <span class="chip">lossless</span></h3><p>Exact pixels of the result. Keeps transparency.</p><a class="btn primary" href="${u.png}" download>Download PNG</a></div>
      <div class="panel dl"><h3>JPEG <span class="chip num" id="q-jpg-val">95</span></h3><p>Smallest for sharing photos. Full-resolution colour.</p>
        <label>Quality<input type="range" min="60" max="100" value="95" id="q-jpg" aria-label="JPEG quality"></label><a class="btn" id="dl-jpg" href="${u.jpg}?q=95" download>Download JPEG</a></div>
      <div class="panel dl"><h3>WebP <span class="chip num" id="q-webp-val">92</span></h3><p>Modern format, smaller files at the same look.</p>
        <label>Quality<input type="range" min="60" max="100" value="92" id="q-webp" aria-label="WebP quality"></label><a class="btn" id="dl-webp" href="${u.webp}?q=92" download>Download WebP</a></div>
      <div class="panel dl"><h3>Original file</h3><p>Your upload, unchanged.</p><a class="btn" href="${u.original_file}">Download original</a></div>
      <div class="panel dl"><h3>Pipeline report</h3><p>JSON with every measurement, algorithm, parameter and timing.</p><a class="btn" href="${u.report}">Download report</a></div></div>`;
    [["jpg", u.jpg], ["webp", u.webp]].forEach(([k, base]) => {
      const r = $("q-" + k);
      r.addEventListener("input", () => { $("q-" + k + "-val").textContent = r.value; $("dl-" + k).href = base + "?q=" + r.value; });
    });
  }

  /* ---------- orchestration ---------- */
  function renderAll(d) {
    data = d;
    renderMeta(d);
    renderScore(d);
    renderIssues(d);
    renderPipeline(d);
    renderAnalysis(d);
    renderDecisions(d);
    renderDownloads(d);
    const running = d.steps.find((s) => s.state === "running");
    $("scan-text").textContent = running ? running.name : "Working…";
    $("fail").hidden = d.status !== "failed";
    if (d.status === "failed") $("fail-text").textContent = d.error || "Unknown error.";
    if (d.status === "done") cmp.setReady(d.urls.enhanced);
  }

  let delay = 450;
  async function poll() {
    try {
      const r = await fetch(data.urls.api, { cache: "no-store" });
      if (r.status === 404) {
        $("fail").hidden = false;
        $("fail-text").textContent = "This result is no longer on the server. Temporary storage is cleared when the server restarts. Upload the image again.";
        return;
      }
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      delay = 450;
      renderAll(d);
      if (d.status === "queued" || d.status === "processing") return setTimeout(poll, delay);
    } catch (e) {
      delay = Math.min(delay * 2, 4000);
      setTimeout(poll, delay);
    }
  }

  /* tabs */
  const tabs = ["analysis", "decisions", "downloads"].map((k) => ({ tab: $("t-" + k), panel: $("p-" + k) }));
  function select(i) {
    tabs.forEach((t, j) => {
      t.tab.setAttribute("aria-selected", String(i === j));
      t.tab.tabIndex = i === j ? 0 : -1;
      t.panel.hidden = i !== j;
    });
    if (i === 0) drawHists();
  }
  tabs.forEach((t, i) => {
    t.tab.addEventListener("click", () => select(i));
    t.tab.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        const n = (i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
        select(n); tabs[n].tab.focus(); e.preventDefault();
      }
    });
  });

  renderAll(data0);
  if (data0.status === "queued" || data0.status === "processing") setTimeout(poll, 300);
})();
