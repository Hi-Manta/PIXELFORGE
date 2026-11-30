/* Before/after viewer: slider, side by side, hold-to-flip. Keyboard accessible. */
window.PFCompare = (function () {
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  function init(root) {
    const stage = root.querySelector("#stage");
    const handle = root.querySelector("#handle");
    const hint = root.querySelector("#cmp-hint");
    const after = root.querySelector("#img-after");
    const buttons = Array.from(root.querySelectorAll(".cmp-bar button"));
    const hints = {
      slider: "Drag anywhere on the image, or use the arrow keys on the handle",
      side: "Original on the left, enhanced on the right",
      flip: "Press and hold the image (or hold Space) to see the original",
    };
    let mode = "slider", pos = 50, ready = false, dragging = false;

    function setPos(p) {
      pos = clamp(p, 0, 100);
      root.style.setProperty("--pos", pos + "%");
      handle.setAttribute("aria-valuenow", Math.round(pos));
    }
    function setMode(m) {
      mode = m;
      root.dataset.mode = m;
      root.classList.remove("show-before");
      buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === m)));
      hint.textContent = ready ? hints[m] : "Original image";
      stage.tabIndex = m === "flip" ? 0 : -1;
    }
    function fromEvent(e) {
      const r = stage.getBoundingClientRect();
      setPos(((e.clientX - r.left) / r.width) * 100);
    }

    stage.addEventListener("pointerdown", (e) => {
      if (!ready) return;
      if (mode === "slider") { dragging = true; stage.setPointerCapture(e.pointerId); fromEvent(e); }
      else if (mode === "flip") { root.classList.add("show-before"); stage.setPointerCapture(e.pointerId); }
    });
    stage.addEventListener("pointermove", (e) => { if (dragging) fromEvent(e); });
    const release = () => { dragging = false; root.classList.remove("show-before"); };
    stage.addEventListener("pointerup", release);
    stage.addEventListener("pointercancel", release);
    handle.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 10 : 2;
      if (e.key === "ArrowLeft" || e.key === "ArrowDown") { setPos(pos - step); e.preventDefault(); }
      else if (e.key === "ArrowRight" || e.key === "ArrowUp") { setPos(pos + step); e.preventDefault(); }
      else if (e.key === "Home") { setPos(0); e.preventDefault(); }
      else if (e.key === "End") { setPos(100); e.preventDefault(); }
    });
    stage.addEventListener("keydown", (e) => {
      if (mode === "flip" && ready && e.key === " ") { root.classList.add("show-before"); e.preventDefault(); }
    });
    stage.addEventListener("keyup", (e) => { if (e.key === " ") root.classList.remove("show-before"); });
    buttons.forEach((b) => b.addEventListener("click", () => ready && setMode(b.dataset.mode)));

    buttons.forEach((b) => (b.disabled = true));
    setMode("slider");

    return {
      setReady(url) {
        if (ready) return;
        after.onload = () => {
          ready = true;
          root.classList.remove("pending");
          buttons.forEach((b) => (b.disabled = false));
          setMode(mode);
        };
        after.src = url;
      },
      isReady: () => ready,
    };
  }
  return { init };
})();
