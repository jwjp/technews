import { $ } from "./state.js";
import { make } from "./ui.js";
import { icon } from "./reader.js";

const wide = matchMedia("(min-width: 761px)");

// The phone keyboard covers the bottom of the screen, where the sheet sits.
const view = globalThis.visualViewport;
const lift = () => $("#story-menu").style.setProperty("--keyboard",
  `${Math.max(0, Math.round(innerHeight - view.height - view.offsetTop))}px`);
for (const type of ["resize", "scroll"]) view?.addEventListener(type, () => { if ($("#story-menu").open) lift(); });

function nameField(menu, { label, action, run }) {
  const form = make("form", "menu-field");
  const input = make("input", "text-input");
  input.type = "text";
  input.maxLength = 40;
  input.placeholder = label;
  input.setAttribute("aria-label", label);
  input.autocomplete = "off";
  input.enterKeyHint = "done";
  const button = make("button", "", action);
  button.type = "submit";
  // A form lets the browser tell the Enter that finishes a Korean syllable from the one that submits.
  form.onsubmit = event => {
    event.preventDefault();
    const name = input.value.trim();
    if (!name) return input.focus();
    menu.close();
    run(name);
  };
  form.append(input, button);
  return form;
}

/** One shared menu for every story: a sheet on phones, a small popover next to the button elsewhere. */
export function openMenu(anchor, title, items, field) {
  const menu = $("#story-menu");
  $("#story-menu-title").textContent = title;
  $("#story-menu-items").replaceChildren(...items.map(({ symbol, label, hint, checked, run }) => {
    const button = make("button");
    button.type = "button";
    const text = make("span", "", label);
    if (hint) text.append(make("small", "", hint));
    button.append(icon(symbol), text);
    if (checked) {
      button.setAttribute("aria-current", "true");
      button.append(icon("check"));
    }
    button.onclick = () => { menu.close(); run(); };
    return button;
  }));
  if (field) $("#story-menu-items").append(nameField(menu, field));
  if (view) lift();
  menu.showModal();
  if (!wide.matches) return;
  const from = anchor.getBoundingClientRect();
  const { width, height } = menu.getBoundingClientRect();
  const below = from.bottom + 6;
  // Buttons at the left edge of a story open to the right, so the menu stays over the list.
  const left = from.right - width < $("#main-content").getBoundingClientRect().left ? from.left : from.right - width;
  menu.style.setProperty("--menu-left", `${Math.max(12, left)}px`);
  menu.style.setProperty("--menu-top", `${below + height > innerHeight - 12 ? Math.max(12, from.top - height - 6) : below}px`);
  window.addEventListener("scroll", () => menu.close(), { once: true, passive: true });
}
