const loginScreen = document.querySelector("#login-screen");
const loginForm = document.querySelector("#login-form");
const loginError = document.querySelector("#login-error");
const workspace = document.querySelector("#workspace");
const list = document.querySelector("#conversation-list");
const messages = document.querySelector("#messages");
const welcome = document.querySelector("#welcome");
const messageForm = document.querySelector("#message-form");
const messageInput = document.querySelector("#message-input");
const sendButton = document.querySelector("#send-button");
const title = document.querySelector("#conversation-title");
const sidebar = document.querySelector("#sidebar");
const scrim = document.querySelector("#sidebar-scrim");
let currentId = null;
let sending = false;

async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  const result = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== "/api/login") {
    showLogin();
    throw new Error("Your session expired. Please sign in again.");
  }
  if (!response.ok) throw new Error(result.error || "Request failed.");
  return result;
}

function showLogin(message = "") {
  workspace.hidden = true;
  loginScreen.hidden = false;
  loginError.textContent = message;
  loginForm.querySelector("input").focus();
}

function showWorkspace() {
  loginScreen.hidden = true;
  workspace.hidden = false;
  messageInput.focus();
}

function addMessage(role, content, isError = false) {
  welcome.hidden = true;
  const row = document.createElement("div");
  row.className = `message ${role}${isError ? " error" : ""}`;
  const bubble = document.createElement("div");
  bubble.className = "message-bubble";
  if (role === "assistant") {
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = "ASSISTANT";
    bubble.append(label);
  }
  const text = document.createElement("span");
  text.textContent = content;
  bubble.append(text);
  row.append(bubble);
  messages.append(row);
  messages.scrollTop = messages.scrollHeight;
  return row;
}

function clearMessages() {
  messages.querySelectorAll(".message, .typing-indicator").forEach((item) => item.remove());
  welcome.hidden = false;
}

function setSidebar(open) {
  sidebar.classList.toggle("open", open);
  scrim.classList.toggle("visible", open);
}

async function loadConversations(selectFirst = false) {
  const data = await request("/api/conversations");
  list.replaceChildren();
  for (const conversation of data.conversations) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `conversation-button${conversation.id === currentId ? " active" : ""}`;
    button.dataset.id = conversation.id;
    button.textContent = conversation.title;
    button.addEventListener("click", () => openConversation(conversation.id));
    list.append(button);
  }
  if (selectFirst && !currentId && data.conversations.length) {
    await openConversation(data.conversations[0].id);
  }
}

async function openConversation(id) {
  currentId = id;
  const data = await request(`/api/conversations/${encodeURIComponent(id)}/messages`);
  clearMessages();
  for (const message of data.messages) addMessage(message.role, message.content);
  const button = [...list.children].find((item) => item.dataset.id === id);
  title.textContent = button?.textContent || "Your conversation";
  list.querySelectorAll(".conversation-button").forEach((item) =>
    item.classList.toggle("active", item.dataset.id === id),
  );
  setSidebar(false);
  messages.scrollTop = messages.scrollHeight;
}

async function createConversation() {
  const conversation = await request("/api/conversations", {
    method: "POST",
    body: JSON.stringify({}),
  });
  currentId = conversation.id;
  title.textContent = "What can I help you with?";
  clearMessages();
  await loadConversations();
  setSidebar(false);
  messageInput.focus();
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = loginForm.querySelector("input").value;
  loginError.textContent = "";
  try {
    await request("/api/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
    loginForm.reset();
    const data = await request("/api/me");
    document.querySelector("#provider-label").textContent = data.provider;
    showWorkspace();
    await loadConversations(true);
  } catch (error) {
    showLogin(error.message);
  }
});

document.querySelector("#new-chat").addEventListener("click", () => {
  createConversation().catch((error) => addMessage("assistant", error.message, true));
});

document.querySelector("#logout").addEventListener("click", async () => {
  await request("/api/logout", { method: "POST", body: JSON.stringify({}) });
  currentId = null;
  setSidebar(false);
  showLogin();
});

document.querySelector("#open-sidebar").addEventListener("click", () => setSidebar(true));
document.querySelector("#close-sidebar").addEventListener("click", () => setSidebar(false));
scrim.addEventListener("click", () => setSidebar(false));

messageInput.addEventListener("input", () => {
  messageInput.style.height = "auto";
  messageInput.style.height = `${Math.min(messageInput.scrollHeight, 180)}px`;
});
messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    messageForm.requestSubmit();
  }
});

messageForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const content = messageInput.value.trim();
  if (!content || sending) return;
  sending = true;
  sendButton.disabled = true;
  messageInput.disabled = true;
  addMessage("user", content);
  messageInput.value = "";
  messageInput.style.height = "auto";
  const typing = document.createElement("div");
  typing.className = "typing-indicator";
  typing.textContent = "Thinking…";
  messages.append(typing);
  messages.scrollTop = messages.scrollHeight;
  try {
    if (!currentId) {
      const conversation = await request("/api/conversations", {
        method: "POST",
        body: JSON.stringify({}),
      });
      currentId = conversation.id;
      await loadConversations();
    }
    if (title.textContent === "What can I help you with?") {
      title.textContent = content.slice(0, 64);
    }
    const answer = await request(
      `/api/conversations/${encodeURIComponent(currentId)}/messages`,
      { method: "POST", body: JSON.stringify({ content }) },
    );
    typing.remove();
    addMessage("assistant", answer.content);
    await loadConversations();
    list.querySelectorAll(".conversation-button").forEach((item) => {
      item.classList.toggle("active", item.textContent === title.textContent);
    });
  } catch (error) {
    typing.remove();
    addMessage("assistant", error.message, true);
  } finally {
    sending = false;
    sendButton.disabled = false;
    messageInput.disabled = false;
    messageInput.focus();
  }
});

async function start() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    const data = await request("/api/me");
    document.querySelector("#provider-label").textContent = data.provider;
    showWorkspace();
    await loadConversations(true);
  } catch {
    showLogin();
  }
}

start();
