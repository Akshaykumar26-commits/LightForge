(() => {
  const REPO = "Akshaykumar26-commits/LightForge";
  const root = document.documentElement;
  const $ = (sel, scope = document) => scope.querySelector(sel);
  const $$ = (sel, scope = document) => [...scope.querySelectorAll(sel)];

  /* ---------- theme ---------- */
  $("#theme-toggle")?.addEventListener("click", () => {
    const current = root.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    const next = current === "light" ? "dark" : "light";
    root.dataset.theme = next;
    try {
      localStorage.setItem("lf-theme", next);
    } catch (e) {
      /* storage can be blocked; the choice then lasts until the page closes */
    }
  });

  /* ---------- a note for visitors who are not on Windows ---------- */
  const platform = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.userAgent || "";
  if (!/Windows/i.test(platform)) {
    const notice = $("#os-notice");
    if (notice) notice.hidden = false;
  }

  /* ---------- latest release: version, sizes, date and checksums ----------
     The page already works without this (links point at "latest" and the text is a sensible default). */
  const megabytes = (bytes) => `${Math.round(bytes / 1048576)} MB`;
  const setText = (selector, text) => $$(selector).forEach((el) => (el.textContent = text));
  const sha = (asset) => (asset && typeof asset.digest === "string" ? asset.digest.replace(/^sha256:/, "") : "");

  fetch(`https://api.github.com/repos/${REPO}/releases/latest`, { headers: { Accept: "application/vnd.github+json" } })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`GitHub answered ${r.status}`))))
    .then((release) => {
      const setup = release.assets.find((a) => a.name === "LightForge-Setup.exe");
      const zip = release.assets.find((a) => a.name === "LightForge-portable.zip");
      if (release.tag_name) {
        setText("[data-version]", release.tag_name.replace(/^v/, ""));
        setText("[data-version-tag]", release.tag_name);
      }
      if (release.published_at) {
        setText("[data-date]", new Date(release.published_at).toLocaleDateString("en", { year: "numeric", month: "long", day: "numeric" }));
      }
      if (setup) {
        setText("[data-setup-size]", megabytes(setup.size));
        $$('[data-dl="setup"]').forEach((a) => (a.href = setup.browser_download_url));
      }
      if (zip) {
        setText("[data-zip-size]", megabytes(zip.size));
        $$('[data-dl="zip"]').forEach((a) => (a.href = zip.browser_download_url));
      }
      if (sha(setup) || sha(zip)) {
        setText("[data-hash-setup]", sha(setup) || "not available");
        setText("[data-hash-zip]", sha(zip) || "not available");
        const box = $("#hashes");
        if (box) box.hidden = false;
      }
    })
    .catch(() => {
      /* offline, rate-limited or blocked: keep the defaults in the page */
    });

  /* ---------- before / after ---------- */
  const compareBox = $("#compare-box");
  const compareRange = $("#compare-range");
  if (compareBox && compareRange) {
    const move = () => compareBox.style.setProperty("--pos", `${compareRange.value}%`);
    compareRange.addEventListener("input", move);
    move();
  }

  /* ---------- result views ---------- */
  const VIEWS = {
    stress: {
      src: "/assets/shot-stress.png",
      title: "Von Mises stress",
      alt: "Von Mises stress coloured on the optimized bracket, highest at the strut roots",
      caption:
        "Stress is highest where the struts meet the base, which is exactly where the optimizer left material. Colours run to the 99th percentile because stress right next to a support or load spikes in a voxel model.",
    },
    displacement: {
      src: "/assets/shot-displacement.png",
      title: "Displacement, exaggerated",
      alt: "The optimized bracket drawn deformed and coloured by displacement, largest at the loaded top flange",
      caption:
        "The part drawn deformed, exaggerated so it can be seen, and coloured by how far each point moves: the loaded flange moves most and the held base not at all. A slider sets the exaggeration.",
    },
    overlay: {
      src: "/assets/shot-overlay.png",
      title: "Optimized over the original",
      alt: "The optimized bracket in green over a faint ghost of the original",
      caption: "The optimized part in green over a faint ghost of the original, so you can see exactly what was removed.",
    },
  };
  const viewImg = $("#view-img");
  const tabs = $$(".tab");
  tabs.forEach((tab) =>
    tab.addEventListener("click", () => {
      const view = VIEWS[tab.dataset.view];
      if (!view || !viewImg) return;
      tabs.forEach((t) => {
        const on = t === tab;
        t.classList.toggle("on", on);
        t.setAttribute("aria-pressed", String(on));
      });
      viewImg.src = view.src;
      viewImg.alt = view.alt;
      $("#view-title").textContent = view.title;
      $("#view-caption").textContent = view.caption;
    }),
  );

  /* ---------- reveal on scroll ---------- */
  const items = $$(".reveal");
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver(
      (entries) =>
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("in");
            io.unobserve(entry.target);
          }
        }),
      { threshold: 0.12, rootMargin: "0px 0px -6% 0px" },
    );
    items.forEach((el) => io.observe(el));
  } else {
    items.forEach((el) => el.classList.add("in"));
  }
})();
