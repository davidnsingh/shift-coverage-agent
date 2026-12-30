// Draws what demo/session.py returns. No decision is made here.
const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const still = matchMedia("(prefers-reduced-motion: reduce)"), narrow = matchMedia("(max-width: 980px)");
const FIRST = "pay", CHAT = ["visitor", "agent"], PAUSE = 400;
let situations = [], situation = "free", turns = [], shown = [], guardOn = true, wasBlocked = false;
let request = 0, timer = 0, failed = false;
const done = new Set();
$("menu").open = !narrow.matches;

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function pick(id) {
  const chosen = situations.find((s) => s.id === id);
  situation = id;
  turns = chosen.opening ? [chosen.opening] : [];
  guardOn = true;
  wasBlocked = false;
  clear();
  for (const button of $("situations").querySelectorAll("button")) button.toggleAttribute("aria-current", button.dataset.id === id);
  if (narrow.matches) {
    $("menu").open = false;
    $("phone").scrollIntoView({ behavior: still.matches ? "auto" : "smooth" });
  }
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
  $("chat").replaceChildren();
  $("steps").replaceChildren();
  shown = [];
}

function draw(item) {
  const chat = CHAT.includes(item.kind), box = element("div", chat ? `bubble ${item.kind}` : `step ${item.kind}`, "");
  if (chat) {
    if (item.title) box.append(element("small", "", item.title));
    if (item.kind === "visitor") $("steps").append(element("p", "turn", `You wrote: ${item.text}`));
  } else {
    if (item.who) box.append(element("i", item.who.toLowerCase(), item.who));
    box.append(element("b", "", item.title));
  }
  box.append(element("span", item.kind === "draft" && guardOn ? "struck" : "", item.text));
  const list = $(chat ? "chat" : "steps");
  list.append(box);
  for (const id of ["chat", "steps"]) $(id).scrollTop = $(id).scrollHeight;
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
  $("guard").textContent = guardOn ? "What if nothing checked the reply? Switch the check off" : "Switch the check back on";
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
  for (const id of ["chat", "steps"]) $(id).scrollTop = $(id).scrollHeight;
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
  let group = "";
  for (const s of situations) {
    if (s.group !== group) $("situations").append(element("h3", "", (group = s.group)));
    const button = element("button", "", s.label);
    button.type = "button";
    button.dataset.id = s.id;
    button.onclick = () => pick(s.id);
    $("situations").append(button);
  }
  $("begin").disabled = false;
  $("begin").textContent = "Ask for double pay";
  count();
}

function fail(why) {
  failed = true;
  console.error(why);
  $("welcome").hidden = false;
  $("begin").hidden = true;
  $("welcome").firstElementChild.textContent = "The demo could not start in this browser. The recording and transcripts are in the repository.";
}

worker.onmessage = ({ data }) => {
  if (data.error) fail(data.error);
  else if (data.situations) start(data.situations);
  else if (data.id === request) show(data.view);
};
worker.onerror = (e) => fail(e.message);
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
