// Overview: what waits for you, with actions. The list comes from the server
// (GET /v0/attention), so the web page and agents see the same thing.
"use strict";
import { formatDateTime, formatDay } from "/static/ds/i18n.js";
import { render as renderMarkdown } from "/static/md.js";

const KIND_ICON = { decide: "!", mention: "@", task: "✓", waiting: "…" };

export function initOverview(ctx) {
  const { $, el, t, api, name, state, openConv, openProposal } = ctx;
  const fill = (key, vars) => Object.entries(vars).reduce((s, [k, v]) => s.replace(`{${k}}`, v), t(key));
  let data = null;
  let filter = "all";

  function setBadges(total) {
    for (const id of ["ov-count"]) {
      const b = $(id);
      b.textContent = total ? String(total) : "";
      b.hidden = !total;
    }
    document.title = total ? `(${total}) Hub` : "Hub";
  }

  function label(item) {
    if (item.type === "proposal") return t("ov-proposal");
    if (item.type === "route") return t("ov-route");
    if (item.type === "conversation") return item.count > 1 ? `${item.count} ${t("ov-foryou-n")}` : t("ov-foryou");
    if (item.type === "task") return t("ov-task");
    return t("ov-waiting");
  }

  // The question in plain words: what is asked of you.
  function title(item) {
    if (item.type === "proposal") {
      const key = item.new_page ? "ov-q-newpage" : item.page_class === "rules" ? "ov-q-rule" : "ov-q-page";
      return fill(key, { page: item.page_title });
    }
    if (item.type === "route") return fill("ov-q-route", { who: name(item.from), host: item.host });
    return item.title;
  }

  function links(item) {
    const urls = item.links || [];
    if (!urls.length) return null;
    const p = el("p", null, "ov-links");
    p.append(el("span", `${t("ov-source")}: `, "ov-label"));
    urls.forEach((u, i) => {
      const a = el("a", u.replace(/^https?:\/\//, "").slice(0, 60));
      a.href = u;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      if (i) p.append(", ");
      p.append(a);
    });
    return p;
  }

  // What a proposal changes, readable: the new text rendered, removed lines struck through.
  function preview(item) {
    const box = el("div", null, "ov-preview");
    if (item.added && item.added.length) {
      box.append(el("p", t(item.new_page ? "ov-newtext" : "ov-added"), "ov-label"));
      const body = el("div", null, "ds-prose ov-added");
      body.append(renderMarkdown(item.added.join("\n"), () => {}));
      box.append(body);
    }
    if (item.removed && item.removed.length) {
      box.append(el("p", t("ov-removed"), "ov-label"));
      const ul = el("ul", null, "ov-removed");
      for (const line of item.removed) if (line.trim()) ul.append(el("li", line));
      box.append(ul);
    }
    if (item.more) box.append(el("p", fill("ov-more", { n: item.more }), "meta"));
    return box;
  }

  async function act(item, action, card) {
    const status = card.querySelector(".ov-status");
    if (action === "open") {
      $("tab-conv").click();
      await openConv(item.conversation);
      return;
    }
    if (action === "view") {
      $("tab-hb").click();
      openProposal(item.ref);
      return;
    }
    card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      const [verb, when] = action.split(":");
      await api("POST", "/v0/attention/act", { item: item.id, action: verb, ...(when ? { when } : {}), ...(item.url && verb === "approve" ? { seen: item.url } : {}) });
      status.textContent = t(`ov-did-${action.replace(":", "-")}`);
      card.classList.add("ov-done");
      setTimeout(refresh, 900);
    } catch (err) {
      status.textContent = err.message;
      status.classList.add("error");
      card.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    }
  }

  function button(text, primary, onClick) {
    const b = el("button", text, primary ? "ds-btn ds-btn--primary" : "ds-btn");
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function card(item) {
    const li = el("li", null, `ov-card ov-${item.kind}`);
    const icon = el("span", KIND_ICON[item.kind], `ov-icon ov-icon-${item.kind}`);
    icon.setAttribute("aria-hidden", "true");
    const body = el("div", null, "ov-body");
    const meta = el("p", null, "ov-meta");
    meta.append(el("span", label(item), "ov-kind"), el("span", ` · ${name(item.from)} · ${formatDateTime(item.at)}`));
    if (item.later_overdue) meta.prepend(el("span", t("ov-overdue"), "badge ov-overdue"), " ");
    body.append(meta, el("h3", title(item), "ov-title"));
    if (item.type === "proposal") {
      if (item.detail) body.append(el("p", `${t("ov-why")}: ${item.detail}`, "ov-detail"));
      body.append(preview(item));
    } else if (item.type === "route") {
      body.append(el("p", fill("ov-route-detail", { kind: item.route_kind, url: item.url }), "ov-detail"));
    } else if (item.type === "waiting") {
      if (item.since) body.append(el("p", `${t("ov-since")} ${formatDay(item.since)}`, "ov-detail"));
    } else if (item.detail) {
      body.append(el("p", item.detail, "ov-detail"));
    }
    const src = links(item);
    if (src) body.append(src);
    const row = el("div", null, "row ov-actions");
    const words = { accept: item.type === "task" ? "accept-task" : "approve", reject: "reject", approve: "approve", refuse: item.type === "task" ? "refuse" : "refuse-route", done: "finish", close: "ov-close", read: "ov-read", open: "ov-open" };
    item.actions.forEach((a, i) => row.append(button(t(words[a] || a), i === 0, () => act(item, a, li))));
    if (item.type === "proposal") row.append(button(t("ov-view-full"), false, () => act(item, "view", li)));
    if (item.conversation && !item.actions.includes("open")) row.append(button(t("ov-open"), false, () => act(item, "open", li)));
    if (item.until) {
      // Set aside: say when it comes back, and offer to bring it back now.
      body.append(el("p", `${t("ov-back-at")} ${formatDateTime(item.until)}`, "ov-flag"));
      row.replaceChildren(button(t("ov-back-now"), true, () => act(item, "back", li)));
    } else if (!item.later_overdue) {
      const later = el("details", null, "ov-later");
      later.append(el("summary", t("ov-later"), "ds-btn"));
      const opts = el("div", null, "ov-later-opts");
      opts.append(button(t("ov-later-tomorrow"), false, () => act(item, "later:tomorrow", li)),
        button(t("ov-later-week"), false, () => act(item, "later:week", li)));
      later.append(opts);
      row.append(later);
    }
    body.append(row, el("p", "", "ov-status"));
    body.lastChild.setAttribute("role", "status");
    li.append(icon, body);
    return li;
  }

  function render() {
    if (!data) return;
    setBadges(data.total);
    // Conversations with something for you go first in Gesprekken.
    const counts = new Map();
    for (const it of data.items) if (it.conversation) counts.set(it.conversation, (counts.get(it.conversation) || 0) + (it.count || 1));
    for (const u of data.unread) counts.set(u.conversation, (counts.get(u.conversation) || 0) + u.count);
    for (const [cid, n] of counts) if (!state.current || state.current.id !== cid) state.unread.set(cid, Math.max(n, state.unread.get(cid) || 0));
    if (ctx.renderNav) ctx.renderNav();
    const h = new Date().getHours();
    $("ov-hello").textContent = `${t(h < 6 ? "ov-hello-n" : h < 12 ? "ov-hello-m" : h < 18 ? "ov-hello" : "ov-hello-e")} ${state.me.name}`;
    $("ov-sub").textContent = data.total ? t("ov-sub-n").replace("{n}", data.total) : t("ov-sub-0");
    const chips = $("ov-filters");
    chips.replaceChildren();
    for (const k of ["all", "decide", "mention", "task", "waiting", "later"]) {
      const n = k === "all" ? data.total : k === "later" ? data.later.length : data.counts[k];
      if (k !== "all" && !n) continue;
      const b = el("button", `${t(`ov-f-${k}`)} ${n}`, "ds-btn ov-chip");
      b.type = "button";
      b.setAttribute("aria-pressed", String(filter === k));
      b.addEventListener("click", () => { filter = k; render(); });
      chips.append(b);
    }
    const list = $("ov-items");
    list.replaceChildren();
    if (filter === "later" && !data.later.length) filter = "all";
    const items = filter === "later" ? data.later : data.items.filter((i) => filter === "all" || i.kind === filter);
    for (const item of items) list.append(card(item));
    if (!items.length) {
      const empty = el("li", null, "ov-empty");
      const fig = el("img", null, "hub-figure small");
      fig.src = "/static/icons/figure.png";
      fig.alt = "";
      empty.append(fig, el("p", t("ov-empty")));
      list.append(empty);
    }
    if (filter === "all" && data.later.length) {
      const note = el("li", null, "ov-later-note");
      const b = el("button", fill("ov-later-n", { n: data.later.length }), "ds-link-btn");
      b.type = "button";
      b.addEventListener("click", () => { filter = "later"; render(); });
      note.append(b);
      list.append(note);
    }
    const unread = $("ov-unread");
    unread.replaceChildren();
    for (const u of data.unread) {
      const li = el("li");
      const b = el("button", null, "ov-unread-btn");
      b.type = "button";
      b.append(el("span", u.title, "grow"), el("span", String(u.count), "badge unread"));
      b.addEventListener("click", () => { $("tab-conv").click(); openConv(u.conversation); });
      li.append(b);
      unread.append(li);
    }
    if (!data.unread.length) unread.append(el("li", t("ov-noother"), "meta"));
  }

  async function refresh() {
    if (!state.me) return;
    try {
      data = await api("GET", "/v0/attention");
    } catch {
      return; // keep the last list; the live stream reconnects and refreshes
    }
    render();
  }

  function showOverview() {
    $("ov").hidden = false;
    $("layout").hidden = true;
    for (const id of ["tab-ov", "tab-conv", "tab-who", "tab-hb"]) $(id).setAttribute("aria-pressed", String(id === "tab-ov"));
    refresh();
    $("ov-hello").focus();
  }

  function showMain() {
    $("ov").hidden = true;
    $("layout").hidden = false;
    $("tab-ov").setAttribute("aria-pressed", "false");
  }

  $("tab-ov").addEventListener("click", showOverview);
  // The other tabs (handled in app.js and handbook.js) leave the overview.
  $("tab-conv").addEventListener("click", showMain);
  $("tab-hb").addEventListener("click", showMain);
  $("tab-who").addEventListener("click", showMain);
  $("whoami").addEventListener("click", showMain);

  let timer = null;
  return {
    refresh,
    show: showOverview,
    // A live message may change the list: refresh once things are quiet.
    nudge() { clearTimeout(timer); timer = setTimeout(refresh, 1500); },
  };
}
