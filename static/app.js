const chatHistory = document.getElementById("chatHistory");
const promptForm = document.getElementById("promptForm");
const promptInput = document.getElementById("promptInput");
const sendButton = document.getElementById("sendButton");
const modelSelect = document.getElementById("modelSelect");
const chatModeSelect = document.getElementById("chatModeSelect");
const composerHint = document.getElementById("composerHint");
const clusterStatus = document.getElementById("clusterStatus");
const clearChat = document.getElementById("clearChat");
let conversationHistory = [];

const welcomeHtml = `
  <article class="message assistant-message">
    <div class="avatar assistant-avatar" aria-hidden="true">AI</div>
    <div class="message-body">
      <div class="message-meta">DevOps Agent</div>
      <div class="message-content">
        <p>Hello. I can inspect pods, deployments, services, routes, events, and namespaces.</p>
        <p>Tell me what you want to check and include a namespace when needed.</p>
      </div>
    </div>
  </article>
`;

function addTimestamp(meta, timestamp = new Date()) {
  const time = document.createElement("time");
  time.className = "message-timestamp";
  time.dateTime = timestamp.toISOString();
  time.title = timestamp.toLocaleString();
  time.textContent = timestamp.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  meta.appendChild(time);
}

function timestampWelcomeMessage() {
  const meta = chatHistory.querySelector(".message-meta");
  if (meta && !meta.querySelector(".message-timestamp")) {
    addTimestamp(meta);
  }
}

function setStatus(state, text) {
  clusterStatus.className = `status-pill ${state}`;
  clusterStatus.innerHTML = `<span class="status-dot"></span>${text}`;
}

async function checkHealth() {
  try {
    const response = await fetch("/health");
    if (!response.ok) throw new Error("Health check failed");
    setStatus("online", "Connected");
  } catch {
    setStatus("offline", "Disconnected");
  }
}

async function loadModels() {
  try {
    const response = await fetch("/models");
    if (!response.ok) throw new Error("Model list unavailable");
    const data = await response.json();
    if (!Array.isArray(data.models)) return;
    const supportedModels = data.models.filter((model) =>
      /(?:^|\/)qwen3-4b$/i.test(model) || /(?:^|\/)qwen\/qwen3-4b$/i.test(model),
    );
    if (supportedModels.length === 0) return;

    modelSelect.replaceChildren();
    supportedModels.forEach((model) => {
      const option = document.createElement("option");
      option.value = model;
      option.textContent = "Qwen3-4B";
      modelSelect.appendChild(option);
    });
    modelSelect.value = supportedModels.find(
      (model) => model.toLowerCase() === "qwen3-4b",
    ) || supportedModels[0];
  } catch {
    // Keep the default model when model discovery is unavailable.
  }
}

function appendUserMessage(text) {
  const article = document.createElement("article");
  article.className = "message user-message";

  const avatar = document.createElement("div");
  avatar.className = "avatar user-avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.textContent = "YOU";

  const body = document.createElement("div");
  body.className = "message-body";

  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = "You";
  addTimestamp(meta);

  const content = document.createElement("div");
  content.className = "message-content";
  content.textContent = text;

  body.append(meta, content);
  article.append(avatar, body);
  chatHistory.appendChild(article);
  chatHistory.scrollTop = chatHistory.scrollHeight;
}

function appendAssistantLoading() {
  const article = document.createElement("article");
  article.className = "message assistant-message";
  article.id = "loadingMessage";

  const avatar = document.createElement("div");
  avatar.className = "avatar assistant-avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.textContent = "AI";

  const body = document.createElement("div");
  body.className = "message-body";

  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = "DevOps Agent";

  const content = document.createElement("div");
  content.className = "message-content";
  content.innerHTML = '<span class="loading-dots" aria-label="Thinking"><span></span><span></span><span></span></span>';

  body.append(meta, content);
  article.append(avatar, body);
  chatHistory.appendChild(article);
  chatHistory.scrollTop = chatHistory.scrollHeight;

  return article;
}

function replaceLoadingMessage(text, commands = []) {
  const article = document.getElementById("loadingMessage");
  if (!article) return;
  article.removeAttribute("id");

  const meta = article.querySelector(".message-meta");
  addTimestamp(meta);

  const content = article.querySelector(".message-content");
  content.textContent = text;

  const copyButton = document.createElement("button");
  copyButton.type = "button";
  copyButton.className = "copy-button";
  copyButton.textContent = "Copy";
  copyButton.addEventListener("click", async () => {
    await navigator.clipboard.writeText(text);
    copyButton.textContent = "Copied";
    window.setTimeout(() => {
      copyButton.textContent = "Copy";
    }, 1200);
  });
  content.prepend(copyButton);

  commands.forEach(({ command, response }) => {
    const details = document.createElement("details");
    details.className = "command-details";

    const summary = document.createElement("summary");
    summary.textContent = `Executed: ${command}`;

    const output = document.createElement("pre");
    output.className = "command-output";
    output.textContent = response || "(No output)";

    details.append(summary, output);
    article.querySelector(".message-body").appendChild(details);
  });

  const askButton = document.createElement("button");
  askButton.type = "button";
  askButton.className = "ask-followup-button";
  askButton.textContent = "Ask about this response";
  askButton.addEventListener("click", () => {
    if (!sendButton.disabled) {
      chatModeSelect.value = "chat";
      updateComposerHint();
      sendPrompt("Can you explain this response in more detail?", text);
    }
  });
  article.querySelector(".message-body").appendChild(askButton);

  chatHistory.scrollTop = chatHistory.scrollHeight;
}

function updateComposerHint() {
  const chatOnly = chatModeSelect.value === "chat";
  composerHint.textContent = chatOnly
    ? "Chat-only mode uses conversation history and never runs cluster tools."
    : "DevOps mode can inspect resources and perform explicitly requested restarts.";
  promptInput.placeholder = chatOnly
    ? "Ask about this conversation..."
    : "Ask about pods, deployments, services...";
}

async function sendPrompt(prompt, contextResponse = null) {
  if (sendButton.disabled) return;
  const chatOnly = chatModeSelect.value === "chat";
  appendUserMessage(prompt);
  sendButton.disabled = true;
  promptInput.disabled = true;
  appendAssistantLoading();

  try {
    const response = await fetch(chatOnly ? "/chat" : "/devops", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        model: modelSelect.value,
        history: conversationHistory.slice(-12),
        context_response: contextResponse,
      }),
    });

    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || (chatOnly ? "The chat request failed" : "The DevOps request failed"));
    }
    const answer = data.response || "No response returned.";
    const commands = data.commands || [];
    replaceLoadingMessage(answer, commands);
    const commandContext = commands
      .map(({ command, response: output }) => `Executed: ${command}\nOutput:\n${output}`)
      .join("\n\n");
    conversationHistory.push(
      { role: "user", content: prompt },
      {
        role: "assistant",
        content: [answer, commandContext].filter(Boolean).join("\n\n").slice(0, 8000),
      },
    );
    conversationHistory = conversationHistory.slice(-12);
  } catch (error) {
    replaceLoadingMessage(`Error: ${error.message}`);
  } finally {
    sendButton.disabled = false;
    promptInput.disabled = false;
    promptInput.focus();
  }
}

promptForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const prompt = promptInput.value.trim();
  if (!prompt || sendButton.disabled) return;
  promptInput.value = "";
  promptInput.style.height = "auto";
  sendPrompt(prompt);
});

promptInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    promptForm.requestSubmit();
  }
});

promptInput.addEventListener("input", () => {
  promptInput.style.height = "auto";
  promptInput.style.height = `${Math.min(promptInput.scrollHeight, 160)}px`;
});

clearChat.addEventListener("click", () => {
  chatHistory.innerHTML = welcomeHtml;
  timestampWelcomeMessage();
  conversationHistory = [];
  chatModeSelect.value = "devops";
  updateComposerHint();
  promptInput.value = "";
  promptInput.focus();
});

chatModeSelect.addEventListener("change", updateComposerHint);

document.querySelectorAll(".prompt-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    promptInput.value = chip.dataset.prompt || "";
    promptInput.dispatchEvent(new Event("input"));
    promptInput.focus();
  });
});

timestampWelcomeMessage();
updateComposerHint();
checkHealth();
loadModels();
