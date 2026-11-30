(function () {
  const drop = document.getElementById("drop");
  const input = document.getElementById("file");
  const form = document.getElementById("upload-form");
  if (!drop || !input) return;
  const img = document.getElementById("preview-img");
  const nameEl = document.getElementById("preview-name");
  const metaEl = document.getElementById("preview-meta");
  const go = document.getElementById("go");
  const errBox = document.getElementById("upload-error");
  const note = document.getElementById("upload-note");
  const maxBytes = Number(input.dataset.maxBytes || 0);
  let url = null;

  const fmtSize = (b) => (b >= 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB");
  const showError = (msg) => { errBox.firstElementChild.textContent = msg; errBox.hidden = false; };
  const clearError = () => { errBox.hidden = true; };
  const busy = (text) => { go.disabled = !!text; go.textContent = text || "Enhance image"; };

  function show(file) {
    if (url) URL.revokeObjectURL(url);
    drop.classList.remove("has-file");
    clearError();
    note.hidden = true;
    if (!file) return;
    nameEl.textContent = file.name;
    metaEl.textContent = fmtSize(file.size);
    if (maxBytes && file.size > maxBytes) {
      note.textContent = "This file is " + fmtSize(file.size) + ". The server accepts up to " + fmtSize(maxBytes) +
        ", so your browser will shrink a copy before uploading. Your original file is not changed.";
      note.hidden = false;
    }
    url = URL.createObjectURL(file);
    img.onload = () => {
      metaEl.textContent = img.naturalWidth + " × " + img.naturalHeight + " · " + fmtSize(file.size);
      drop.classList.add("has-file");
    };
    img.onerror = () => {
      // Browsers cannot preview some formats (TIFF). Show the file name instead.
      drop.querySelector(".drop-inner strong").textContent = file.name;
      drop.querySelector(".drop-inner span").textContent = fmtSize(file.size) + " · preview not available for this format";
    };
    img.src = url;
  }

  /* Re-encode as JPEG, lowering scale and quality until the file fits the limit. */
  async function shrink(file, limit) {
    let bmp;
    try {
      bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch (e) {
      throw new Error("This browser cannot open the file to shrink it. Use a JPEG or PNG under " + fmtSize(limit) + ".");
    }
    const target = limit * 0.9;
    let scale = 1; // keep full size first, only shrink pixels if quality alone is not enough
    const qualities = [0.92, 0.85, 0.78, 0.7];
    const canvas = document.createElement("canvas");
    for (let round = 0; round < 8; round++) {
      canvas.width = Math.max(16, Math.round(bmp.width * scale));
      canvas.height = Math.max(16, Math.round(bmp.height * scale));
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
      for (const q of qualities) {
        const blob = await new Promise((res) => canvas.toBlob(res, "image/jpeg", q));
        if (blob && blob.size <= target) {
          bmp.close && bmp.close();
          return new File([blob], file.name.replace(/\.[^.]+$/, "") + ".jpg", { type: "image/jpeg" });
        }
      }
      scale *= 0.8;
    }
    throw new Error("Could not shrink this image under " + fmtSize(limit) + ". Try a smaller file.");
  }

  input.addEventListener("change", () => show(input.files[0]));
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    if (e.dataTransfer && e.dataTransfer.files.length) {
      input.files = e.dataTransfer.files;
      show(input.files[0]);
    }
  });

  function describe(status, text) {
    if (status === 413) return "The host rejected the upload as too large (413). Use a smaller image.";
    if (status === 403) return "The security check failed (403). Reload the page and try again.";
    if (status === 504 || status === 408) return "The server took too long (" + status + "). Try a smaller image or a lower strength.";
    if (status === 0) return "Could not reach the server. Check your connection and try again.";
    const snippet = (text || "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 160);
    return "Upload failed (" + status + ")." + (snippet ? " " + snippet : "");
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearError();
    const file = input.files[0];
    if (!file) { showError("Choose an image file first."); return; }
    let toSend = file;
    try {
      if (maxBytes && file.size > maxBytes) { busy("Shrinking…"); toSend = await shrink(file, maxBytes); }
    } catch (err) { busy(""); showError(err.message); return; }

    const fd = new FormData(form);
    fd.set("image", toSend, toSend.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    xhr.setRequestHeader("X-CSRFToken", form.querySelector("[name=csrfmiddlewaretoken]").value);
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) busy(ev.loaded >= ev.total ? "Processing on server…" : "Uploading " + Math.round((ev.loaded / ev.total) * 100) + "%");
    };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (e2) { /* not JSON */ }
      if (xhr.status === 200 && data && data.url) { window.location.href = data.url; return; }
      busy("");
      showError(data && data.error ? data.error : describe(xhr.status, xhr.responseText));
    };
    xhr.onerror = () => { busy(""); showError(describe(0, "")); };
    xhr.ontimeout = () => { busy(""); showError(describe(504, "")); };
    busy("Uploading…");
    xhr.send(fd);
  });
})();
