// tetragon.sh: the bar over the hero, the render/drawing comparison, the workbench tabs and
// the copy button. Nothing else runs.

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
