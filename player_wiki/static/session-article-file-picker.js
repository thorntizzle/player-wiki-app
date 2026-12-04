(() => {
  const updateFileFieldName = (field) => {
    const input = field.querySelector("[data-session-file-input]");
    const fileName = field.querySelector("[data-session-file-name]");
    if (!input || !fileName) {
      return;
    }
    const selectedFile = input.files && input.files.length ? input.files[0] : null;
    fileName.textContent = selectedFile ? selectedFile.name : "No file selected.";
  };

  const initializeFileField = (field) => {
    if (field.dataset.sessionFileInitialized === "1") {
      updateFileFieldName(field);
      return;
    }

    const input = field.querySelector("[data-session-file-input]");
    const dropzone = field.querySelector("[data-session-file-dropzone]");
    if (!input || !dropzone) {
      return;
    }

    const clearDragging = () => {
      dropzone.classList.remove("is-dragging");
    };

    dropzone.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") {
        return;
      }
      event.preventDefault();
      input.click();
    });
    dropzone.addEventListener("dragenter", (event) => {
      event.preventDefault();
      dropzone.classList.add("is-dragging");
    });
    dropzone.addEventListener("dragover", (event) => {
      event.preventDefault();
      dropzone.classList.add("is-dragging");
    });
    dropzone.addEventListener("dragleave", (event) => {
      if (dropzone.contains(event.relatedTarget)) {
        return;
      }
      clearDragging();
    });
    dropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      clearDragging();
      const droppedFiles = event.dataTransfer && event.dataTransfer.files;
      if (!droppedFiles || !droppedFiles.length) {
        return;
      }
      const transfer = new DataTransfer();
      transfer.items.add(droppedFiles[0]);
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });

    input.addEventListener("change", () => updateFileFieldName(field));
    field.dataset.sessionFileInitialized = "1";
    updateFileFieldName(field);
  };

  const initialize = (root) => {
    const fileFields = Array.from(root.querySelectorAll(".session-file-field"));
    for (const field of fileFields) {
      initializeFileField(field);
    }
  };

  window.__playerWikiSessionArticleFilePicker = { initialize };
})();
