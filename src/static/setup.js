// Setup pages: model loading (step 1) and the table picker (step 3).

// --- Step 1: fetch the model list for the entered key -----------------------

const providerSelect = document.getElementById("provider");
const keyInput = document.getElementById("api_key");
const loadButton = document.getElementById("load-models");
const modelSelect = document.getElementById("model");
const continueButton = document.getElementById("continue");
const keyStatus = document.getElementById("key-status");

if (providerSelect && loadButton) {
  const syncHint = () => {
    const opt = providerSelect.selectedOptions[0];
    if (opt) keyInput.placeholder = opt.dataset.hint || "";
  };
  providerSelect.addEventListener("change", () => {
    syncHint();
    modelSelect.replaceChildren(new Option("Load models first", ""));
    modelSelect.disabled = true;
    continueButton.disabled = true;
    keyStatus.textContent = "";
  });
  syncHint();

  loadButton.addEventListener("click", async () => {
    const key = keyInput.value.trim();
    if (!key) {
      keyStatus.textContent = "Enter your API key first.";
      return;
    }
    loadButton.disabled = true;
    keyStatus.textContent = "Checking key…";

    const body = new FormData();
    body.append("provider", providerSelect.value);
    body.append("api_key", key);

    try {
      const res = await fetch("/api/models", { method: "POST", body });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not load models.");

      modelSelect.replaceChildren();
      for (const m of data.models) {
        const opt = document.createElement("option");
        opt.value = m.id;
        opt.textContent = m.recommended ? `${m.label}  ★` : m.label;
        modelSelect.append(opt);
      }
      modelSelect.disabled = false;
      continueButton.disabled = false;
      keyStatus.textContent = `Key works — ${data.models.length} models available.`;
    } catch (err) {
      keyStatus.textContent = err.message;
      modelSelect.disabled = true;
      continueButton.disabled = true;
    } finally {
      loadButton.disabled = false;
    }
  });

  // Submitting runs the guard probes server-side; that takes a moment.
  document.getElementById("ai-form")?.addEventListener("submit", () => {
    continueButton.disabled = true;
    continueButton.textContent = "Checking the security filter…";
  });
}

// --- Step 3: table picker ---------------------------------------------------

const tableList = document.querySelector(".tables");

if (tableList) {
  const boxes = () => [...tableList.querySelectorAll('input[type="checkbox"]')];

  document.querySelectorAll("[data-select]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const value = btn.dataset.select === "all";
      boxes().forEach((box) => {
        if (!box.closest("li").hidden) box.checked = value;
      });
    });
  });

  document.getElementById("filter")?.addEventListener("input", (event) => {
    const needle = event.target.value.trim().toLowerCase();
    tableList.querySelectorAll("li").forEach((li) => {
      li.hidden = needle !== "" && !li.dataset.name.toLowerCase().includes(needle);
    });
  });
}

