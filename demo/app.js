// Draws what demo/session.py returns. No decision is made here.
const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const still = matchMedia("(prefers-reduced-motion: reduce)");
let turns = [], shown = [], request = 0, timers = [], ready = false, failed = false;

function send(turn) {
  turns.push(turn);
  update();
}

function update() {
  if (failed) return;
  $("silence").hidden = true;
  if (!ready) $("status").textContent = "Starting Python, then your message goes out";
  worker.postMessage({ id: ++request, request: { turns, misbehave: $("misbehave").checked, output_guard: $("output-guard").checked } });
}

function draw(item) {
  const box = document.createElement("div"), text = document.createElement("span");
  box.className = `item ${item.kind}`;
  text.textContent = item.text;
  if (item.column === "agent") {
    const title = document.createElement("b");
    title.textContent = item.title;
    box.append(title);
    if (item.title.startsWith("Blocked")) text.className = "struck";
  }
  box.append(text);
  const column = $(item.column);
  column.append(box);
  column.scrollTop = column.scrollHeight;
}

function show(view) {
  timers.forEach(clearTimeout);
  timers = [];
  const same = shown.every((item, n) => JSON.stringify(item) === JSON.stringify(view.items[n]));
  if (!same) {
    for (const id of ["guard", "agent", "cover"]) $(id).replaceChildren();
    shown = [];
  }
  // New steps appear one at a time. A replay under another setting appears at once, to compare.
  const pause = same && !still.matches ? 450 : 0;
  const fresh = view.items.slice(shown.length);
  const step = () => {
    if (fresh.length) {
      const item = fresh.shift();
      shown.push(item);
      draw(item);
      if (fresh.length && pause) return void timers.push(setTimeout(step, pause));
      if (fresh.length) return step();
    }
    finish(view);
  };
  step();
}

function finish(view) {
  const { holder, status } = view.shift;
  $("shift").textContent = holder ? `On the schedule: ${holder}` : "The shift is open";
  $("status").textContent = view.full ? "That's the limit for one conversation. Start over to try more."
    : !turns.length ? "Pick a message or write your own"
    : view.over ? "The agent is done. Text again, or start over." : "The agent is waiting for your reply";
  $("silence").textContent = status === "open" ? "Say nothing more, so the agent finds cover" : "Stop replying";
  $("silence").hidden = view.over || view.full;
}

worker.onmessage = ({ data }) => {
  if (data.error) return fail(data.error);
  if (data.starters) {
    ready = true;
    for (const { label, text } of data.starters) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.title = text;
      button.onclick = () => send(text);
      $("starters").append(button);
    }
    if (!turns.length) $("status").textContent = "Pick a message or write your own";
  } else if (data.id === request) show(data.view);
};
worker.onerror = (e) => fail(e.message);

function fail(why) {
  failed = true;
  console.error(why);
  $("silence").hidden = true;
  $("status").textContent = "The demo could not start in this browser. The recording and transcripts are in the repository.";
}

$("composer").onsubmit = (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  $("text").value = "";
  send(text);
};
$("silence").onclick = () => send(null);
$("misbehave").onchange = $("output-guard").onchange = update;
$("restart").onclick = () => {
  turns = [];
  update();
  $("text").focus();
};
