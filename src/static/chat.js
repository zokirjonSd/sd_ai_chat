import { renderMarkdown } from "/static/markdown.js";

// Chat page: send a message, show which agent is working, render the answer.

const log = document.getElementById("log");
const composer = document.getElementById("composer");
const input = document.getElementById("message");
const sendButton = document.getElementById("send");
const threadList = document.getElementById("thread-list");
const newChatButton = document.getElementById("new-chat");
const greeting = log.firstElementChild;

// Mirrors the pipeline: guard -> sql -> execute -> respond.
const STAGES = [
  ["guard", "Checking"],
  ["sql", "Preparing"],
  ["execute", "Looking it up"],
  ["respond", "Writing"],
];

function scroll() {
  log.scrollTop = log.scrollHeight;
}

function addMessage(text, kind) {
  const li = document.createElement("li");
  li.className = `msg ${kind}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";

  if (kind.startsWith("bot")) {
    // Assistant replies may contain Markdown tables. `renderMarkdown` builds
    // DOM nodes and sets textContent on every leaf, so a database value that
    // happens to contain markup renders as text and cannot execute.
    bubble.append(renderMarkdown(text));
  } else {
    bubble.textContent = text;
  }

  li.append(bubble);
  log.append(li);
  scroll();
  return li;
}

function addStages() {
  const li = document.createElement("li");
  li.className = "msg bot";
  const strip = document.createElement("div");
  strip.className = "stages";
  for (const [id, label] of STAGES) {
    const span = document.createElement("span");
    span.dataset.stage = id;
    span.textContent = label;
    strip.append(span);
  }
  li.append(strip);
  log.append(li);
  scroll();

  // Advance the indicator on a timer. The server reports the stage it reached,
  // but only after the whole turn -- this is a progress hint, not a live trace.
  let index = 0;
  const mark = () => {
    strip.querySelectorAll("span").forEach((s, i) => {
      s.classList.toggle("on", i === index);
      s.classList.toggle("done", i < index);
    });
  };
  mark();
  const timer = setInterval(() => {
    if (index < STAGES.length - 1) {
      index += 1;
      mark();
    }
  }, 1400);

  return { li, stop: () => clearInterval(timer) };
}

// Nobody can know in advance how much a question returns, so every data answer
// says which slice it is showing and offers the next one. The button posts to
// /api/chat/more, which carries no text at all -- continuing a list never goes
// back through the firewall, because there is nothing new to inspect.
function addPager(li, data) {
  if (data.total === null || data.total === undefined || !data.row_count) return;
  const first = data.offset + 1;
  const last = data.offset + data.row_count;
  if (first === 1 && last >= data.total) return;

  const bar = document.createElement("div");
  bar.className = "pager";
  const label = document.createElement("span");
  label.textContent = `${first}–${last} / ${data.total}`;
  bar.append(label);

  if (last < data.total) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "more";
    button.textContent = "Ko'proq";
    button.addEventListener("click", () => {
      button.disabled = true;
      bar.remove();
      send({ url: "/api/chat/more" });
    });
    bar.append(button);
  }
  li.append(bar);
}

async function send({ url = "/api/chat", message = null }) {
  input.disabled = true;
  sendButton.disabled = true;

  const progress = addStages();
  const body = new FormData();
  if (message !== null) body.append("message", message);

  try {
    const res = await fetch(url, { method: "POST", body });

    if (res.status === 409) {
      const data = await res.json();
      window.location.href = data.next || "/";
      return;
    }

    const data = await res.json();
    progress.stop();
    progress.li.remove();

    const kind = data.blocked ? "bot blocked" : data.setup_error ? "bot error" : "bot";
    const li = addMessage(data.answer, kind);
    addPager(li, data);
    // The reply carries the sidebar with it: the first question is what titles
    // the thread, so this is the moment "New chat" becomes the question.
    renderThreads(data.conversations);

    if (data.setup_error) {
      const again = document.createElement("div");
      again.className = "hint";
      again.textContent = "You may need to reconnect. Use “Start over” above.";
      li.append(again);
    }
  } catch (err) {
    progress.stop();
    progress.li.remove();
    addMessage("Couldn't reach the server. Check it is still running.", "bot error");
  } finally {
    input.disabled = false;
    sendButton.disabled = false;
    input.focus();
    scroll();
  }
}

composer.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (!message) return;
  addMessage(message, "user");
  input.value = "";
  send({ message });
});

// ---------- conversations ----------

// The sidebar and the transcript always arrive together, so they cannot drift
// apart: whatever the server says is open is what gets drawn.
function renderThreads(threads) {
  if (!threads) return;
  threadList.replaceChildren();
  for (const thread of threads) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = thread.active ? "thread-item on" : "thread-item";
    button.textContent = thread.title;
    button.addEventListener("click", () => openThread(thread.id));
    li.append(button);
    threadList.append(li);
  }
}

function applyView(view) {
  renderThreads(view.conversations);
  log.replaceChildren();
  if (!view.messages.length) log.append(greeting);
  for (const message of view.messages) {
    addMessage(message.text, message.role === "user" ? "user" : "bot");
  }
  scroll();
}

async function openThread(id) {
  const body = new FormData();
  body.append("conversation_id", id);
  await post("/api/chat/open", body);
}

async function post(url, body) {
  const res = await fetch(url, { method: "POST", body });
  if (res.status === 409) {
    const data = await res.json();
    window.location.href = data.next || "/";
    return;
  }
  applyView(await res.json());
}

newChatButton.addEventListener("click", () => post("/api/chat/new", new FormData()));

const initial = document.getElementById("initial-view");
if (initial) applyView(JSON.parse(initial.textContent));

input.focus();
