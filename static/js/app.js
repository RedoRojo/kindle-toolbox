/**
 * Kindle Toolbox — Interactive Frontend
 * Web Article to EPUB & Versatile PDF to EPUB conversion with live cover preview
 * and searchable hierarchical Table of Contents explorer.
 */

// Web extraction state
let currentExtractId = null;
let currentSourceUrl = "";
let currentHtmlBody = "";
let webCustomCoverId = null;
let webHasPrimaryCover = false;
let webPreviewObjectUrl = null;
let webPreviewTimer = null;

// PDF analysis state
let currentPdfId = null;
let currentPdfChapters = [];
let selectedUploadedPdf = null;
let localPdfFiles = [];
let pdfCustomCoverId = null;
let pdfHasPrimaryCover = false;
let pdfPreviewObjectUrl = null;
let pdfPreviewTimer = null;

const SAFE_HTML_TAGS = new Set([
  "article", "section", "div", "p", "br", "hr",
  "h1", "h2", "h3", "h4", "h5", "h6",
  "blockquote", "pre", "code", "sup", "sub", "span",
  "b", "strong", "i", "em", "u", "s",
  "ul", "ol", "li",
  "a", "img", "figure", "figcaption",
  "table", "thead", "tbody", "tr", "th", "td",
]);

const SAFE_HTML_ATTRS = new Set(["class", "href", "src", "alt", "title"]);

function isSafeUrlValue(attrName, value) {
  const trimmed = (value || "").trim();
  if (!trimmed) return false;
  if (attrName === "href") {
    if (trimmed.startsWith("#")) return true;
    return /^(https?:|mailto:)/i.test(trimmed);
  }
  if (attrName === "src") {
    return /^(images\/|https?:|data:image\/(?:png|jpeg|jpg|gif);base64,)/i.test(trimmed);
  }
  return true;
}

function sanitizeNodeTree(sourceRoot, doc) {
  const fragment = doc.createDocumentFragment();

  function cloneSafe(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      return doc.createTextNode(node.nodeValue || "");
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
      return null;
    }

    const tag = node.tagName.toLowerCase();
    if (!SAFE_HTML_TAGS.has(tag)) {
      if (["script", "style", "iframe", "object", "embed", "noscript", "svg"].includes(tag)) {
        return null;
      }
      const fallbackFrag = doc.createDocumentFragment();
      for (const child of node.childNodes) {
        const cleanChild = cloneSafe(child);
        if (cleanChild) fallbackFrag.appendChild(cleanChild);
      }
      return fallbackFrag;
    }

    const cleanEl = doc.createElement(tag);
    for (const attr of node.attributes) {
      const name = attr.name.toLowerCase();
      if (SAFE_HTML_ATTRS.has(name) && isSafeUrlValue(name, attr.value)) {
        cleanEl.setAttribute(name, attr.value);
      }
    }
    if (tag === "a") {
      cleanEl.setAttribute("rel", "noopener noreferrer");
      cleanEl.setAttribute("target", "_blank");
    }
    for (const child of node.childNodes) {
      const cleanChild = cloneSafe(child);
      if (cleanChild) cleanEl.appendChild(cleanChild);
    }
    return cleanEl;
  }

  for (const child of sourceRoot.childNodes) {
    const cleanChild = cloneSafe(child);
    if (cleanChild) fragment.appendChild(cleanChild);
  }
  return fragment;
}

function safeRenderHtmlPreview(container, rawHtml) {
  const html = rawHtml || "<p>No content available.</p>";
  if ("setHTML" in Element.prototype) {
    container.setHTML(html, {
      sanitizer: {
        elements: Array.from(SAFE_HTML_TAGS),
        attributes: Array.from(SAFE_HTML_ATTRS),
      },
    });
    return;
  }
  const parsed = new DOMParser().parseFromString(html, "text/html");
  const cleanFragment = sanitizeNodeTree(parsed.body, document);
  container.replaceChildren(cleanFragment);
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 Bytes";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB"];
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1);
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`;
}

function pluralize(count, singular, plural) {
  return `${count} ${count === 1 ? singular : plural || `${singular}s`}`;
}

function announceStatus(message) {
  const sr = document.getElementById("srStatus");
  if (sr) sr.textContent = message;
}

function setStatusBox(elementId, message, isError = false) {
  const box = document.getElementById(elementId);
  if (!box) return;
  if (!message) {
    box.hidden = true;
    box.textContent = "";
    box.className = "status-box";
    return;
  }
  box.textContent = message;
  box.className = isError ? "status-box error" : "status-box";
  box.hidden = false;
}

// ==========================================
// ACCESSIBLE TABS (Roving tabindex + URL sync)
// ==========================================

function switchTab(tabId, { updateUrl = true, focusTab = false } = {}) {
  const tabs = [
    { id: "web", btn: document.getElementById("tabBtnWeb"), panel: document.getElementById("panelWeb") },
    { id: "pdf", btn: document.getElementById("tabBtnPdf"), panel: document.getElementById("panelPdf") },
  ];

  tabs.forEach(({ id, btn, panel }) => {
    const selected = id === tabId;
    btn.setAttribute("aria-selected", String(selected));
    btn.tabIndex = selected ? 0 : -1;
    panel.hidden = !selected;
    if (selected && focusTab) {
      btn.focus();
    }
  });

  if (tabId === "pdf") {
    fetchLocalPdfs();
  }

  if (updateUrl) {
    const url = new URL(window.location.href);
    url.searchParams.set("tab", tabId);
    window.history.replaceState({}, "", url.toString());
  }
}

function initTabsKeyboard() {
  const tablist = document.querySelector('[role="tablist"]');
  if (!tablist) return;
  const tabButtons = Array.from(tablist.querySelectorAll('[role="tab"]'));

  tablist.addEventListener("keydown", (event) => {
    const currentIndex = tabButtons.indexOf(document.activeElement);
    if (currentIndex === -1) return;

    let nextIndex = null;
    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % tabButtons.length;
    else if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + tabButtons.length) % tabButtons.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = tabButtons.length - 1;

    if (nextIndex !== null) {
      event.preventDefault();
      switchTab(tabButtons[nextIndex].dataset.tab, { focusTab: true });
    }
  });
}

// ==========================================
// LIVE COVER PREVIEW & CUSTOM COVER UPLOAD
// ==========================================

function updateCoverHint(mode) {
  if (mode === "web") {
    const hint = document.getElementById("webCoverHint");
    const style = document.getElementById("webCoverStyle").value;
    if (webCustomCoverId) {
      hint.textContent = "Using your uploaded custom cover image.";
    } else if (style === "auto" && webHasPrimaryCover) {
      hint.textContent = "Primary article image detected and framed for E-Ink.";
    } else if (style === "auto") {
      hint.textContent = "No primary article image found; using deterministic editorial cover art.";
    } else {
      hint.textContent = "Using deterministic editorial artwork (zero AI, E-Ink optimized).";
    }
  } else {
    const hint = document.getElementById("pdfCoverHint");
    const style = document.getElementById("pdfCoverStyle").value;
    if (pdfCustomCoverId) {
      hint.textContent = "Using your uploaded custom cover image.";
    } else if (style === "auto" && pdfHasPrimaryCover) {
      hint.textContent = "Graphic cover page detected on PDF page 1 and preserved as EPUB cover.";
    } else if (style === "auto") {
      hint.textContent = "No graphic cover page in PDF; using deterministic editorial cover art.";
    } else {
      hint.textContent = "Using deterministic editorial artwork (zero AI, E-Ink optimized).";
    }
  }
}

async function refreshCoverPreview(mode) {
  updateCoverHint(mode);

  const isWeb = mode === "web";
  const enabled = document.getElementById(isWeb ? "generateCover" : "pdfGenerateCover").checked;
  const configEl = document.getElementById(isWeb ? "webCoverConfig" : "pdfCoverConfig");
  configEl.hidden = !enabled;
  if (!enabled) return;

  const payload = isWeb
    ? {
        title: document.getElementById("metaTitle").value.trim() || "Web Article",
        author: document.getElementById("metaAuthor").value.trim(),
        sitename: document.getElementById("metaSitename").value.trim(),
        cover_style: document.getElementById("webCoverStyle").value,
        extract_id: currentExtractId,
        cover_id: webCustomCoverId,
        cover_is_full: document.getElementById("webCoverFull").checked,
      }
    : {
        title: document.getElementById("pdfMetaTitle").value.trim() || "Digital Book",
        author: document.getElementById("pdfMetaAuthor").value.trim(),
        sitename: "Kindle Toolbox",
        cover_style: document.getElementById("pdfCoverStyle").value,
        pdf_id: currentPdfId,
        cover_id: pdfCustomCoverId,
        cover_is_full: document.getElementById("pdfCoverFull").checked,
      };

  try {
    const res = await fetch("/api/cover/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const imgEl = document.getElementById(isWeb ? "webCoverPreviewImg" : "pdfCoverPreviewImg");

    if (isWeb) {
      if (webPreviewObjectUrl) URL.revokeObjectURL(webPreviewObjectUrl);
      webPreviewObjectUrl = url;
    } else {
      if (pdfPreviewObjectUrl) URL.revokeObjectURL(pdfPreviewObjectUrl);
      pdfPreviewObjectUrl = url;
    }
    imgEl.src = url;
  } catch (err) {
    console.warn("Unable to render cover preview:", err);
  }
}

function scheduleCoverPreview(mode) {
  if (mode === "web") {
    clearTimeout(webPreviewTimer);
    webPreviewTimer = setTimeout(() => refreshCoverPreview("web"), 250);
  } else {
    clearTimeout(pdfPreviewTimer);
    pdfPreviewTimer = setTimeout(() => refreshCoverPreview("pdf"), 250);
  }
}

async function handleCoverUpload(mode) {
  const isWeb = mode === "web";
  const fileInput = document.getElementById(isWeb ? "webCoverFile" : "pdfCoverFile");
  const file = fileInput.files[0];
  if (!file) return;

  const formData = new FormData();
  formData.append("file", file);

  try {
    const res = await fetch("/api/cover/upload", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Invalid cover image. Choose a PNG, JPEG, or WebP file.");
    }
    if (isWeb) {
      webCustomCoverId = data.cover_id;
      document.getElementById("btnClearWebCover").hidden = false;
      document.getElementById("webCoverFullWrap").hidden = false;
    } else {
      pdfCustomCoverId = data.cover_id;
      document.getElementById("btnClearPdfCover").hidden = false;
      document.getElementById("pdfCoverFullWrap").hidden = false;
    }
    refreshCoverPreview(mode);
  } catch (err) {
    setStatusBox(isWeb ? "webGenerateStatusMessage" : "pdfGenerateStatusMessage", err.message, true);
    fileInput.value = "";
  }
}

function clearCustomCover(mode) {
  if (mode === "web") {
    webCustomCoverId = null;
    document.getElementById("webCoverFile").value = "";
    document.getElementById("btnClearWebCover").hidden = true;
    document.getElementById("webCoverFullWrap").hidden = true;
    document.getElementById("webCoverFull").checked = false;
  } else {
    pdfCustomCoverId = null;
    document.getElementById("pdfCoverFile").value = "";
    document.getElementById("btnClearPdfCover").hidden = true;
    document.getElementById("pdfCoverFullWrap").hidden = true;
    document.getElementById("pdfCoverFull").checked = false;
  }
  refreshCoverPreview(mode);
}

// ==========================================
// SECTION 1: WEB ARTICLE TO EPUB
// ==========================================

async function handleExtract(event) {
  event.preventDefault();
  setStatusBox("statusMessage", "");
  setStatusBox("webGenerateStatusMessage", "");

  const urlInput = document.getElementById("articleUrl");
  const includeImages = document.getElementById("includeImages").checked;
  const btnExtract = document.getElementById("btnExtract");
  const spinner = document.getElementById("extractSpinner");
  const btnText = btnExtract.querySelector(".btn-text");

  const url = urlInput.value.trim();
  if (!url) return;

  btnExtract.disabled = true;
  spinner.hidden = false;
  btnText.textContent = "Extracting…";

  const previewCard = document.getElementById("previewCard");
  const downloadResult = document.getElementById("downloadResult");
  downloadResult.hidden = true;

  try {
    const res = await fetch("/api/extract", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, include_images: includeImages }),
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Could not extract article. Check the URL and try again.");
    }

    currentExtractId = data.extract_id;
    currentSourceUrl = data.url;
    currentHtmlBody = data.html_body;
    webHasPrimaryCover = Boolean(data.has_cover_image);

    document.getElementById("metaTitle").value = data.title || "";
    document.getElementById("metaAuthor").value = data.author || "";
    document.getElementById("metaDate").value = data.date || "";
    document.getElementById("metaSitename").value = data.sitename || "";

    document.getElementById("imagesBadge").textContent = pluralize(data.images_count || 0, "image");
    safeRenderHtmlPreview(document.getElementById("einkContent"), data.html_body);

    previewCard.hidden = false;
    refreshCoverPreview("web");
    announceStatus(`Extracted article: ${data.title || "Untitled"}`);
    previewCard.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    setStatusBox("statusMessage", err.message || "Unable to connect to the local server. Check that Kindle Toolbox is running.", true);
  } finally {
    btnExtract.disabled = false;
    spinner.hidden = true;
    btnText.textContent = "Extract Article";
  }
}

async function handleGenerate() {
  setStatusBox("webGenerateStatusMessage", "");
  const btnGenerate = document.getElementById("btnGenerate");
  const spinner = document.getElementById("generateSpinner");
  const btnText = btnGenerate.querySelector(".btn-text");

  const titleInput = document.getElementById("metaTitle");
  const title = titleInput.value.trim();
  const author = document.getElementById("metaAuthor").value.trim();
  const date = document.getElementById("metaDate").value.trim();
  const sitename = document.getElementById("metaSitename").value.trim();
  const paragraphStyle = document.querySelector('input[name="paragraphStyle"]:checked').value;
  const generateCover = document.getElementById("generateCover").checked;

  if (!title) {
    setStatusBox("webGenerateStatusMessage", "Enter a title before generating the EPUB.", true);
    titleInput.focus();
    return;
  }

  btnGenerate.disabled = true;
  spinner.hidden = false;
  btnText.textContent = "Generating EPUB…";

  const downloadResult = document.getElementById("downloadResult");
  downloadResult.hidden = true;

  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        extract_id: currentExtractId,
        url: currentSourceUrl,
        title,
        author,
        date,
        sitename,
        html_body: currentHtmlBody,
        paragraph_style: paragraphStyle,
        generate_cover: generateCover,
        cover_style: document.getElementById("webCoverStyle").value,
        cover_id: webCustomCoverId,
        cover_is_full: document.getElementById("webCoverFull").checked,
      }),
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Could not compile EPUB. Try extracting the article again.");
    }

    document.getElementById("downloadFileName").textContent = data.filename;
    document.getElementById("downloadFileSize").textContent = formatBytes(data.filesize);
    document.getElementById("downloadBtnLink").href = data.download_url;
    downloadResult.hidden = false;

    const autoLink = document.createElement("a");
    autoLink.href = data.download_url;
    autoLink.download = data.filename;
    document.body.appendChild(autoLink);
    autoLink.click();
    document.body.removeChild(autoLink);

    announceStatus(`EPUB ready: ${data.filename}`);
    downloadResult.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    setStatusBox("webGenerateStatusMessage", err.message || "Could not generate the EPUB file.", true);
  } finally {
    btnGenerate.disabled = false;
    spinner.hidden = true;
    btnText.textContent = "Generate & Download EPUB";
  }
}

// ==========================================
// SECTION 2: PDF TO EPUB (DROPZONE + LOCAL PICKER)
// ==========================================

function updateSelectedPdfBar() {
  const bar = document.getElementById("selectedPdfBar");
  const nameEl = document.getElementById("selectedPdfName");
  const metaEl = document.getElementById("selectedPdfMeta");
  const localSelect = document.getElementById("localPdfSelect");

  if (selectedUploadedPdf) {
    nameEl.textContent = selectedUploadedPdf.name;
    metaEl.textContent = `(${formatBytes(selectedUploadedPdf.size)}, uploaded)`;
    bar.hidden = false;
    return;
  }

  if (localSelect.value) {
    const match = localPdfFiles.find((f) => f.path === localSelect.value);
    if (match) {
      nameEl.textContent = match.name;
      metaEl.textContent = `(${formatBytes(match.size)}, local file)`;
      bar.hidden = false;
      return;
    }
  }

  bar.hidden = true;
}

function clearSelectedPdf() {
  selectedUploadedPdf = null;
  document.getElementById("pdfFileInput").value = "";
  document.getElementById("localPdfSelect").value = "";
  updateSelectedPdfBar();
}

function handleDroppedOrChosenPdf(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    setStatusBox("pdfStatusMessage", "Choose a file with a .pdf extension.", true);
    return;
  }
  setStatusBox("pdfStatusMessage", "");
  selectedUploadedPdf = file;
  document.getElementById("localPdfSelect").value = "";
  updateSelectedPdfBar();
}

function initPdfDropzone() {
  const dropzone = document.getElementById("pdfDropzone");
  const fileInput = document.getElementById("pdfFileInput");

  dropzone.addEventListener("click", () => fileInput.click());

  fileInput.addEventListener("change", () => {
    if (fileInput.files.length > 0) {
      handleDroppedOrChosenPdf(fileInput.files[0]);
    }
  });

  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    });
  });

  dropzone.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (files && files.length > 0) {
      handleDroppedOrChosenPdf(files[0]);
    }
  });
}

async function fetchLocalPdfs() {
  const select = document.getElementById("localPdfSelect");
  try {
    const res = await fetch("/api/pdf/local-files");
    if (!res.ok) return;
    const data = await res.json();
    localPdfFiles = Array.isArray(data.files) ? data.files : [];

    const currentVal = select.value;
    select.replaceChildren();

    const defaultOpt = document.createElement("option");
    defaultOpt.value = "";
    defaultOpt.textContent = localPdfFiles.length > 0 ? "Select a local PDF…" : "No local PDFs found in Downloads or workspace";
    select.appendChild(defaultOpt);

    localPdfFiles.forEach((f) => {
      const opt = document.createElement("option");
      opt.value = f.path;
      opt.textContent = `${f.name} (${formatBytes(f.size)})`;
      select.appendChild(opt);
    });

    if (currentVal && localPdfFiles.some((f) => f.path === currentVal)) {
      select.value = currentVal;
    } else if (!selectedUploadedPdf && localPdfFiles.length > 0) {
      select.value = localPdfFiles[0].path;
    }
    updateSelectedPdfBar();
  } catch (err) {
    console.warn("Unable to load local PDF files:", err);
  }
}

// ==========================================
// HIERARCHICAL COLLAPSIBLE TOC EXPLORER
// ==========================================

function buildTocTreeData(chapters) {
  const nodes = [];
  let activePartGroup = null;

  chapters.forEach((chap) => {
    const partName = (chap.part || "").trim();
    if (partName) {
      if (!activePartGroup || activePartGroup.title !== partName) {
        activePartGroup = { type: "part", title: partName, chapters: [] };
        nodes.push(activePartGroup);
      }
      activePartGroup.chapters.push(chap);
    } else {
      activePartGroup = null;
      nodes.push({ type: "chapter", chapter: chap });
    }
  });
  return nodes;
}

function createNestedChapterElement(chap, indexNum, forceOpen = false) {
  const subs = Array.isArray(chap.subheadings) ? chap.subheadings : [];

  if (subs.length > 0) {
    const liWrap = document.createElement("li");
    const details = document.createElement("details");
    details.className = "toc-group toc-group-nested";
    if (forceOpen) details.open = true;

    const summary = document.createElement("summary");
    summary.className = "toc-group-summary";

    const titleSpan = document.createElement("span");
    titleSpan.className = "toc-group-title";
    const numSpan = document.createElement("span");
    numSpan.className = "toc-row-num";
    numSpan.textContent = `${indexNum}.`;
    titleSpan.appendChild(numSpan);
    titleSpan.appendChild(document.createTextNode(chap.title));

    const countParts = [pluralize(subs.length, "section")];
    if (chap.footnotes_count > 0) {
      countParts.push(pluralize(chap.footnotes_count, "note"));
    }
    const countSpan = document.createElement("span");
    countSpan.className = "toc-group-count";
    countSpan.textContent = countParts.join(", ");

    summary.appendChild(titleSpan);
    summary.appendChild(countSpan);
    details.appendChild(summary);

    const wrap = document.createElement("div");
    wrap.className = "toc-subheadings-wrap";
    if (chap.preview) {
      const snip = document.createElement("div");
      snip.className = "toc-chapter-snippet";
      snip.textContent = chap.preview;
      wrap.appendChild(snip);
    }
    const ul = document.createElement("ul");
    ul.className = "toc-subheadings-list";
    subs.forEach((sub) => {
      const li = document.createElement("li");
      li.className = "toc-subheading-item";
      li.textContent = sub.title;
      ul.appendChild(li);
    });
    wrap.appendChild(ul);
    details.appendChild(wrap);
    liWrap.appendChild(details);
    return liWrap;
  }

  const li = document.createElement("li");
  li.className = "toc-chapter-row";

  const top = document.createElement("div");
  top.className = "toc-row-top";

  const titleSpan = document.createElement("span");
  titleSpan.className = "toc-row-title";
  const numSpan = document.createElement("span");
  numSpan.className = "toc-row-num";
  numSpan.textContent = `${indexNum}.`;
  titleSpan.appendChild(numSpan);
  titleSpan.appendChild(document.createTextNode(chap.title));
  top.appendChild(titleSpan);

  if (chap.footnotes_count > 0) {
    const metaSpan = document.createElement("span");
    metaSpan.className = "toc-row-meta";
    metaSpan.textContent = pluralize(chap.footnotes_count, "note");
    top.appendChild(metaSpan);
  }

  li.appendChild(top);

  if (chap.preview) {
    const prev = document.createElement("div");
    prev.className = "toc-row-preview";
    prev.textContent = chap.preview;
    li.appendChild(prev);
  }
  return li;
}

function createTopLevelChapterElement(chap, indexNum, showIndex, forceOpen = false) {
  const subs = Array.isArray(chap.subheadings) ? chap.subheadings : [];

  if (subs.length > 0) {
    const details = document.createElement("details");
    details.className = "toc-group";
    if (forceOpen) details.open = true;

    const summary = document.createElement("summary");
    summary.className = "toc-group-summary";

    const titleSpan = document.createElement("span");
    titleSpan.className = "toc-group-title";
    if (showIndex) {
      const numSpan = document.createElement("span");
      numSpan.className = "toc-row-num";
      numSpan.textContent = `${indexNum}.`;
      titleSpan.appendChild(numSpan);
    }
    titleSpan.appendChild(document.createTextNode(chap.title));

    const countParts = [pluralize(subs.length, "section")];
    if (chap.footnotes_count > 0) {
      countParts.push(pluralize(chap.footnotes_count, "note"));
    }
    const countSpan = document.createElement("span");
    countSpan.className = "toc-group-count";
    countSpan.textContent = countParts.join(", ");

    summary.appendChild(titleSpan);
    summary.appendChild(countSpan);
    details.appendChild(summary);

    const wrap = document.createElement("div");
    wrap.className = "toc-subheadings-wrap";
    if (chap.preview) {
      const snip = document.createElement("div");
      snip.className = "toc-chapter-snippet";
      snip.textContent = chap.preview;
      wrap.appendChild(snip);
    }
    const ul = document.createElement("ul");
    ul.className = "toc-subheadings-list";
    subs.forEach((sub) => {
      const li = document.createElement("li");
      li.className = "toc-subheading-item";
      li.textContent = sub.title;
      ul.appendChild(li);
    });
    wrap.appendChild(ul);
    details.appendChild(wrap);
    return details;
  }

  const row = document.createElement("div");
  row.className = "toc-leaf-row";

  const top = document.createElement("div");
  top.className = "toc-row-top";

  const titleSpan = document.createElement("span");
  titleSpan.className = "toc-row-title";
  if (showIndex) {
    const numSpan = document.createElement("span");
    numSpan.className = "toc-row-num";
    numSpan.textContent = `${indexNum}.`;
    titleSpan.appendChild(numSpan);
  }
  titleSpan.appendChild(document.createTextNode(chap.title));
  top.appendChild(titleSpan);

  if (chap.footnotes_count > 0) {
    const metaSpan = document.createElement("span");
    metaSpan.className = "toc-row-meta";
    metaSpan.textContent = pluralize(chap.footnotes_count, "footnote");
    top.appendChild(metaSpan);
  }

  row.appendChild(top);
  if (chap.preview) {
    const prev = document.createElement("div");
    prev.className = "toc-row-preview";
    prev.textContent = chap.preview;
    row.appendChild(prev);
  }
  return row;
}

function syncTocToggleAllButton() {
  const listContainer = document.getElementById("chaptersList");
  const toggleBtn = document.getElementById("btnToggleTocTree");
  if (!listContainer || !toggleBtn) return;

  const items = listContainer.querySelectorAll("details.toc-group");
  if (items.length === 0) {
    toggleBtn.hidden = true;
    return;
  }
  toggleBtn.hidden = false;
  const allOpen = Array.from(items).every((d) => d.open);
  toggleBtn.setAttribute("aria-expanded", String(allOpen));
}

function runTocToggleAll() {
  const listContainer = document.getElementById("chaptersList");
  const toggleBtn = document.getElementById("btnToggleTocTree");
  if (!listContainer || !toggleBtn) return;

  const shouldExpand = toggleBtn.getAttribute("aria-expanded") !== "true";
  listContainer.querySelectorAll("details.toc-group").forEach((d) => {
    d.open = shouldExpand;
  });
  syncTocToggleAllButton();
}

function renderHierarchicalChapters(chapters, query = "") {
  const listContainer = document.getElementById("chaptersList");
  const hintEl = document.getElementById("chaptersSummaryHint");
  const searchWrap = document.getElementById("tocSearchWrap");
  const filterStatus = document.getElementById("tocFilterStatus");

  const rawQuery = (query || "").trim().toLowerCase();
  const allNodes = buildTocTreeData(chapters);
  const hasHierarchy = allNodes.some(
    (n) => n.type === "part" || (n.type === "chapter" && (n.chapter.subheadings || []).length > 0)
  );

  // Show filter bar for larger documents (> 8 chapters or hierarchical books)
  searchWrap.hidden = chapters.length <= 8 && !hasHierarchy;

  // Filter nodes if a search query is active
  let visibleNodes = allNodes;
  let matchedChaptersCount = chapters.length;

  if (rawQuery) {
    visibleNodes = [];
    matchedChaptersCount = 0;

    allNodes.forEach((node) => {
      if (node.type === "part") {
        const partMatches = node.title.toLowerCase().includes(rawQuery);
        const matchingChaps = partMatches
          ? node.chapters
          : node.chapters.filter((c) => {
              if (c.title.toLowerCase().includes(rawQuery)) return true;
              return (c.subheadings || []).some((s) => s.title.toLowerCase().includes(rawQuery));
            });

        if (matchingChaps.length > 0) {
          visibleNodes.push({ type: "part", title: node.title, chapters: matchingChaps });
          matchedChaptersCount += matchingChaps.length;
        }
      } else {
        const c = node.chapter;
        const matchedSubs = (c.subheadings || []).filter((s) =>
          s.title.toLowerCase().includes(rawQuery)
        );
        if (c.title.toLowerCase().includes(rawQuery) || matchedSubs.length > 0) {
          visibleNodes.push({
            type: "chapter",
            chapter: {
              ...c,
              subheadings: c.title.toLowerCase().includes(rawQuery) ? c.subheadings : matchedSubs,
            },
          });
          matchedChaptersCount += 1;
        }
      }
    });
  }

  const fragment = document.createDocumentFragment();
  const autoOpen = Boolean(rawQuery) || chapters.length <= 12;

  if (visibleNodes.length === 0) {
    const empty = document.createElement("div");
    empty.className = "toc-empty-state";
    empty.textContent = `No sections or chapters match “${query.trim()}”.`;
    fragment.appendChild(empty);
  } else {
    visibleNodes.forEach((node, topIdx) => {
      if (node.type === "part") {
        const details = document.createElement("details");
        details.className = "toc-group";
        if (autoOpen) details.open = true;

        const summary = document.createElement("summary");
        summary.className = "toc-group-summary";

        const titleSpan = document.createElement("span");
        titleSpan.className = "toc-group-title";
        titleSpan.textContent = node.title;

        const partNotes = node.chapters.reduce((sum, c) => sum + (c.footnotes_count || 0), 0);
        const pillParts = [pluralize(node.chapters.length, "chapter")];
        if (partNotes > 0) pillParts.push(pluralize(partNotes, "note"));

        const countSpan = document.createElement("span");
        countSpan.className = "toc-group-count";
        countSpan.textContent = pillParts.join(", ");

        summary.appendChild(titleSpan);
        summary.appendChild(countSpan);
        details.appendChild(summary);

        const ul = document.createElement("ul");
        ul.className = "toc-children-list";
        node.chapters.forEach((chap, cIdx) => {
          ul.appendChild(createNestedChapterElement(chap, cIdx + 1, Boolean(rawQuery)));
        });
        details.appendChild(ul);
        fragment.appendChild(details);
      } else {
        fragment.appendChild(
          createTopLevelChapterElement(node.chapter, topIdx + 1, !hasHierarchy, autoOpen)
        );
      }
    });
  }

  listContainer.replaceChildren(fragment);

  if (hasHierarchy) {
    hintEl.textContent = `${pluralize(allNodes.length, "top-level section")}, ${pluralize(chapters.length, "chapter")}`;
  } else {
    hintEl.textContent = `${pluralize(chapters.length, "chapter")} ready for Kindle navigation`;
  }

  if (rawQuery) {
    filterStatus.textContent = `Showing ${matchedChaptersCount} of ${chapters.length}`;
  } else {
    filterStatus.textContent = "";
  }

  syncTocToggleAllButton();
}

async function handleAnalyzePdf(event) {
  event.preventDefault();
  setStatusBox("pdfStatusMessage", "");
  setStatusBox("pdfGenerateStatusMessage", "");

  const localPath = document.getElementById("localPdfSelect").value;
  const colMode = document.getElementById("pdfColMode").value;

  if (!localPath && !selectedUploadedPdf) {
    setStatusBox("pdfStatusMessage", "Select a local PDF or drop a PDF file above before analyzing.", true);
    document.getElementById("pdfDropzone").focus();
    return;
  }

  const btnAnalyze = document.getElementById("btnAnalyzePdf");
  const spinner = document.getElementById("analyzePdfSpinner");
  const btnText = btnAnalyze.querySelector(".btn-text");

  btnAnalyze.disabled = true;
  spinner.hidden = false;
  btnText.textContent = "Analyzing PDF…";

  const previewCard = document.getElementById("pdfPreviewCard");
  const downloadResult = document.getElementById("pdfDownloadResult");
  downloadResult.hidden = true;

  const formData = new FormData();
  formData.append("col_mode", colMode);
  if (selectedUploadedPdf) {
    formData.append("file", selectedUploadedPdf);
  } else if (localPath) {
    formData.append("local_path", localPath);
  }

  try {
    const res = await fetch("/api/pdf/analyze", {
      method: "POST",
      body: formData,
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Could not analyze this PDF. Verify it is not corrupted or password-protected.");
    }

    currentPdfId = data.pdf_id;
    currentPdfChapters = Array.isArray(data.chapters) ? data.chapters : [];
    pdfHasPrimaryCover = Boolean(data.has_cover_image);

    document.getElementById("pdfPagesBadge").textContent = pluralize(data.total_pages, "page");
    document.getElementById("pdfColsBadge").textContent = data.detected_col_mode;
    document.getElementById("pdfChaptersBadge").textContent = pluralize(data.chapters_count, "chapter");
    document.getElementById("pdfFootnotesBadge").textContent = pluralize(data.total_footnotes, "footnote");

    const imgBadge = document.getElementById("pdfImagesBadge");
    if (data.images_count && data.images_count > 0) {
      imgBadge.textContent = pluralize(data.images_count, "illustration");
      imgBadge.hidden = false;
    } else {
      imgBadge.hidden = true;
    }

    document.getElementById("pdfMetaTitle").value = data.title || "";
    document.getElementById("pdfMetaAuthor").value = data.author || "";

    const searchInput = document.getElementById("tocSearchInput");
    if (searchInput) searchInput.value = "";
    renderHierarchicalChapters(currentPdfChapters, "");

    previewCard.hidden = false;
    refreshCoverPreview("pdf");
    announceStatus(`Analyzed PDF: ${data.title || "Document"}, ${data.chapters_count} chapters detected`);
    previewCard.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    setStatusBox("pdfStatusMessage", err.message || "Unable to process PDF file.", true);
  } finally {
    btnAnalyze.disabled = false;
    spinner.hidden = true;
    btnText.textContent = "Analyze PDF";
  }
}

async function handleConvertPdf() {
  setStatusBox("pdfGenerateStatusMessage", "");
  if (!currentPdfId) {
    setStatusBox("pdfGenerateStatusMessage", "Analyze a PDF document first.", true);
    return;
  }

  const btnGenerate = document.getElementById("btnGeneratePdf");
  const spinner = document.getElementById("generatePdfSpinner");
  const btnText = btnGenerate.querySelector(".btn-text");

  const titleInput = document.getElementById("pdfMetaTitle");
  const title = titleInput.value.trim();
  const author = document.getElementById("pdfMetaAuthor").value.trim();
  const paragraphStyle = document.querySelector('input[name="pdfParagraphStyle"]:checked').value;
  const generateCover = document.getElementById("pdfGenerateCover").checked;

  if (!title) {
    setStatusBox("pdfGenerateStatusMessage", "Enter a book title before compiling the EPUB.", true);
    titleInput.focus();
    return;
  }

  btnGenerate.disabled = true;
  spinner.hidden = false;
  btnText.textContent = "Compiling EPUB…";

  const downloadResult = document.getElementById("pdfDownloadResult");
  downloadResult.hidden = true;

  try {
    const res = await fetch("/api/pdf/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        pdf_id: currentPdfId,
        title,
        author,
        paragraph_style: paragraphStyle,
        generate_cover: generateCover,
        cover_style: document.getElementById("pdfCoverStyle").value,
        cover_id: pdfCustomCoverId,
        cover_is_full: document.getElementById("pdfCoverFull").checked,
      }),
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Could not compile EPUB. Try analyzing the PDF again.");
    }

    document.getElementById("pdfDownloadFileName").textContent = data.filename;
    document.getElementById("pdfDownloadFileSize").textContent = formatBytes(data.filesize);
    document.getElementById("pdfDownloadBtnLink").href = data.download_url;
    downloadResult.hidden = false;

    const autoLink = document.createElement("a");
    autoLink.href = data.download_url;
    autoLink.download = data.filename;
    document.body.appendChild(autoLink);
    autoLink.click();
    document.body.removeChild(autoLink);

    announceStatus(`EPUB compiled: ${data.filename}`);
    downloadResult.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    setStatusBox("pdfGenerateStatusMessage", err.message || "Could not compile EPUB.", true);
  } finally {
    btnGenerate.disabled = false;
    spinner.hidden = true;
    btnText.textContent = "Compile & Download EPUB";
  }
}

// ==========================================
// INITIALIZATION
// ==========================================

document.addEventListener("DOMContentLoaded", () => {
  // Tab events + URL state sync
  document.getElementById("tabBtnWeb").addEventListener("click", () => switchTab("web"));
  document.getElementById("tabBtnPdf").addEventListener("click", () => switchTab("pdf"));
  initTabsKeyboard();

  const initialTab = new URLSearchParams(window.location.search).get("tab");
  if (initialTab === "pdf") {
    switchTab("pdf", { updateUrl: false });
  } else {
    fetchLocalPdfs();
  }

  // Web article handlers
  document.getElementById("extractForm").addEventListener("submit", handleExtract);
  document.getElementById("btnGenerate").addEventListener("click", handleGenerate);

  document.getElementById("generateCover").addEventListener("change", () => refreshCoverPreview("web"));
  document.getElementById("webCoverStyle").addEventListener("change", () => refreshCoverPreview("web"));
  document.getElementById("webCoverFull").addEventListener("change", () => refreshCoverPreview("web"));
  document.getElementById("webCoverFile").addEventListener("change", () => handleCoverUpload("web"));
  document.getElementById("btnClearWebCover").addEventListener("click", () => clearCustomCover("web"));
  ["metaTitle", "metaAuthor", "metaSitename"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => scheduleCoverPreview("web"));
  });

  // Update preview disclosure label text on toggle
  const previewDisclosure = document.querySelector(".disclosure-panel");
  if (previewDisclosure) {
    previewDisclosure.addEventListener("toggle", () => {
      const meta = previewDisclosure.querySelector(".disclosure-meta");
      if (meta) meta.textContent = previewDisclosure.open ? "Hide preview" : "Show preview";
    });
  }

  // PDF handlers
  initPdfDropzone();
  document.getElementById("pdfForm").addEventListener("submit", handleAnalyzePdf);
  document.getElementById("localPdfSelect").addEventListener("change", () => {
    if (document.getElementById("localPdfSelect").value) {
      selectedUploadedPdf = null;
      document.getElementById("pdfFileInput").value = "";
    }
    updateSelectedPdfBar();
  });
  document.getElementById("btnClearSelectedPdf").addEventListener("click", clearSelectedPdf);
  document.getElementById("btnRefreshPdfs").addEventListener("click", fetchLocalPdfs);
  document.getElementById("btnGeneratePdf").addEventListener("click", handleConvertPdf);

  // TOC expand/collapse all via Invoker Commands API with click fallback (Modern Web Guidance)
  if (Object.hasOwn(HTMLButtonElement.prototype, "commandForElement")) {
    document.addEventListener("command", (event) => {
      if (event.command === "--toggle-all" && event.target.id === "chaptersList") {
        runTocToggleAll();
      }
    }, { capture: true });
  } else {
    document.getElementById("btnToggleTocTree").addEventListener("click", runTocToggleAll);
  }

  // Keep Expand/Collapse All button synced when individual <details> items are toggled
  document.addEventListener("toggle", (event) => {
    if (event.target instanceof HTMLDetailsElement && event.target.matches("#chaptersList details.toc-group")) {
      syncTocToggleAllButton();
    }
  }, { capture: true });

  // Live TOC search/filter
  const tocSearchInput = document.getElementById("tocSearchInput");
  if (tocSearchInput) {
    tocSearchInput.addEventListener("input", () => {
      renderHierarchicalChapters(currentPdfChapters, tocSearchInput.value);
    });
  }

  // PDF cover handlers
  document.getElementById("pdfGenerateCover").addEventListener("change", () => refreshCoverPreview("pdf"));
  document.getElementById("pdfCoverStyle").addEventListener("change", () => refreshCoverPreview("pdf"));
  document.getElementById("pdfCoverFull").addEventListener("change", () => refreshCoverPreview("pdf"));
  document.getElementById("pdfCoverFile").addEventListener("change", () => handleCoverUpload("pdf"));
  document.getElementById("btnClearPdfCover").addEventListener("click", () => clearCustomCover("pdf"));
  ["pdfMetaTitle", "pdfMetaAuthor"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => scheduleCoverPreview("pdf"));
  });
});
