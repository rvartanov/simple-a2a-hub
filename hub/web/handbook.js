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
    $("hb-meta").textContent = meta;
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
        if (f) list.append(el("li", f, "hb-folder"));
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
      $("hb-meta").textContent = err.message;
      $("hb-body").replaceChildren();
      hb.page = null;
      show("hb-body");
      return;
    }
    hb.page = page;
    $("layout").classList.add("open");
    $("hb-title").textContent = page.title;
    const old = page.version !== page.current_version ? ` · ${t("oldversion")} ${page.current_version}` : "";
    $("hb-meta").textContent = `${page.path} · ${t("version")} ${page.version}${old} · ${name(page.author)} · ${formatDateTime(page.created_at)}`
      + (page.reason ? ` · ${page.reason}` : "");
    // The title is shown above; leave the page's own first heading out.
    $("hb-body").replaceChildren(render(page.body.replace(/^\s*#\s+[^\n]*\n?/, ""), (href) => openPage(resolve(page.path, href))));
    const latest = page.version === page.current_version;
    $("hb-edit").hidden = !latest || !(page.may_edit || page.may_propose);
    $("hb-edit").textContent = t(page.may_edit ? "edit" : "propose");
    if (page.open_proposals) $("hb-meta").textContent += ` · ${page.open_proposals} ${t("openproposals")}`;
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
    $("hb-meta").textContent = "";
    const lines = await api("GET", "/v0/handbook/log?limit=100");
    const list = el("ul", null, "list");
    for (const x of lines) {
      const li = el("li");
      li.append(el("p", `${formatDateTime(x.created_at)} · ${name(x.author)} · ${t("kind_" + x.kind)}`
        + (x.page ? ` · ${x.page}` : ""), "meta"), el("p", x.text));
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
    $("hb-meta").textContent = "";
    const items = await api("GET", "/v0/handbook/proposals");
    const list = el("ul", null, "list");
    for (const x of items) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      b.append(el("span", `${x.path} · ${name(x.author)} · ${formatDateTime(x.created_at)}`
        + (x.reason ? ` · ${x.reason}` : ""), "grow"));
      b.addEventListener("click", () => openProposal(x.id));
      li.append(b);
      list.append(li);
    }
    if (!items.length) list.append(el("li", t("noproposals"), "meta"));
    $("hb-body").replaceChildren(list);
    show("hb-body");
  }

  async function openProposal(id) {
    const x = await api("GET", `/v0/handbook/proposals/${encodeURIComponent(id)}`);
    hb.page = null;
    $("layout").classList.add("open");
    $("hb-title").textContent = `${t("proposal")}: ${x.path}`;
    $("hb-meta").textContent = `${name(x.author)} · ${formatDateTime(x.created_at)} · ${t("status_" + x.status)}`
      + (x.reason ? ` · ${x.reason}` : "") + (x.note ? ` · ${x.note}` : "");
    const box = el("div", null, "stack");
    const pre = el("pre", x.diff || t("nochange"), "hb-diff");
    box.append(pre);
    const row = el("div", null, "row");
    const decide = (decision) => async () => {
      try {
        await api("POST", `/v0/handbook/proposals/${encodeURIComponent(id)}/decision`, { decision });
        await openProposal(id);
        loadPages();
      } catch (err) {
        pre.textContent = err.message;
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
    box.append(row);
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

  function setPart(handbook) {
    $("tab-conv").setAttribute("aria-pressed", String(!handbook));
    $("tab-hb").setAttribute("aria-pressed", String(handbook));
    $("nav-conv").hidden = handbook;
    $("nav-hb").hidden = !handbook;
    $("hb").hidden = !handbook;
    $("conv").hidden = handbook || Boolean(state.profile);
    $("profile").hidden = handbook || !state.profile;
    $("layout").classList.remove("open");
    if (handbook) {
      hb.writer = state.me.role === "admin" || state.me.role === "trusted";
      $("hb-new").hidden = !hb.writer;
      loadPages();
      if (!hb.page) openPage("readme");
    }
  }

  $("tab-conv").addEventListener("click", () => setPart(false));
  $("tab-hb").addEventListener("click", () => setPart(true));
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
