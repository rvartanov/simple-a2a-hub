// Handbook part of the web page: pages, versions, changes, restore, search.
"use strict";
import { formatDateTime } from "/static/ds/i18n.js";
import { render } from "/static/md.js";
import { initRegisters } from "/static/registers.js";

export function initHandbook(ctx) {
  const { $, el, t, api, name, state } = ctx;
  const hb = { page: null, writer: false, pages: [] };
  const regs = initRegisters({ $, el, t, api, name, open: (title, meta, nodes) => {
    hb.page = null;
    $("layout").classList.add("open");
    $("hb-title").textContent = title;
    setHead({ crumbs: `${t("handbook")} › ${t("registers")}`, meta });
    $("hb-body").replaceChildren(...nodes);
    show("hb-body");
  } });

  // Resolve a link in a page ("../access.md#x", "hub.md") to a handbook path.
  function resolve(from, href) {
    const target = href.split("#")[0].replace(/\.md$/, "").replace(/\/README$/i, "");
    if (!target) return from;
    const parts = from.split("/").slice(0, -1);
    for (const seg of target.split("/")) {
      if (seg === "..") parts.pop();
      else if (seg && seg !== ".") parts.push(seg.toLowerCase());
    }
    return parts.join("/");
  }

  // "standards/design-rules" -> "Standards › Design rules": folder names read as words.
  function pretty(folder) {
    return folder.split("/").map((w) => w.charAt(0).toUpperCase() + w.slice(1).replace(/-/g, " ")).join(" › ");
  }

  function setHead({ crumbs = "", meta = "", reason = "" }) {
    $("hb-crumbs").textContent = crumbs;
    $("hb-meta").textContent = meta;
    // Web addresses in the reason become links, so the source is one click away.
    const box = $("hb-reason");
    box.replaceChildren();
    for (const part of reason.split(/(https?:\/\/[^\s<>()"']+)/)) {
      if (/^https?:\/\//.test(part)) {
        const url = part.replace(/[.,;:!?]+$/, "");
        const a = el("a", url.replace(/^https?:\/\//, ""));
        a.href = url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        box.append(a, part.slice(url.length));
      } else if (part) box.append(part);
    }
    $("hb-reason").hidden = !reason;
    $("hb-toc").hidden = true;
  }

  // Give headings an anchor and list the main ones beside a long page.
  function contents(root) {
    const used = new Set();
    const heads = [...root.querySelectorAll("h2, h3, h4")];
    for (const h of heads) {
      let id = h.textContent.toLowerCase().trim().replace(/[^a-z0-9\u00c0-\u024f]+/g, "-").replace(/^-|-$/g, "") || "kop";
      while (used.has(id)) id += "-";
      used.add(id);
      h.id = `hb-${id}`;
    }
    const main = heads.filter((h) => h.tagName === "H2" || h.tagName === "H3");
    const list = $("hb-toc-list");
    list.replaceChildren();
    for (const h of main) {
      const li = el("li");
      const a = el("a", h.textContent);
      a.href = `#${h.id}`;
      a.addEventListener("click", (e) => { e.preventDefault(); h.scrollIntoView({ behavior: "smooth", block: "start" }); h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); });
      li.append(a);
      list.append(li);
    }
    $("hb-toc").hidden = main.length < 3;
  }

  function show(which) {
    $("hb-body").hidden = !(which === "hb-body" || which === "hb-diff-box");
    $("hb-form").hidden = which !== "hb-form";
    $("hb-versions").hidden = which !== "hb-versions";
    $("hb-diff-box").hidden = which !== "hb-diff-box";
    $("hb-actions").hidden = !hb.page || which === "hb-form";
  }

  async function loadPages() {
    hb.pages = await api("GET", "/v0/handbook");
    const list = $("hb-pages");
    list.replaceChildren();
    let folder = null;
    for (const p of hb.pages) {
      const f = p.path.includes("/") ? p.path.slice(0, p.path.lastIndexOf("/")) : "";
      if (f !== folder) {
        folder = f;
        if (f) list.append(el("li", pretty(f), "hb-folder"));
      }
      const li = el("li");
      const b = el("button");
      b.type = "button";
      b.append(el("span", p.title, "grow"));
      if (hb.page && hb.page.path === p.path) b.setAttribute("aria-current", "true");
      b.addEventListener("click", () => openPage(p.path));
      li.append(b);
      list.append(li);
    }
    if (!hb.pages.length) list.append(el("li", t("nopages"), "meta"));
  }

  async function openPage(path, version) {
    let page;
    try {
      page = await api("GET", `/v0/handbook/page?path=${encodeURIComponent(path)}${version ? `&version=${version}` : ""}`);
    } catch (err) {
      $("hb-title").textContent = path;
      setHead({ crumbs: t("handbook"), meta: err.message });
      $("hb-body").replaceChildren();
      hb.page = null;
      show("hb-body");
      return;
    }
    hb.page = page;
    $("layout").classList.add("open");
    $("hb-title").textContent = page.title;
    const folder = page.path.includes("/") ? page.path.slice(0, page.path.lastIndexOf("/")) : "";
    const old = page.version !== page.current_version ? ` · ${t("oldversion")} ${page.current_version}` : "";
    const open = page.open_proposals ? ` · ${page.open_proposals} ${t("openproposals")}` : "";
    setHead({
      crumbs: [t("handbook"), folder && pretty(folder)].filter(Boolean).join(" › "),
      meta: `${t("updated")} ${formatDateTime(page.created_at)} ${t("by")} ${name(page.author)} · ${t("version")} ${page.version}${old}${open}`,
      reason: page.reason ? `${t("lastchange")}: ${page.reason}` : "",
    });
    // The title is shown above; leave the page's own first heading out.
    $("hb-body").replaceChildren(render(page.body.replace(/^\s*#\s+[^\n]*\n?/, ""), (href) => openPage(resolve(page.path, href))));
    contents($("hb-body"));
    const latest = page.version === page.current_version;
    $("hb-edit").hidden = !latest || !(page.may_edit || page.may_propose);
    $("hb-edit").textContent = t(page.may_edit ? "edit" : "propose");
    show("hb-body");
    loadPages();
  }

  async function openHistory() {
    const versions = await api("GET", `/v0/handbook/history?path=${encodeURIComponent(hb.page.path)}`);
    const list = $("hb-versions");
    list.replaceChildren();
    for (const v of versions) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      const label = `${t("version")} ${v.version} · ${name(v.author)} · ${formatDateTime(v.created_at)}`;
      b.append(el("span", label + (v.reason ? ` · ${v.reason}` : ""), "grow"));
      b.addEventListener("click", () => openVersion(v.version));
      li.append(b);
      list.append(li);
    }
    show("hb-versions");
  }

  async function openVersion(version) {
    const path = hb.page.path;
    await openPage(path, version);
    if (version > 1) {
      const d = await api("GET", `/v0/handbook/diff?path=${encodeURIComponent(path)}&from=${version - 1}&to=${version}`);
      $("hb-diff").textContent = d.diff || t("nochange");
    } else {
      $("hb-diff").textContent = t("firstversion");
    }
    $("hb-restore").hidden = !hb.page.may_edit || version === hb.page.current_version;
    show("hb-diff-box");
  }

  async function openLog() {
    hb.page = null;
    $("layout").classList.add("open");
    $("hb-title").textContent = t("log");
    setHead({ crumbs: t("handbook") });
    const lines = await api("GET", "/v0/handbook/log?limit=100");
    if (!hb.pages.length) await loadPages();
    const list = el("ul", null, "hb-log");
    for (const x of lines) {
      const li = el("li", null, `hb-log-${x.kind}`);
      const meta = el("p", null, "meta");
      meta.append(el("span", t("kind_" + x.kind), "badge"), ` ${formatDateTime(x.created_at)} · ${name(x.author)}`
        + (x.page ? ` · ${pageTitle(x.page)}` : ""));
      li.append(meta, el("p", x.text, "hb-log-text"));
      list.append(li);
    }
    if (!lines.length) list.append(el("li", t("nolog"), "meta"));
    $("hb-body").replaceChildren(list);
    show("hb-body");
  }

  async function openProposals() {
    hb.page = null;
    $("layout").classList.add("open");
    $("hb-title").textContent = t("proposals");
    setHead({ crumbs: t("handbook") });
    const items = await api("GET", "/v0/handbook/proposals");
    if (!hb.pages.length) await loadPages();
    const list = el("ul", null, "list hb-plist");
    for (const x of items) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      const text = el("span", null, "grow");
      text.append(el("strong", pageTitle(x.path)), el("br"), el("span", `${x.reason || ""}`, "hb-plist-why"), el("br"),
        el("span", `${name(x.author)} · ${formatDateTime(x.created_at)}`, "meta"));
      b.append(text);
      b.addEventListener("click", () => openProposal(x.id));
      li.append(b);
      list.append(li);
    }
    if (!items.length) list.append(el("li", t("noproposals"), "meta"));
    $("hb-body").replaceChildren(list);
    show("hb-body");
  }

  function pageTitle(path) {
    const p = hb.pages.find((x) => x.path === path);
    return p ? p.title : path;
  }

  // A proposal for a person: what is asked, why, the new text as it will read,
  // what goes, and the technical comparison folded away.
  async function openProposal(id) {
    const x = await api("GET", `/v0/handbook/proposals/${encodeURIComponent(id)}`);
    if (!hb.pages.length) await loadPages();
    hb.page = null;
    $("layout").classList.add("open");
    const title = pageTitle(x.path);
    $("hb-title").textContent = x.base_version ? `${t("proposal")}: ${title}` : `${t("newpage")}: ${title}`;
    setHead({
      crumbs: `${t("handbook")} › ${t("proposals")}`,
      meta: `${t("from")} ${name(x.author)} · ${formatDateTime(x.created_at)} · ${t("status_" + x.status)}`,
      reason: x.reason ? `${t("why")}: ${x.reason}` + (x.note ? ` · ${x.note}` : "") : "",
    });
    const added = [];
    const removed = [];
    for (const line of (x.diff || "").split("\n")) {
      if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) continue;
      if (line.startsWith("+")) added.push(line.slice(1));
      else if (line.startsWith("-")) removed.push(line.slice(1));
    }
    const box = el("div", null, "hb-proposal");
    const status = el("p", "", "error");
    status.setAttribute("role", "alert");
    if (added.some((l) => l.trim())) {
      box.append(el("h3", t(x.base_version ? "added" : "newtext")));
      const body = el("div", null, "ds-prose hb-added");
      body.append(render(added.join("\n"), () => {}));
      box.append(body);
    }
    if (removed.some((l) => l.trim())) {
      box.append(el("h3", t("removed")));
      const ul = el("ul", null, "hb-removed");
      for (const l of removed) if (l.trim()) ul.append(el("li", l));
      box.append(ul);
    }
    if (!added.length && !removed.length) box.append(el("p", t("nochange"), "meta"));
    const row = el("div", null, "row hb-decide");
    const decide = (decision) => async () => {
      try {
        await api("POST", `/v0/handbook/proposals/${encodeURIComponent(id)}/decision`, { decision });
        await openProposal(id);
        loadPages();
      } catch (err) {
        status.textContent = err.message;
      }
    };
    const button = (label, decision, primary) => {
      const b = el("button", t(label), primary ? "ds-btn ds-btn--primary" : "ds-btn");
      b.type = "button";
      b.addEventListener("click", decide(decision));
      row.append(b);
    };
    if (x.may_decide) { button("approve", "accept", true); button("reject", "reject"); }
    if (x.status === "open" && x.author === state.me.id) button("withdraw", "withdraw");
    box.append(row, status);
    const tech = el("details", null, "ds-collapsible hb-tech");
    tech.append(el("summary", t("technical")), el("pre", x.diff || t("nochange"), "hb-diff"));
    box.append(tech);
    $("hb-body").replaceChildren(box);
    show("hb-body");
  }

  function edit(newPage) {
    hb.proposing = !newPage && !hb.page.may_edit;
    $("hb-path").value = newPage ? "" : hb.page.path;
    $("hb-path").readOnly = !newPage;
    $("hb-text").value = newPage ? "# \n" : hb.page.body;
    $("hb-reason").value = "";
    $("hb-error").textContent = "";
    hb.base = newPage ? 0 : hb.page.version;
    if (newPage) {
      hb.page = null;
      $("hb-title").textContent = t("newpage");
      $("hb-meta").textContent = "";
      $("layout").classList.add("open");
    }
    show("hb-form");
  }

  async function save(e) {
    e.preventDefault();
    try {
      const change = {
        path: $("hb-path").value.trim(), body: $("hb-text").value,
        base_version: hb.base, reason: $("hb-reason").value,
      };
      // New pages under the house-rule folders always start as a proposal.
      if (hb.proposing || (hb.base === 0 && /^(rules|standards|roles)(\/|$)/.test(change.path))) {
        const r = await api("POST", "/v0/handbook/proposals", change);
        await openProposal(r.id);
      } else {
        const r = await api("PUT", "/v0/handbook/page", change);
        await openPage(r.path);
      }
    } catch (err) {
      $("hb-error").textContent = err.message;
    }
  }

  async function search(e) {
    e.preventDefault();
    const q = $("hb-q").value.trim();
    const box = $("hb-results");
    box.replaceChildren();
    box.hidden = !q;
    if (!q) return;
    try {
      const hits = await api("GET", `/v0/handbook/search?q=${encodeURIComponent(q)}`);
      if (!hits.length) box.append(el("li", t("nohits"), "meta"));
      for (const h of hits) {
        const li = el("li");
        const b = el("button");
        b.type = "button";
        const text = el("span", null, "grow");
        text.append(el("strong", h.title), el("br"), el("span", h.snippet, "meta"));
        b.append(text);
        b.addEventListener("click", () => openPage(h.path));
        li.append(b);
        box.append(li);
      }
    } catch (err) {
      box.append(el("li", err.message, "error"));
    }
  }

  // Three parts share the layout: conversations, people (Wie) and the handbook (Naslag).
  function setPart(part) {
    const handbook = part === "hb";
    const who = part === "who";
    $("tab-conv").setAttribute("aria-pressed", String(part === "conv"));
    $("tab-who").setAttribute("aria-pressed", String(who));
    $("tab-hb").setAttribute("aria-pressed", String(handbook));
    $("nav-conv").hidden = part !== "conv";
    $("nav-who").hidden = !who;
    $("nav-hb").hidden = !handbook;
    $("hb").hidden = !handbook;
    $("conv").hidden = part !== "conv";
    $("profile").hidden = !who || !state.profile;
    if (part === "conv") state.profile = null;
    $("layout").classList.remove("open");
    if (handbook) {
      hb.writer = state.me.role === "admin" || state.me.role === "trusted";
      $("hb-new").hidden = !hb.writer;
      loadPages();
      if (!hb.page) openPage("readme");
    }
  }

  $("tab-conv").addEventListener("click", () => setPart("conv"));
  $("tab-who").addEventListener("click", () => setPart("who"));
  $("tab-hb").addEventListener("click", () => setPart("hb"));
  $("hb-edit").addEventListener("click", () => edit(false));
  $("hb-new").addEventListener("click", () => edit(true));
  $("hb-history").addEventListener("click", openHistory);
  $("hb-log").addEventListener("click", openLog);
  $("hb-proposals").addEventListener("click", openProposals);
  $("hb-registers").addEventListener("click", () => regs.list());
  $("hb-cancel").addEventListener("click", () => (hb.page ? openPage(hb.page.path) : show("hb-body")));
  $("hb-form").addEventListener("submit", save);
  $("hb-search-form").addEventListener("submit", search);
  $("hb-back").addEventListener("click", () => $("layout").classList.remove("open"));
  $("hb-restore").addEventListener("click", async () => {
    const p = hb.page;
    try {
      const r = await api("POST", "/v0/handbook/restore", { path: p.path, version: p.version, base_version: p.current_version });
      await openPage(r.path);
    } catch (err) {
      $("hb-diff").textContent = err.message;
    }
  });
  return { openProposal };
}
