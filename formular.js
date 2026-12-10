(() => {
  "use strict";

  const form = document.querySelector("#application-form");
  if (!form) return;

  const csrfInput = document.querySelector("#csrf-token");
  const birthDate = document.querySelector("#birth-date");
  const motivation = document.querySelector("#motivation");
  const motivationCounter = document.querySelector("#motivation-counter");
  const resume = document.querySelector("#resume");
  const submitButton = document.querySelector("#submit-application");
  const submitLabel = submitButton.querySelector("span");
  const status = document.querySelector("#form-status");
  const securityNote = document.querySelector("#form-security-note p");
  const webhookResponse = document.querySelector("#webhook-response");
  const webhookResponseMeta = document.querySelector("#webhook-response-meta");
  const webhookResponseBody = document.querySelector("#webhook-response-body");
  const MAX_PDF_BYTES = 5 * 1024 * 1024;
  const MIN_FILL_TIME_MS = 3000;
  const formStartedAt = Date.now();
  const localHosts = new Set(["127.0.0.1", "localhost", "::1"]);
  const staticPreview = new URLSearchParams(window.location.search).has("static");
  const usesLocalBackend = localHosts.has(window.location.hostname) && !staticPreview;
  const webhookUrl = form.dataset.webhookUrl || "";

  if (usesLocalBackend) {
    form.action = form.dataset.localAction;
    form.removeAttribute("target");
  } else {
    form.action = webhookUrl;
    csrfInput.disabled = true;
    securityNote.textContent = "Auf GitHub Pages prüft der Browser die Eingaben und eine Bot-Falle erschwert automatische Einsendungen. Da statisches Hosting keine serverseitige Prüfung ausführt, dürfen hier nur fiktive Testdaten verwendet werden.";
  }

  birthDate.max = new Date().toISOString().slice(0, 10);

  function showStatus(message, type) {
    status.textContent = message;
    status.className = `form-status is-visible is-${type}`;
  }

  function clearStatus() {
    status.textContent = "";
    status.className = "form-status";
    webhookResponse.hidden = true;
    webhookResponseMeta.textContent = "";
    webhookResponseBody.textContent = "";
  }

  function showWebhookResponse(payload) {
    const response = payload && payload.webhookResponse;
    if (!response) return;
    webhookResponseMeta.textContent = `HTTP ${response.status} · ${response.contentType}`;
    webhookResponseBody.textContent = response.bodyPreview || "(Leere Antwort)";
    webhookResponse.hidden = false;
  }

  function updateCounter() {
    motivationCounter.textContent = `${motivation.value.length} / ${motivation.maxLength}`;
  }

  function validatePdf() {
    const file = resume.files[0];
    resume.setCustomValidity("");
    resume.classList.remove("is-invalid", "is-valid");

    if (!file) return;

    const hasPdfName = file.name.toLowerCase().endsWith(".pdf");
    const hasPdfType = file.type === "application/pdf" || file.type === "";
    if (!hasPdfName || !hasPdfType || file.size > MAX_PDF_BYTES) {
      resume.setCustomValidity("Bitte eine PDF-Datei bis maximal 5 MB auswählen.");
      resume.classList.add("is-invalid");
      return;
    }
    resume.classList.add("is-valid");
  }

  async function requestFormToken() {
    const response = await fetch("/api/application-form-config", {
      headers: { Accept: "application/json" },
      cache: "no-store"
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload.csrfToken) {
      throw new Error(payload.error || "Der sichere Formularzugang konnte nicht vorbereitet werden.");
    }
    csrfInput.value = payload.csrfToken;
  }

  async function refreshTokenSilently() {
    try {
      await requestFormToken();
    } catch (error) {
      showStatus(`${error.message} Bitte den lokalen Server mit „python server.py“ starten.`, "error");
    }
  }

  motivation.addEventListener("input", updateCounter);
  resume.addEventListener("change", validatePdf);

  form.addEventListener("submit", async (event) => {
    event.stopPropagation();
    clearStatus();
    validatePdf();
    form.classList.add("was-validated");

    if (!form.checkValidity()) {
      event.preventDefault();
      const firstInvalid = form.querySelector(":invalid");
      firstInvalid?.focus();
      showStatus("Bitte prüfe die markierten Felder.", "error");
      return;
    }

    if (form.elements.company_website.value.trim()) {
      event.preventDefault();
      showStatus("Die Einsendung wurde als automatisiert erkannt.", "error");
      return;
    }

    if (!usesLocalBackend) {
      if (!/^https:\/\/webhook\.site\/[0-9a-f-]{36}$/i.test(webhookUrl)) {
        event.preventDefault();
        showStatus("Der Webhook für die veröffentlichte Testseite ist noch nicht eingerichtet.", "error");
        return;
      }
      if (Date.now() - formStartedAt < MIN_FILL_TIME_MS) {
        event.preventDefault();
        showStatus("Das Formular wurde ungewöhnlich schnell versendet. Bitte kurz warten und erneut versuchen.", "error");
        return;
      }

      showStatus("Die Testbewerbung wird an Webhook.site gesendet. Die Serverantwort öffnet sich in einem neuen Tab.", "success");
      submitButton.disabled = true;
      submitLabel.textContent = "Wird an Webhook.site gesendet …";
      window.setTimeout(() => {
        submitButton.disabled = false;
        submitLabel.textContent = "Bewerbung senden";
      }, 1500);
      return;
    }

    event.preventDefault();

    if (!csrfInput.value) {
      showStatus("Der Sicherheits-Token fehlt. Bitte kurz warten und erneut versuchen.", "error");
      await refreshTokenSilently();
      return;
    }

    submitButton.disabled = true;
    submitLabel.textContent = "Wird sicher geprüft …";

    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { Accept: "application/json" }
      });
      const payload = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(payload.error || "Die Bewerbung konnte nicht übermittelt werden.");
      }

      showStatus(payload.message, "success");
      showWebhookResponse(payload);
      form.reset();
      form.classList.remove("was-validated");
      resume.classList.remove("is-valid", "is-invalid");
      updateCounter();
      await requestFormToken();
    } catch (error) {
      showStatus(error.message, "error");
      await refreshTokenSilently();
    } finally {
      submitButton.disabled = false;
      submitLabel.textContent = "Bewerbung senden";
    }
  });

  updateCounter();
  if (usesLocalBackend) {
    refreshTokenSilently();
  } else if (!webhookUrl) {
    showStatus("Der Webhook für die veröffentlichte Testseite ist noch nicht eingerichtet.", "error");
  }
})();
