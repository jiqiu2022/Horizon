const all = (what, where = document) => [...where.querySelectorAll(what)];
const items = all(".list details"), lists = all(".list"), page = document.querySelector("article"), root = document.documentElement;
const steps = all("[data-step]"), bars = new Map(all(".sky > a").map(bar => [bar.hash.slice(1), bar]));
const reader = matchMedia("(min-width:48rem)"), big = matchMedia("(min-width:88rem)"), day = document.body.dataset.day;
let at = -1, read = [];
root.classList.add("js");

// What was read stays marked in this browser, for the day looked at last.
const paint = id => [document.getElementById(id), bars.get(id)].forEach(one => one?.classList.add("read"));
const mark = id => {
  if (read.includes(id)) return;
  read.push(id);
  paint(id);
  try { localStorage.setItem("read", JSON.stringify({ day, items: read })); } catch {}
};
try {
  const kept = JSON.parse(localStorage.getItem("read"));
  if (kept?.day === day) (read = kept.items).forEach(paint);
} catch {}

// The reader holds the texts of all items, one after the other. The item at its top is the current one: its title and
// its bar are lit, whether one got there by choosing it or by scrolling.
const texts = [];
const fill = () => {
  items.forEach(item => {
    const text = document.createElement("div"), section = item.closest("section");
    text.className = item.className;
    if (item === section.querySelector("details")) text.innerHTML = `<p class="part">${section.querySelector("h2").firstChild.textContent}</p>`;
    text.append(...item.lastChild.cloneNode(true).childNodes);
    texts.push(text);
  });
  page.replaceChildren(...texts);
};
const light = (to, follow = true) => {
  if (to === at) return;
  if (items[at]) {
    items[at].firstChild.removeAttribute("aria-current");
    bars.get(items[at].id).classList.remove("on");
    mark(items[at].id);
  }
  at = to;
  items[at].firstChild.setAttribute("aria-current", "true");
  bars.get(items[at].id).classList.add("on");
  steps.forEach(button => { button.disabled = !items[at + Number(button.dataset.step)]; });
  if (follow) items[at].firstChild.scrollIntoView({ block: "nearest" });
};
const place = n => texts[n].offsetTop - texts[0].offsetTop;
const show = to => {
  const item = items[to];
  if (!item) return;
  if (!reader.matches) {
    item.open = true;
    item.scrollIntoView();
    return;
  }
  light(to);
  page.scrollTop = place(to);
  history.replaceState(null, "", "#" + item.id);
};
page.addEventListener("scroll", () => {
  if (!reader.matches) return;
  let now = texts.length - 1;
  while (now > 0 && place(now) > page.scrollTop + 8) now--;
  light(now);
});

items.forEach((item, n) => {
  const bar = bars.get(item.id), title = item.firstChild;
  bar.title = title.lastChild.textContent;
  bar.addEventListener("click", event => { event.preventDefault(); show(n); });
  title.addEventListener("click", event => {
    if (!reader.matches) return;
    event.preventDefault();
    show(n);
    if (!event.detail) page.focus();  // chosen with the keyboard
  });
  item.addEventListener("toggle", () => { if (item.open) mark(item.id); });
});
steps.forEach(button => button.addEventListener("click", () => show(at + Number(button.dataset.step))));

// J and K go through everything; so do the arrows, except in the text, where they scroll. Left and right change the column.
const column = way => {
  const now = items[at]?.closest("section");
  const next = all("section").filter(one => one.querySelector("details"));
  const target = next[next.indexOf(now) + way];
  if (target) show(items.indexOf(target.querySelector("details")));
};
const keys = { j: () => show(at + 1), k: () => show(at - 1), ArrowDown: () => show(at + 1), ArrowUp: () => show(at - 1), ArrowRight: () => column(1), ArrowLeft: () => column(-1), " ": () => page.scrollBy(0, page.clientHeight * .85) };
addEventListener("keydown", event => {
  if (event.key === "Escape") all(".pop[open]").forEach(pop => { pop.open = false; });
  const focus = document.activeElement;
  const own = event.key === " " ? focus !== document.body : event.key.startsWith("Arrow") && page.contains(focus);
  if (!reader.matches || own || event.metaKey || event.ctrlKey || event.altKey || !keys[event.key]) return;
  event.preventDefault();
  keys[event.key]();
});
addEventListener("click", event => all(".pop[open]").forEach(pop => { if (!pop.contains(event.target)) pop.open = false; }));

// On a big screen everything should be in sight: the largest type with which no column has to scroll.
const fit = () => {
  root.style.removeProperty("--fs");
  if (at >= 0) page.scrollTop = place(at);  // the lines break elsewhere now
  if (!big.matches) return;
  const fits = size => { root.style.setProperty("--fs", size + "px"); return lists.every(list => list.scrollHeight <= list.clientHeight + 1); };
  for (let size = 19; size >= 13; size -= .5) if (fits(size)) return;
  root.style.setProperty("--fs", "14px");
};
fit();
addEventListener("resize", fit);
document.fonts.ready.then(fit);

const start = () => {
  if (reader.matches && !texts.length && items.length) {
    fill();
    light(0, false);
  }
  const wanted = document.getElementById(location.hash.slice(1));
  const item = wanted?.matches(".list details") ? wanted : reader.matches && wanted?.querySelector(".list details");
  if (item) show(items.indexOf(item));
};
start();
addEventListener("hashchange", start);
reader.addEventListener("change", start);
