(function () {
  "use strict";

  var CHAT_URL = "/api/ai/chat";
  var GREETING =
    "Hi! I'm your portal guide. I can help you find your way around the " +
    "scholarship portal, understand the six programs and their " +
    "requirements, and explain what each application status means.\n\n" +
    "Try: \"How do I apply?\", \"What does Eligible mean?\", or " +
    "\"Which scholarship fits me?\"";

  function createWidget() {
    var launcher = document.createElement("button");
    launcher.type = "button";
    launcher.className = "ai-guide-launcher";
    launcher.id = "aiGuideToggle";
    launcher.setAttribute("aria-expanded", "false");
    launcher.setAttribute("aria-controls", "aiGuidePanel");
    launcher.innerHTML =
      '<span aria-hidden="true">\u2726</span><span>Portal Guide</span>';

    var panel = document.createElement("section");
    panel.className = "ai-guide-panel";
    panel.id = "aiGuidePanel";
    panel.hidden = true;
    panel.setAttribute("aria-label", "Portal guide");
    panel.innerHTML = [
      '<div class="ai-guide-header">',
      "<strong>Portal Guide</strong>",
      '<button type="button" id="aiGuideClear">Clear</button>',
      '<button type="button" id="aiGuideClose" ',
      'aria-label="Close portal guide">\u2715</button>',
      "</div>",
      '<div class="ai-guide-messages" id="aiGuideMessages" ',
      'aria-live="polite"></div>',
      '<div class="ai-guide-attachment" id="aiGuideAttachment" hidden>',
      '<img id="aiGuideAttachmentImage" alt="Pasted image preview">',
      '<div class="ai-guide-attachment-info">',
      '<span id="aiGuideAttachmentName"></span>',
      '<button type="button" id="aiGuideAttachmentRemove" ',
      'aria-label="Remove pasted image">\u2715</button>',
      "</div>",
      "</div>",
      '<form class="ai-guide-form" id="aiGuideForm">',
      '<textarea id="aiGuideInput" rows="2" maxlength="2000" ',
      'placeholder="Ask how to apply, or paste a screenshot..." ',
      'aria-label="Message to the portal guide"></textarea>',
      '<button type="submit" id="aiGuideSend" disabled>Send</button>',
      "</form>",
      '<p class="ai-guide-hint">This guide explains the portal only. ',
      "Paste an image (Ctrl+V) to ask about a screenshot. ",
      "It cannot view or change your records or create files.</p>"
    ].join("");

    document.body.appendChild(panel);
    document.body.appendChild(launcher);

    return { launcher: launcher, panel: panel };
  }

  function init() {
    if (document.getElementById("aiGuidePanel")) return;

    var widget = createWidget();
    var launcher = widget.launcher;
    var panel = widget.panel;
    var messages = document.getElementById("aiGuideMessages");
    var form = document.getElementById("aiGuideForm");
    var input = document.getElementById("aiGuideInput");
    var sendButton = document.getElementById("aiGuideSend");
    var attachmentBox = document.getElementById("aiGuideAttachment");
    var attachmentImage = document.getElementById("aiGuideAttachmentImage");
    var attachmentName = document.getElementById("aiGuideAttachmentName");
    var removeButton = document.getElementById("aiGuideAttachmentRemove");
    var attachment = null;
    var history = [];
    var busy = false;
    var greeted = false;

    var MAX_IMAGE_BYTES = 4 * 1024 * 1024;
    var IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
    var IMAGE_PROMPT =
      "Please look at this image and tell me what it shows and how it " +
      "relates to the scholarship portal.";

    function addMessage(role, text, imageUrl) {
      var bubble = document.createElement("div");
      bubble.className = "ai-guide-message ai-guide-message-" + role;

      if (imageUrl) {
        var preview = document.createElement("img");
        preview.className = "ai-guide-message-media";
        preview.src = imageUrl;
        preview.alt = "Pasted image";
        bubble.appendChild(preview);
      }

      if (text) bubble.appendChild(document.createTextNode(text));

      messages.appendChild(bubble);
      messages.scrollTop = messages.scrollHeight;
      return bubble;
    }

    function updateSendState() {
      sendButton.disabled =
        busy || (!attachment && !input.value.trim());
    }

    function clearAttachment() {
      attachment = null;
      attachmentBox.hidden = true;
      attachmentImage.removeAttribute("src");
      attachmentName.textContent = "";
      updateSendState();
    }

    function showAttachmentError(text) {
      addMessage("assistant", text).classList.add(
        "ai-guide-message-error"
      );
    }

    function readAsDataUrl(file) {
      return new Promise(function (resolve, reject) {
        var reader = new FileReader();

        reader.onload = function () {
          resolve(String(reader.result || ""));
        };

        reader.onerror = function () {
          reject(new Error("The image could not be read."));
        };

        reader.readAsDataURL(file);
      });
    }

    async function attachImage(file) {
      if (!file) return;

      if (IMAGE_TYPES.indexOf(file.type) === -1) {
        showAttachmentError("Attach a PNG, JPEG, or WebP image.");
        return;
      }

      if (file.size > MAX_IMAGE_BYTES) {
        showAttachmentError(
          "That image is larger than 4 MB. Paste a smaller one."
        );
        return;
      }

      var dataUrl;

      try {
        dataUrl = await readAsDataUrl(file);
      } catch (error) {
        showAttachmentError(error.message);
        return;
      }

      var comma = dataUrl.indexOf(",");

      if (comma === -1) {
        showAttachmentError("The image could not be read.");
        return;
      }

      attachment = {
        mimeType: file.type,
        data: dataUrl.slice(comma + 1),
        url: dataUrl
      };

      attachmentImage.src = dataUrl;
      attachmentName.textContent = file.name || "Pasted image";
      attachmentBox.hidden = false;
      updateSendState();
    }

    function greet() {
      if (greeted) return;
      greeted = true;
      addMessage("assistant", GREETING);
    }

    function setOpen(open) {
      panel.hidden = !open;
      launcher.setAttribute("aria-expanded", String(open));

      if (open) {
        greet();
        input.focus();
      }
    }

    async function handleSubmit(event) {
      event.preventDefault();

      var text = input.value.trim();
      if (busy || (!text && !attachment)) return;

      var pending = attachment;
      var outgoing = text || IMAGE_PROMPT;

      busy = true;
      updateSendState();

      addMessage("user", outgoing, pending ? pending.url : "");
      input.value = "";
      clearAttachment();

      var entry = { role: "user", content: outgoing };

      if (pending) {
        entry.image = {
          mimeType: pending.mimeType,
          data: pending.data
        };
      }

      history.push(entry);

      var thinking = addMessage("assistant", "Thinking...");
      thinking.classList.add("ai-guide-thinking");

      try {
        var response = await fetch(CHAT_URL, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json"
          },
          body: JSON.stringify({ messages: history })
        });

        var result = await response.json().catch(function () {
          return {};
        });

        thinking.remove();

        if (!response.ok) {
          throw new Error(
            result.error || "Request failed (HTTP " + response.status + ")."
          );
        }

        var reply = result.reply || "(No response.)";
        addMessage("assistant", reply);
        history.push({ role: "assistant", content: reply });

        /* Earlier images are summarized by the replies; reuse text only. */
        history.forEach(function (message) {
          delete message.image;
        });
      } catch (error) {
        thinking.remove();

        /* Keep the history valid: drop the message that failed. */
        history.pop();

        addMessage("assistant", error.message).classList.add(
          "ai-guide-message-error"
        );
      } finally {
        busy = false;
        updateSendState();
        input.focus();
      }
    }

    launcher.addEventListener("click", function () {
      setOpen(panel.hidden);
    });

    document
      .getElementById("aiGuideClose")
      .addEventListener("click", function () {
        setOpen(false);
        launcher.focus();
      });

    document
      .getElementById("aiGuideClear")
      .addEventListener("click", function () {
        history = [];
        messages.innerHTML = "";
        greeted = false;
        clearAttachment();
        greet();
      });

    form.addEventListener("submit", handleSubmit);

    input.addEventListener("input", updateSendState);

    input.addEventListener("paste", function (event) {
      var items = event.clipboardData
        ? event.clipboardData.items
        : [];

      for (var index = 0; index < items.length; index += 1) {
        if (
          items[index].kind === "file" &&
          items[index].type.indexOf("image/") === 0
        ) {
          event.preventDefault();
          attachImage(items[index].getAsFile());
          return;
        }
      }
    });

    removeButton.addEventListener("click", function () {
      clearAttachment();
      input.focus();
    });

    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        form.requestSubmit();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (!panel.hidden && event.key === "Escape") {
        setOpen(false);
        launcher.focus();
      }
    });

    updateSendState();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
