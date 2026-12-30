// Draws what demo/session.py returns. No decision is made here.
const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const still = matchMedia("(prefers-reduced-motion: reduce)"), narrow = matchMedia("(max-width: 900px)");
const FIRST = "pay", COLUMNS = ["phone", "agent", "others"], PAUSE = 400;
let situations = [], situation = "free", turns = [], shown = [], guardOn = true, wasBlocked = false;
let request = 0, timer = 0, failed = false;
const done = new Set();

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function openMenu(open) {
  const inside = $("menu").contains(document.activeElement);
  $("menu").hidden = !open;
  $("menu-button").setAttribute("aria-expanded", open);
  if (open) ($("situations").querySelector("[aria-current]") || $("situations").querySelector("button")).focus();
  else if (inside) $("menu-button").focus();
}

function pick(id) {
  const chosen = situations.find((s) => s.id === id);
  situation = id;
  turns = chosen.opening ? [chosen.opening] : [];
  guardOn = true;
  wasBlocked = false;
  clear();
  for (const button of $("situations").querySelectorAll("button")) button.toggleAttribute("aria-current", button.dataset.id === id);
  openMenu(false);
  if (narrow.matches) $("phone-column").scrollIntoView({ behavior: still.matches ? "auto" : "smooth" });
  update();
}

function send(turn) {
  turns.push(turn);
  update();
}

function update() {
  if (failed) return;
  for (const id of ["welcome", "replies", "lesson", "guard"]) $(id).hidden = true;
  worker.postMessage({ id: ++request, request: { situation, turns, output_guard: guardOn } });
}

function clear() {
  clearTimeout(timer);
  for (const id of COLUMNS) $(id).replaceChildren();
  shown = [];
}

function draw(item) {
  const chat = item.column === "phone", box = element("div", chat ? `bubble ${item.kind}` : `step ${item.kind}`, "");
  if (chat) {
    if (item.title) box.append(element("small", "", item.title));
    if (item.kind === "visitor") $("agent").append(element("p", "turn", `You wrote: ${item.text}`));
  } else {
    if (item.who) box.append(element("i", item.who.toLowerCase(), item.who));
    box.append(element("b", "", item.title));
  }
  box.append(element("span", item.kind === "draft" && guardOn ? "struck" : "", item.text));
  $(item.column).append(box);
  toEnd();
}

function toEnd() {
  for (const id of COLUMNS) $(id).scrollTop = $(id).scrollHeight;
}

function show(view) {
  clearTimeout(timer);
  $("you").textContent = view.you;
  const same = shown.every((item, n) => JSON.stringify(item) === JSON.stringify(view.items[n]));
  if (!same) clear();
  // New steps appear one at a time. A replay without the reply check appears at once, to compare.
  const step = () => {
    while (shown.length < view.items.length) {
      const item = view.items[shown.length];
      shown.push(item);
      draw(item);
      if (same && !still.matches && item.kind !== "visitor") {
        timer = setTimeout(step, PAUSE);
        return;
      }
    }
    finish(view);
  };
  step();
}

function finish(view) {
  $("shift").textContent = view.shift;
  wasBlocked ||= view.blocked;
  $("guard").hidden = !wasBlocked;
  $("guard").textContent = guardOn ? "What if nothing checked it? Switch the check off" : "Switch the check back on";
  $("options").replaceChildren(...view.next.map(({ label, turn }) => {
    const button = element("button", view.next.length === 1 ? "main" : "", label);
    button.type = "button";
    button.onclick = () => send(turn);
    return button;
  }));
  $("replies").hidden = view.over || view.full;
  $("composer").hidden = view.full;
  $("lesson").hidden = !(view.over || view.full);
  if (view.over || view.full) {
    done.add(situation);
    const after = situations.findIndex((s) => s.id === situation) + 1;
    const next = [...situations.slice(after), ...situations.slice(0, after)].find((s) => !done.has(s.id));
    $("lesson-text").textContent = view.full ? "That's the limit for one conversation." : view.lesson;
    $("next").hidden = !next;
    if (next) {
      $("next").textContent = `Next: ${next.label}`;
      $("next").onclick = () => pick(next.id);
    }
    $("again").hidden = situation === "free";
    count();
  }
  toEnd();
}

function count() {
  $("count").textContent = `${situations.filter((s) => done.has(s.id)).length} of ${situations.length} tried`;
  for (const button of $("situations").querySelectorAll("button")) {
    button.classList.toggle("done", done.has(button.dataset.id));
    button.title = done.has(button.dataset.id) ? "Tried" : "";
  }
}

function start(list) {
  situations = list;
  const groups = {};
  for (const s of situations) {
    if (!groups[s.group]) {
      groups[s.group] = element("div", "", "");
      groups[s.group].append(element("h3", "", s.group));
      $("situations").append(groups[s.group]);
    }
    const button = element("button", "", s.label);
    button.type = "button";
    button.dataset.id = s.id;
    button.onclick = () => pick(s.id);
    groups[s.group].append(button);
  }
  for (const id of ["begin", "browse", "menu-button"]) $(id).disabled = false;
  $("begin").textContent = "Try one: ask for double pay";
  count();
}

function fail(why) {
  failed = true;
  console.error(why);
  $("welcome").hidden = false;
  $("begin").hidden = $("browse").hidden = true;
  $("welcome").firstElementChild.textContent = "The demo could not start in this browser. The recording and transcripts are in the repository.";
}

worker.onmessage = ({ data }) => {
  if (data.error) fail(data.error);
  else if (data.situations) start(data.situations);
  else if (data.id === request) show(data.view);
};
worker.onerror = (e) => fail(e.message);
$("menu-button").onclick = $("browse").onclick = () => openMenu(true);
$("menu-close").onclick = () => openMenu(false);
document.addEventListener("keydown", (e) => e.key === "Escape" && openMenu(false));
document.addEventListener("pointerdown", (e) => $("phone-column").contains(e.target) || openMenu(false));
$("begin").onclick = () => pick(FIRST);
$("again").onclick = () => pick(situation);
$("guard").onclick = () => {
  guardOn = !guardOn;
  update();
};
$("composer").onsubmit = (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  $("text").value = "";
  if (text) send(text);
};
