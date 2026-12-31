import { $ } from "./state.js";
import { make } from "./ui.js";
import { icon } from "./reader.js";

const wide = matchMedia("(min-width: 761px)");

/** One shared menu for every story: a sheet on phones, a small popover next to the button elsewhere. */
export function openMenu(anchor, title, items) {
  const menu = $("#story-menu");
  $("#story-menu-title").textContent = title;
  $("#story-menu-items").replaceChildren(...items.map(({ symbol, label, hint, run }) => {
    const button = make("button");
    button.type = "button";
    const text = make("span", "", label);
    if (hint) text.append(make("small", "", hint));
    button.append(icon(symbol), text);
    button.onclick = () => { menu.close(); run(); };
    return button;
  }));
  menu.showModal();
  if (!wide.matches) return;
  const from = anchor.getBoundingClientRect();
  const { width, height } = menu.getBoundingClientRect();
  const below = from.bottom + 6;
  menu.style.setProperty("--menu-left", `${Math.max(12, from.right - width)}px`);
  menu.style.setProperty("--menu-top", `${below + height > innerHeight - 12 ? Math.max(12, from.top - height - 6) : below}px`);
  window.addEventListener("scroll", () => menu.close(), { once: true, passive: true });
}
