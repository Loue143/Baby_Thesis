(function () {
  "use strict";

  const IMAGE_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
  const results = new WeakMap();

  function readPixels(file) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      const url = URL.createObjectURL(file);
      image.onload = () => {
        const scale = Math.min(1, 900 / Math.max(image.naturalWidth, image.naturalHeight));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
        const context = canvas.getContext("2d", { willReadFrequently: true });
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        URL.revokeObjectURL(url);
        resolve({ width: canvas.width, height: canvas.height,
          data: context.getImageData(0, 0, canvas.width, canvas.height).data });
      };
      image.onerror = () => { URL.revokeObjectURL(url); reject(new Error("Image could not be opened.")); };
      image.src = url;
    });
  }

  function scan(picture) {
    const { width, height, data } = picture;
    const gray = new Uint8Array(width * height);
    let saturated = 0;
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      const r = data[i], g = data[i + 1], b = data[i + 2];
      gray[p] = Math.round(0.299 * r + 0.587 * g + 0.114 * b);
      const max = Math.max(r, g, b), min = Math.min(r, g, b);
      if (max > 100 && max - min > 90) saturated++;
    }

    let lapSum = 0, lapSq = 0, count = 0;
    for (let y = 1; y < height - 1; y++) {
      for (let x = 1; x < width - 1; x++) {
        const p = y * width + x;
        const value = 4 * gray[p] - gray[p - 1] - gray[p + 1] - gray[p - width] - gray[p + width];
        lapSum += value; lapSq += value * value; count++;
      }
    }
    const lapVariance = lapSq / count - Math.pow(lapSum / count, 2);
    const blockers = [];
    const warnings = [];
    if (lapVariance < 28) blockers.push("The image is extremely blurry or out of focus.");
    else if (lapVariance < 90) warnings.push("The image may be a little blurry; check that text is readable.");

    // Look for a dense, high-contrast boundary at two or more image edges.
    const bx = Math.max(2, Math.floor(width * 0.012));
    const by = Math.max(2, Math.floor(height * 0.012));
    const darkFractions = [0, 1, 2, 3].map(side => {
      let dark = 0, total = 0;
      if (side < 2) {
        for (let x = side === 0 ? 0 : width - bx; x < (side === 0 ? bx : width); x++)
          for (let y = 0; y < height; y++) { total++; if (gray[y * width + x] < 45) dark++; }
      } else {
        for (let y = side === 2 ? 0 : height - by; y < (side === 2 ? by : height); y++)
          for (let x = 0; x < width; x++) { total++; if (gray[y * width + x] < 45) dark++; }
      }
      return dark / total;
    });
    const darkEdges = darkFractions.filter(value => value > 0.62).length;
    if (darkEdges >= 3)
      blockers.push("A large amount of content appears cut off along multiple image edges.");
    else if (darkEdges >= 2 || darkFractions.filter(value => value > 0.38).length >= 2)
      warnings.push("Some content may be close to an image edge; check that nothing important is cut off.");

    const markRatio = saturated / (width * height);
    if (markRatio > 0.14)
      blockers.push("The image has extensive colored marks or edits over the document.");
    else if (markRatio > 0.035)
      warnings.push("Colored marks were detected; check that they do not cover important information.");

    return { blockers, warnings };
  }

  function addNotice(input) {
    const notice = document.createElement("div");
    notice.className = "image-scan-notice";
    notice.hidden = true;
    notice.setAttribute("role", "status");
    notice.style.cssText = "margin-top:8px;padding:10px 12px;border-radius:8px;font-size:13px;line-height:1.45;background:#fff4e5;color:#7a3e00;border:1px solid #f3c98b";
    input.insertAdjacentElement("afterend", notice);
    return notice;
  }

  function init() {
    const form = document.getElementById("applicationForm");
    if (!form) return;
    const inputs = Array.from(form.querySelectorAll('input[type="file"]'));
    if (!inputs.length) return;
    const notices = new Map(inputs.map(input => [input, addNotice(input)]));

    inputs.forEach(input => input.addEventListener("change", async () => {
      const file = input.files && input.files[0];
      const notice = notices.get(input);
      results.set(input, { blockers: ["The image scan is still in progress."], warnings: [] });
      notice.hidden = !file;
      if (!file) return;
      notice.textContent = "Checking " + file.name + " on this device…";
      if (!IMAGE_TYPES.has(file.type)) {
        results.set(input, { blockers: [], warnings: ["This file is not scanned automatically."] });
        notice.textContent = file.type === "application/pdf"
          ? "PDF selected. The local image scanner checks JPG, PNG, and WebP files; this PDF will need staff review."
          : "This file type can’t be scanned as an image. Choose JPG, PNG, WebP, or PDF.";
        return;
      }
      try {
        const result = scan(await readPixels(file));
        results.set(input, result);
        const label = input.labels?.[0]?.textContent?.trim() || file.name;
        notice.style.background = result.blockers.length ? "#fff1f0" : result.warnings.length ? "#fff8e6" : "#ecfdf3";
        notice.style.color = result.blockers.length ? "#8a1c13" : result.warnings.length ? "#7a5200" : "#17643a";
        notice.style.borderColor = result.blockers.length ? "#f0b8b3" : result.warnings.length ? "#f0d695" : "#a8dfbd";
        notice.textContent = result.blockers.length
          ? "Image quality warning for “" + label + "”: " + result.blockers.join(" ") + " Replace this file before submitting."
          : result.warnings.length
            ? "Check “" + label + "”: " + result.warnings.join(" ") + " You can still submit if the image is readable and complete."
            : "Image check passed. No severe blur, major edge cutoff, or extensive markup was detected.";
      } catch (_) {
        results.set(input, { blockers: [], warnings: ["The image could not be checked automatically; please make sure it is readable and complete."] });
        notice.textContent = "The image could not be checked automatically; please make sure it is readable and complete. You can still submit.";
      }
    }));

    form.addEventListener("submit", event => {
      const failures = inputs.filter(input => {
        const file = input.files && input.files[0];
        const result = results.get(input);
        return file && (!result || (result.blockers && result.blockers.length));
      });
      if (!failures.length) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const notice = notices.get(failures[0]);
      notice.scrollIntoView({ behavior: "smooth", block: "center" });
      failures[0].focus();
    }, true);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
