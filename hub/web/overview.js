// Overview: what waits for you, with actions. The list comes from the server
// (GET /v0/attention), so the web page and agents see the same thing.
"use strict";
import { formatDateTime } from "/static/ds/i18n.js";

const KIND_ICON = { decide: "!", mention: "@", task: "✓", waiting: "…" };

export function initOverview(ctx) {
  const { $, el, t, api, name, state, openConv } = ctx;
  let data = null;
  let filter = "all";

  function setBadges(total) {
    for (const id of ["ov-count", "bell-count"]) {
      const b = $(id);
      b.textContent = total ? String(total) : "";
      b.hidden = !total;
    }
    $("bell").setAttribute("aria-label", `${t("notifications")}: ${total}`);
    document.title = total ? `(${total}) Hub` : "Hub";
  }

  function label(item) {
    if (item.type === "proposal") return t("ov-proposal");
    if (item.type === "route") return t("ov-route");
    if (item.type === "conversation") return item.count > 1 ? `${item.count} ${t("ov-foryou-n")}` : t("ov-foryou");
    if (item.type === "task") return t("ov-task");
    return t("ov-waiting");
  }

  function title(item) {
    if (item.type === "proposal") return `${t("ov-change-to")} ${item.title}`;
    return item.title;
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
      $("hb-proposals").click();
      return;
    }
    card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      await api("POST", "/v0/attention/act", { item: item.id, action, ...(item.url ? { seen: item.url } : {}) });
      status.textContent = t(`ov-did-${action}`);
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
    body.append(meta, el("h3", title(item), "ov-title"));
    if (item.detail) body.append(el("p", item.detail, "ov-detail"));
    const row = el("div", null, "row ov-actions");
    const words = { accept: item.type === "task" ? "accept-task" : "approve", reject: "reject", approve: "approve", refuse: item.type === "task" ? "refuse" : "refuse-route", done: "finish", close: "ov-close", read: "ov-read", open: "ov-open" };
    item.actions.forEach((a, i) => row.append(button(t(words[a] || a), i === 0, () => act(item, a, li))));
    if (item.type === "proposal") row.append(button(t("ov-view"), false, () => act(item, "view", li)));
    if (item.conversation && !item.actions.includes("open")) row.append(button(t("ov-open"), false, () => act(item, "open", li)));
    const later = button(t("ov-later"), false, () => act(item, "later", li));
    later.classList.add("ov-later");
    row.append(later);
    body.append(row, el("p", "", "ov-status"));
    body.lastChild.setAttribute("role", "status");
    li.append(icon, body);
    return li;
  }

  function render() {
    if (!data) return;
    setBadges(data.total);
    const h = new Date().getHours();
    $("ov-hello").textContent = `${t(h < 6 ? "ov-hello-n" : h < 12 ? "ov-hello-m" : h < 18 ? "ov-hello" : "ov-hello-e")} ${state.me.name}`;
    $("ov-sub").textContent = data.total ? t("ov-sub-n").replace("{n}", data.total) : t("ov-sub-0");
    const chips = $("ov-filters");
    chips.replaceChildren();
    for (const k of ["all", "decide", "mention", "task", "waiting"]) {
      const n = k === "all" ? data.total : data.counts[k];
      if (k !== "all" && !n) continue;
      const b = el("button", `${t(`ov-f-${k}`)} ${n}`, "ds-btn ov-chip");
      b.type = "button";
      b.setAttribute("aria-pressed", String(filter === k));
      b.addEventListener("click", () => { filter = k; render(); });
      chips.append(b);
    }
    const list = $("ov-items");
    list.replaceChildren();
    const items = data.items.filter((i) => filter === "all" || i.kind === filter);
    for (const item of items) list.append(card(item));
    if (!items.length) list.append(el("li", t("ov-empty"), "ov-empty"));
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
      render();
    } catch {
      // keep the last list; the live stream reconnects and refreshes
    }
  }

  function showOverview() {
    $("ov").hidden = false;
    $("layout").hidden = true;
    for (const id of ["tab-ov", "tab-conv", "tab-hb"]) $(id).setAttribute("aria-pressed", String(id === "tab-ov"));
    refresh();
    $("ov-hello").focus();
  }

  function showMain() {
    $("ov").hidden = true;
    $("layout").hidden = false;
    $("tab-ov").setAttribute("aria-pressed", "false");
  }

  $("tab-ov").addEventListener("click", showOverview);
  $("bell").addEventListener("click", showOverview);
  // The other tabs (handled in app.js and handbook.js) leave the overview.
  $("tab-conv").addEventListener("click", showMain);
  $("tab-hb").addEventListener("click", showMain);
  $("whoami").addEventListener("click", showMain);

  let timer = null;
  return {
    refresh,
    show: showOverview,
    // A live message may change the list: refresh once things are quiet.
    nudge() { clearTimeout(timer); timer = setTimeout(refresh, 1500); },
  };
}
