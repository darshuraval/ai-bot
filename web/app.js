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
const modelMode = document.querySelector("#model-mode");
const modelChoice = document.querySelector("#model-choice");
const manualModelControls = document.querySelector("#manual-model-controls");
const modelSettingsStatus = document.querySelector("#model-settings-status");
const refreshModelsButton = document.querySelector("#refresh-models");
const saveModelButton = document.querySelector("#save-model");
let currentId = null;
let sending = false;
let configuredModel = "";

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

function addMessage(role, content, isError = false, detail = "") {
  welcome.hidden = true;
  const row = document.createElement("div");
  row.className = `message ${role}${isError ? " error" : ""}`;
  const bubble = document.createElement("div");
  bubble.className = "message-bubble";
  if (role === "assistant") {
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = detail ? `ASSISTANT · ${detail}` : "ASSISTANT";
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

function setModelStatus(message, isError = false) {
  modelSettingsStatus.textContent = message;
  modelSettingsStatus.classList.toggle("error", isError);
}

async function loadModels(selectedModel = modelChoice.value) {
  refreshModelsButton.disabled = true;
  setModelStatus("Loading available models…");
  try {
    const data = await request("/api/models");
    modelChoice.replaceChildren();
    for (const model of data.models) {
      const option = document.createElement("option");
      option.value = model;
      option.textContent = model;
      modelChoice.append(option);
    }
    if (selectedModel && data.models.includes(selectedModel)) {
      modelChoice.value = selectedModel;
    }
    setModelStatus(`${data.models.length} models available.`);
  } catch (error) {
    setModelStatus(error.message, true);
  } finally {
    refreshModelsButton.disabled = false;
  }
}

async function loadModelSettings() {
  const settings = await request("/api/settings");
  configuredModel = settings.model || "";
  modelMode.value = settings.mode;
  manualModelControls.hidden = settings.mode !== "manual";
  if (settings.mode === "manual") await loadModels(settings.model);
  document.querySelector("#provider-label").textContent =
    `${settings.provider} · ${settings.mode === "auto" ? "Automatic" : settings.model}`;
}

modelMode.addEventListener("change", () => {
  manualModelControls.hidden = modelMode.value !== "manual";
  if (modelMode.value === "manual" && !modelChoice.options.length) {
    void loadModels(configuredModel);
  }
});

refreshModelsButton.addEventListener("click", () => {
  void loadModels(modelChoice.value || configuredModel);
});

saveModelButton.addEventListener("click", async () => {
  saveModelButton.disabled = true;
  setModelStatus("Saving model preference…");
  try {
    const settings = await request("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        mode: modelMode.value,
        model: modelMode.value === "manual" ? modelChoice.value : "",
      }),
    });
    configuredModel = settings.model;
    document.querySelector("#provider-label").textContent =
      `${document.querySelector("#provider-label").textContent.split(" · ")[0]} · ${
        settings.mode === "auto" ? "Automatic" : settings.model}`;
    setModelStatus(settings.mode === "auto"
      ? "Automatic selection saved. A compatible model will be tried if the default fails."
      : `Using ${settings.model}.`);
  } catch (error) {
    setModelStatus(error.message, true);
  } finally {
    saveModelButton.disabled = false;
  }
});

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
    await loadModelSettings();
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
    addMessage(
      "assistant", answer.content, false,
      `${answer.provider} · ${answer.model}`,
    );
    if (answer.mode === "auto") {
      document.querySelector("#provider-label").textContent =
        `${answer.provider} · Automatic (${answer.model})`;
    }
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
    await loadModelSettings();
    showWorkspace();
    await loadConversations(true);
  } catch {
    showLogin();
  }
}

start();
