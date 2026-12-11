// A small Markdown renderer for handbook pages. It builds DOM nodes and sets
// all text with textContent, so page text can never become HTML or script.
// Supported: headings, paragraphs, lists, code blocks, tables, block quotes,
// inline code, bold, italic and links.
"use strict";

const SAFE_URL = /^(https?:|mailto:)/i;

function inline(parent, text, onLink) {
  const re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\s][^*]*\*|_[^_\s][^_]*_)|(\[[^\]]+\]\([^)\s]+\))/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) parent.append(text.slice(last, m.index));
    const s = m[0];
    if (m[1]) {
      const c = document.createElement("code");
      c.textContent = s.slice(1, -1);
      parent.append(c);
    } else if (m[2]) {
      const b = document.createElement("strong");
      inline(b, s.slice(2, -2), onLink);
      parent.append(b);
    } else if (m[3]) {
      const i = document.createElement("em");
      inline(i, s.slice(1, -1), onLink);
      parent.append(i);
    } else {
      const label = s.slice(1, s.indexOf("]("));
      const href = s.slice(s.indexOf("](") + 2, -1);
      const a = document.createElement("a");
      inline(a, label, onLink);
      if (SAFE_URL.test(href)) {
        a.href = href;
        a.rel = "noopener noreferrer";
        a.target = "_blank";
      } else if (!/^[a-z]+:/i.test(href)) {
        a.href = "#";
        a.addEventListener("click", (e) => { e.preventDefault(); onLink(href); });
      } else {
        parent.append(label);
        last = m.index + s.length;
        continue;
      }
      parent.append(a);
    }
    last = m.index + s.length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

export function render(text, onLink) {
  const root = document.createDocumentFragment();
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  const el = (tag) => document.createElement(tag);
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (line.startsWith("```")) {
      const pre = el("pre");
      const code = el("code");
      const body = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      code.textContent = body.join("\n");
      pre.append(code);
      root.append(pre);
      continue;
    }
    const h = line.match(/^(#{1,4})\s+(.*?)\s*#*\s*$/);
    if (h) {
      const node = el(`h${Math.min(h[1].length + 1, 5)}`);
      inline(node, h[2], onLink);
      root.append(node);
      i++;
      continue;
    }
    if (line.trim().startsWith("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
      const wrap = el("div");
      wrap.className = "ds-table-wrap";
      const table = el("table");
      table.className = "ds-table";
      const head = el("tr");
      for (const c of cells(line)) { const th = el("th"); inline(th, c, onLink); head.append(th); }
      const thead = el("thead");
      thead.append(head);
      const tbody = el("tbody");
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const tr = el("tr");
        for (const c of cells(lines[i])) { const td = el("td"); inline(td, c, onLink); tr.append(td); }
        tbody.append(tr);
        i++;
      }
      table.append(thead, tbody);
      wrap.append(table);
      root.append(wrap);
      continue;
    }
    const item = /^\s*(?:[-*+]|\d+[.)])\s+/;
    if (item.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const list = el(ordered ? "ol" : "ul");
      // Keep the author's numbers: "46." stays 46, also when a list starts mid-way.
      if (ordered) list.start = parseInt(line.trim(), 10);
      while (i < lines.length && (item.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && list.lastChild))) {
        if (item.test(lines[i])) {
          const li = el("li");
          inline(li, lines[i].replace(item, ""), onLink);
          list.append(li);
        } else {
          list.lastChild.append(" ");
          inline(list.lastChild, lines[i].trim(), onLink);
        }
        i++;
      }
      root.append(list);
      continue;
    }
    if (line.startsWith(">")) {
      const q = el("blockquote");
      const body = [];
      while (i < lines.length && lines[i].startsWith(">")) body.push(lines[i++].replace(/^>\s?/, ""));
      inline(q, body.join(" "), onLink);
      root.append(q);
      continue;
    }
    const p = el("p");
    const body = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|>|\s*\||\s*(?:[-*+]|\d+[.)])\s)/.test(lines[i])) {
      body.push(lines[i++].trim());
    }
    if (!body.length) body.push(lines[i++].trim());
    inline(p, body.join(" "), onLink);
    root.append(p);
  }
  return root;
}
