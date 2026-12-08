// tetragon.sh: the bar over the hero and its menu, the render/drawing comparison, the
// workbench tabs, the feature groups, the timelapse and the copy button. Nothing else runs.

const bar = document.querySelector("[data-bar]");
const hero = document.querySelector("[data-hero]");
if (bar && hero && "IntersectionObserver" in window) {
  // Clear over the hero render; black once the hero has scrolled up under it.
  new IntersectionObserver(([entry]) => bar.classList.toggle("solid", !entry.isIntersecting), {
    rootMargin: `-${bar.offsetHeight}px 0px 0px 0px`,
  }).observe(hero);
} else if (bar) {
  bar.classList.add("solid");
}

const menu = document.querySelector("[data-menu]");
if (bar && menu) {
  // On narrow screens the sections fold into a menu under the bar.
  const setOpen = (open) => {
    bar.classList.toggle("open", open);
    menu.setAttribute("aria-expanded", String(open));
  };
  menu.addEventListener("click", () => setOpen(!bar.classList.contains("open")));
  for (const link of bar.querySelectorAll("nav a")) link.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && bar.classList.contains("open")) {
      setOpen(false);
      menu.focus();
    }
  });
}

const features = document.querySelector("[data-features]");
if (features) {
  // Every group open on wide screens; on phones they start closed and open one by one.
  const phone = window.matchMedia("(max-width: 560px)");
  const groups = [...features.querySelectorAll("details")];
  const fit = () => groups.forEach((group) => (group.open = !phone.matches));
  fit();
  phone.addEventListener("change", fit);
  for (const group of groups) {
    group.querySelector("summary").addEventListener("click", (event) => {
      if (!phone.matches) event.preventDefault();
    });
  }
}

for (const compare of document.querySelectorAll("[data-compare]")) {
  const over = compare.querySelector("[data-compare-over]");
  const range = compare.querySelector("[data-compare-range]");
  const handle = compare.querySelector("[data-compare-handle]");
  const show = () => {
    const share = Number(range.value);
    over.style.clipPath = `inset(0 ${100 - share}% 0 0)`;
    handle.style.left = `${share}%`;
  };
  range.addEventListener("input", show);
  show();
}

for (const tabs of document.querySelectorAll("[data-tabs]")) {
  const buttons = [...tabs.querySelectorAll('[role="tab"]')];
  const select = (button, focus) => {
    for (const other of buttons) {
      const chosen = other === button;
      other.setAttribute("aria-selected", String(chosen));
      other.tabIndex = chosen ? 0 : -1;
      document.getElementById(other.getAttribute("aria-controls")).hidden = !chosen;
    }
    if (focus) button.focus();
  };
  buttons.forEach((button, index) => {
    button.tabIndex = index === 0 ? 0 : -1;
    button.addEventListener("click", () => select(button, false));
    button.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (step) select(buttons[(index + step + buttons.length) % buttons.length], true);
    });
  });
}

for (const button of document.querySelectorAll("[data-copy]")) {
  const code = button.parentElement.querySelector("[data-code]");
  button.addEventListener("click", async () => {
    // The commands without their prompts.
    const text = [...code.childNodes]
      .filter((node) => !(node.classList && node.classList.contains("p")))
      .map((node) => node.textContent)
      .join("");
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Select and copy";
    }
    setTimeout(() => (button.textContent = "Copy"), 2000);
  });
}

const still = window.matchMedia("(prefers-reduced-motion: reduce)");
for (const video of document.querySelectorAll("[data-motion]")) {
  // The timelapse plays by itself, muted, unless the reader asks for less motion: then it
  // waits, with its controls, for a click.
  const fit = () => {
    if (still.matches) {
      video.pause();
      video.controls = true;
    } else {
      video.controls = false;
      video.play().catch(() => (video.controls = true));
    }
  };
  fit();
  still.addEventListener("change", fit);
}
