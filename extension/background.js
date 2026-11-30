// Right-click "Explain with Intent" on selected text -> open the side panel and explain it.

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "intent-explain",
    title: "Explain with Intent",
    contexts: ["selection"],
  });
});

// Clicking the toolbar icon opens the side chat too.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

// Reads the paragraph around the selection so the explanation knows the context.
function grabContext() {
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0) return "";
  let node = sel.getRangeAt(0).commonAncestorContainer;
  if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
  const blocks = ["P", "LI", "TD", "BLOCKQUOTE", "ARTICLE", "SECTION", "DIV"];
  while (node && !blocks.includes(node.tagName)) node = node.parentElement;
  let text = node ? node.innerText : "";
  // Include the neighbouring blocks for a little more context.
  if (node && text.length < 600) {
    const prev = node.previousElementSibling, next = node.nextElementSibling;
    text = [prev && prev.innerText, text, next && next.innerText].filter(Boolean).join("\n\n");
  }
  return text.slice(0, 2000);
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "intent-explain" || !tab) return;
  // Must be called synchronously inside the user gesture.
  chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});

  let context = "";
  try {
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: grabContext });
    context = (res && res.result) || "";
  } catch (e) {
    // Built-in pages and the PDF viewer don't allow scripts: explain the selection alone.
  }
  await chrome.storage.session.set({
    intentPending: { text: info.selectionText, context, source: tab.title || tab.url || "", at: Date.now() },
  });
});
