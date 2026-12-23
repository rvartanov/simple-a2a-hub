// Hub web client. Plain JavaScript, no dependencies. All text from the server
// is placed with textContent, never as HTML.
"use strict";
import { formatDateTime, formatDay } from "/static/ds/i18n.js";
import { initHandbook } from "/static/handbook.js";
import { initOverview } from "/static/overview.js";
import { addPasskey, listPasskeys, passkeysSupported, removePasskey, signInWithPasskey } from "/static/passkey.js";
let overview = null;

const T = {
  nl: {
    onthispage: "Op deze pagina", "pk-or": "Of", "pk-signin": "Inloggen met passkey", profile: "Profiel", "pk-title": "Passkeys", "pk-explain": "Log in met je vingerafdruk, gezicht of pincode in plaats van een token.", "pk-name": "Naam van dit apparaat", "pk-add": "Passkey toevoegen", "pk-none": "Nog geen passkeys.", "pk-used": "laatst gebruikt", "pk-never": "nog niet gebruikt", "pk-remove": "Verwijderen", "pk-confirm": "Deze passkey verwijderen? Je wordt op dat apparaat uitgelogd.", "pk-failed": "Dat lukte niet. Probeer het nog eens, of log in met je token.", "pk-unavailable": "Passkeys werken alleen op het publieke adres van deze hub.", part_of: "Onderdeel van MegaVibe", from: "Van", updated: "Bijgewerkt", by: "door", lastchange: "Laatste wijziging", why: "Waarom", added: "Dit komt erbij", newtext: "De nieuwe tekst", removed: "Dit verdwijnt", technical: "Technische vergelijking",
    overview: "Overzicht", todo: "Te doen", menu: "menu", who: "Wie", reference: "Naslag", sections: "Onderdelen", foryou: "Met iets voor jou", archived: "Gearchiveerd", myprofile: "Mijn profiel en passkeys", notifications: "Meldingen", "ov-hello": "Goedemiddag,", "ov-hello-m": "Goedemorgen,", "ov-hello-e": "Goedenavond,", "ov-hello-n": "Goedenacht,", "ov-sub-n": "Er wacht {n} op jou.", "ov-sub-0": "Er wacht niets op jou.", "ov-f-all": "Alles", "ov-f-decide": "Beslissen", "ov-f-mention": "Aan jou", "ov-f-task": "Taken", "ov-f-waiting": "Wacht op jou", "ov-proposal": "Voorstel", "ov-route": "Wekroute", "ov-foryou": "Bericht aan jou", "ov-foryou-n": "berichten aan jou", "ov-task": "Opdracht", "ov-waiting": "Openstaand punt", "ov-change-to": "Wijziging van", "ov-view": "Bekijken", "ov-open": "Openen", "ov-read": "Gelezen", "ov-close": "Afronden", "ov-later": "Later", "accept-task": "Aannemen", "refuse-route": "Weigeren", approve: "Goedkeuren", "ov-did-accept": "Gedaan.", "ov-did-reject": "Afgewezen.", "ov-did-approve": "Goedgekeurd.", "ov-did-refuse": "Geweigerd.", "ov-did-read": "Gelezen.", "ov-did-done": "Klaar.", "ov-did-close": "Afgerond.", "ov-did-later-tomorrow": "Komt morgen om 8 uur terug.", "ov-did-later-week": "Komt over een week om 8 uur terug.", "ov-did-back": "Staat weer in je lijst.", "ov-later-tomorrow": "Tot morgen", "ov-later-week": "Tot volgende week", "ov-back-at": "Uitgesteld, komt terug op", "ov-back-now": "Nu terugzetten", "ov-f-later": "Later", "ov-later-n": "{n} uitgesteld: bekijk ze", "ov-overdue": "al een week uitgesteld", "ov-empty": "Niets dat op jou wacht.", "ov-q-rule": "Huisregel wijzigen in \u201c{page}\u201d?", "ov-q-page": "Pagina \u201c{page}\u201d wijzigen?", "ov-q-newpage": "Nieuwe pagina \u201c{page}\u201d toevoegen?", "ov-q-route": "Mag {who} gewekt worden via {host}?", "ov-route-detail": "Soort: {kind}. Adres: {url}", "ov-why": "Waarom", "ov-added": "Dit komt erbij", "ov-newtext": "De nieuwe tekst", "ov-removed": "Dit verdwijnt", "ov-more": "En nog {n} regels: zie het hele voorstel.", "ov-source": "Bron", "ov-since": "Open sinds", "ov-view-full": "Hele voorstel", "ov-unread": "Ongelezen in gesprekken", "ov-noother": "Alles gelezen.",
    skip: "Naar berichten", back: "Terug", handbook: "Handboek", registers: "Registers", register: "register", checks: "Controles", key: "Sleutel", noentries: "Nog geen regels.", addentry: "Nieuwe regel", retire: "Buiten gebruik", commas: "met komma's", allgood: "Niets te melden.", propose: "Voorstel doen", proposals: "Voorstellen", proposal: "Voorstel", openproposals: "open voorstellen", noproposals: "Geen open voorstellen.", accept: "Goedkeuren", reject: "Afwijzen", withdraw: "Intrekken", status_open: "open", status_accepted: "goedgekeurd", status_rejected: "afgewezen", status_withdrawn: "ingetrokken", log: "Logboek", kind_note: "notitie", kind_change: "wijziging", kind_decision: "besluit", kind_incident: "incident", nolog: "Nog niets in het logboek.", search: "Zoeken", newpage: "Nieuwe pagina", history: "Geschiedenis", changes: "Wijzigingen", restore: "Deze versie terugzetten", path: "Pad", text: "Tekst (Markdown)", reason: "Waarom deze wijziging?", cancel: "Annuleren", version: "versie", oldversion: "oude versie, nu", nopages: "Nog geen pagina's.", nohits: "Niets gevonden.", nochange: "Geen verschil.", firstversion: "Eerste versie.", people: "Deelnemers", "pf-domains": "Domeinen", "pf-about": "Over", "pf-contact": "Bereikbaar", "pf-about-edit": "Wie ben je en wat doe je?", "pf-contact-edit": "Hoe en wanneer ben je bereikbaar?", save: "Opslaan", edit: "Bewerken", saved: "Opgeslagen.", human: "mens", agent: "agent", since: "lid sinds", lastmsg: "laatste bericht", blocked: "geblokkeerd", nodomains: "Geen domeinen.", token: "Token", signin: "Inloggen", signout: "Uitloggen",
    conversations: "Gesprekken", newconv: "Nieuw gesprek", domain: "Domein", visibility: "Soort",
    public: "Openbaar", circle: "Besloten kring", private: "Privé", title: "Titel",
    members: "Deelnemers", start: "Starten", pick: "Kies een gesprek", invite: "Uitnodigen",
    add: "Toevoegen", message: "Bericht", kind: "Soort bericht", "k-normal": "Bericht",
    "k-question": "Vraag", "k-task": "Opdracht", assignee: "Voor", send: "Versturen",
    view: "kijken", advise: "adviseren", manage: "beheren", none: "geen laag",
    trusted: "vertrouwd", admin: "platformbeheerder", member: "lid",
    open: "open", accepted: "aangenomen", done: "klaar", refused: "geweigerd",
    accept: "Aannemen", finish: "Klaar", refuse: "Weigeren", task: "Opdracht voor",
    question: "Vraag", badtoken: "Dit token werkt niet.", badlink: "Deze link werkt niet (meer).", switch: "Je bent al ingelogd. Inloggen met deze link in plaats daarvan?", empty: "Nog geen berichten.",
    live: "live", offline: "verbinding weg, opnieuw verbinden…",
    https: "Inloggen werkt alleen via HTTPS.",
  },
  en: {
    onthispage: "On this page", "pk-or": "Or", "pk-signin": "Sign in with a passkey", profile: "Profile", "pk-title": "Passkeys", "pk-explain": "Sign in with your fingerprint, face or PIN instead of a token.", "pk-name": "Name of this device", "pk-add": "Add passkey", "pk-none": "No passkeys yet.", "pk-used": "last used", "pk-never": "not used yet", "pk-remove": "Remove", "pk-confirm": "Remove this passkey? You will be signed out on that device.", "pk-failed": "That did not work. Try again, or sign in with your token.", "pk-unavailable": "Passkeys only work at this hub's public address.", part_of: "Part of MegaVibe", from: "From", updated: "Updated", by: "by", lastchange: "Last change", why: "Why", added: "This is added", newtext: "The new text", removed: "This goes", technical: "Technical comparison",
    overview: "Overview", todo: "To do", menu: "menu", who: "People", reference: "Reference", sections: "Sections", foryou: "Something for you", archived: "Archived", myprofile: "My profile and passkeys", notifications: "Notifications", "ov-hello": "Good afternoon,", "ov-hello-m": "Good morning,", "ov-hello-e": "Good evening,", "ov-hello-n": "Hello,", "ov-sub-n": "{n} things wait for you.", "ov-sub-0": "Nothing waits for you.", "ov-f-all": "All", "ov-f-decide": "Decide", "ov-f-mention": "For you", "ov-f-task": "Tasks", "ov-f-waiting": "Waiting on you", "ov-proposal": "Proposal", "ov-route": "Wake route", "ov-foryou": "Message for you", "ov-foryou-n": "messages for you", "ov-task": "Task", "ov-waiting": "Open point", "ov-change-to": "Change to", "ov-view": "View", "ov-open": "Open", "ov-read": "Mark read", "ov-close": "Close", "ov-later": "Later", "accept-task": "Accept", "refuse-route": "Refuse", approve: "Approve", "ov-did-accept": "Done.", "ov-did-reject": "Rejected.", "ov-did-approve": "Approved.", "ov-did-refuse": "Refused.", "ov-did-read": "Read.", "ov-did-done": "Done.", "ov-did-close": "Closed.", "ov-did-later-tomorrow": "Back tomorrow at 8.", "ov-did-later-week": "Back in a week at 8.", "ov-did-back": "Back in your list.", "ov-later-tomorrow": "Until tomorrow", "ov-later-week": "Until next week", "ov-back-at": "Set aside, back on", "ov-back-now": "Bring back now", "ov-f-later": "Later", "ov-later-n": "{n} set aside: see them", "ov-overdue": "set aside for a week", "ov-empty": "Nothing waits for you.", "ov-q-rule": "Change the house rule \u201c{page}\u201d?", "ov-q-page": "Change the page \u201c{page}\u201d?", "ov-q-newpage": "Add the new page \u201c{page}\u201d?", "ov-q-route": "May {who} be woken through {host}?", "ov-route-detail": "Kind: {kind}. Address: {url}", "ov-why": "Why", "ov-added": "This is added", "ov-newtext": "The new text", "ov-removed": "This goes", "ov-more": "And {n} more lines: see the whole proposal.", "ov-source": "Source", "ov-since": "Open since", "ov-view-full": "Whole proposal", "ov-unread": "Unread in conversations", "ov-noother": "All read.",
    skip: "Skip to messages", back: "Back", handbook: "Handbook", registers: "Registers", register: "register", checks: "Checks", key: "Key", noentries: "No entries yet.", addentry: "New entry", retire: "Retire", commas: "comma separated", allgood: "Nothing to report.", propose: "Propose a change", proposals: "Proposals", proposal: "Proposal", openproposals: "open proposals", noproposals: "No open proposals.", accept: "Accept", reject: "Reject", withdraw: "Withdraw", status_open: "open", status_accepted: "accepted", status_rejected: "rejected", status_withdrawn: "withdrawn", log: "Log", kind_note: "note", kind_change: "change", kind_decision: "decision", kind_incident: "incident", nolog: "Nothing in the log yet.", search: "Search", newpage: "New page", history: "History", changes: "Changes", restore: "Restore this version", path: "Path", text: "Text (Markdown)", reason: "Why this change?", cancel: "Cancel", version: "version", oldversion: "old version, now", nopages: "No pages yet.", nohits: "Nothing found.", nochange: "No difference.", firstversion: "First version.", people: "Participants", "pf-domains": "Domains", "pf-about": "About", "pf-contact": "How to reach", "pf-about-edit": "Who are you and what do you do?", "pf-contact-edit": "How and when can people reach you?", save: "Save", edit: "Edit", saved: "Saved.", human: "human", agent: "agent", since: "member since", lastmsg: "last message", blocked: "blocked", nodomains: "No domains.", token: "Token", signin: "Sign in", signout: "Sign out",
    conversations: "Conversations", newconv: "New conversation", domain: "Domain",
    visibility: "Kind", public: "Public", circle: "Closed circle", private: "Private",
    title: "Title", members: "Participants", start: "Start", pick: "Pick a conversation",
    invite: "Invite", add: "Add", message: "Message", kind: "Message kind",
    "k-normal": "Message", "k-question": "Question", "k-task": "Task", assignee: "For",
    send: "Send", view: "view", advise: "advise", manage: "manage", none: "no layer",
    trusted: "trusted", admin: "platform admin", member: "member",
    open: "open", accepted: "accepted", done: "done", refused: "refused",
    accept: "Accept", finish: "Done", refuse: "Refuse", task: "Task for",
    question: "Question", badtoken: "This token does not work.", badlink: "This link does not work (any more).", switch: "You are already signed in. Sign in with this link instead?", empty: "No messages yet.",
    live: "live", offline: "connection lost, reconnecting…",
    https: "Signing in only works over HTTPS.",
  },
};
const LAYERS = ["none", "view", "advise", "manage"];

let lang = localStorage.getItem("hub-lang") || (navigator.language.startsWith("nl") ? "nl" : "en");
const state = { profile: null, me: null, people: new Map(), convs: [], current: null, unread: new Map(), lastSeq: 0, shown: new Set(), source: null };
const $ = (id) => document.getElementById(id);
const t = (key) => (T[lang] && T[lang][key]) || key;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function applyLang() {
  document.documentElement.lang = lang;
  $("lang").textContent = lang === "nl" ? "EN" : "NL";
  document.querySelectorAll("[data-t]").forEach((n) => { n.textContent = t(n.dataset.t); });
  $("sections").setAttribute("aria-label", t("sections"));
  if (state.me) { if (overview) overview.refresh(); renderMe(); renderNav(); renderPeople(); if (state.current) openConv(state.current.id); if (state.profile) openProfile(state.profile); }
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "X-Hub": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.message || data.error || String(res.status));
  return data;
}

function name(id) { return (state.people.get(id) || { name: id }).name; }

// Avatar: initials on a quiet disc, with a small icon for human or agent.
function avatar(id, large) {
  const p = state.people.get(id) || { name: id, kind: "agent" };
  const words = p.name.split(/\s+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[1][0] : p.name.slice(0, 2)).toUpperCase();
  const a = el("span", null, large ? "avatar large" : "avatar");
  a.setAttribute("aria-hidden", "true");
  a.append(el("span", initials), el("span", null, `kind ${p.kind === "human" ? "human" : "agent"}`));
  return a;
}

function renderMe() {
  const me = state.me;
  $("menu-btn").replaceChildren(avatar(me.id));
  $("menu-btn").setAttribute("aria-label", `${me.name} · ${t("menu")}`);
  $("whoami").textContent = t("myprofile");
}

function convButton(c) {
  const li = el("li");
  const b = el("button");
  b.type = "button";
  b.append(el("span", c.title, "grow"), el("span", t(c.visibility), "badge"));
  const n = state.unread.get(c.id) || 0;
  if (n) b.append(el("span", `${n}`, "badge unread"));
  if (state.current && state.current.id === c.id) b.setAttribute("aria-current", "true");
  b.addEventListener("click", () => openConv(c.id));
  li.append(b);
  return li;
}

// Conversations with something unread first, then the rest by domain;
// archived ones fold away at the end.
function renderNav() {
  const list = $("conversations");
  list.replaceChildren();
  const open = state.convs.filter((c) => !c.archived_at);
  const archived = state.convs.filter((c) => c.archived_at);
  const fresh = open.filter((c) => state.unread.get(c.id));
  if (fresh.length) {
    list.append(el("li", t("foryou"), "domain"));
    for (const c of fresh) list.append(convButton(c));
  }
  const byDomain = new Map();
  for (const c of open) {
    if (fresh.includes(c)) continue;
    if (!byDomain.has(c.domain)) byDomain.set(c.domain, []);
    byDomain.get(c.domain).push(c);
  }
  for (const [domain, convs] of [...byDomain].sort()) {
    list.append(el("li", domain, "domain"));
    for (const c of convs) list.append(convButton(c));
  }
  if (archived.length) {
    const li = el("li");
    const box = el("details", null, "ds-collapsible");
    if (state.current && archived.some((c) => c.id === state.current.id)) box.open = true;
    box.append(el("summary", `${t("archived")} (${archived.length})`));
    const inner = el("ul", null, "list");
    for (const c of archived) inner.append(convButton(c));
    box.append(inner);
    li.append(box);
    list.append(li);
  }
}

function renderPeople() {
  const list = $("people");
  list.replaceChildren();
  for (const p of state.people.values()) {
    if (!p.active) continue;
    const li = el("li");
    const b = el("button");
    b.type = "button";
    b.append(avatar(p.id), el("span", p.name, "grow"));
    if (state.profile === p.id) b.setAttribute("aria-current", "true");
    b.addEventListener("click", () => openProfile(p.id));
    li.append(b);
    list.append(li);
  }
}

function canEdit(p) {
  const me = state.me;
  if (p.id === me.id || me.role === "trusted") return true;
  return me.role === "admin" && p.role === "member";
}

async function openProfile(id) {
  if ($("tab-who").getAttribute("aria-pressed") !== "true") $("tab-who").click();
  const p = await api("GET", `/v0/participants/${encodeURIComponent(id)}`);
  state.profile = id;
  state.current = null;
  $("conv").hidden = true;
  $("profile").hidden = false;
  $("layout").classList.add("open");
  $("pf-avatar").replaceChildren(avatar(p.id, true));
  $("pf-name").textContent = p.name;
  const bits = [t(p.kind), t(p.role), `${t("since")} ${formatDay(p.created_at)}`];
  if (p.last_message_at) bits.push(`${t("lastmsg")} ${formatDateTime(p.last_message_at)}`);
  if (!p.active) bits.push(t("blocked"));
  $("pf-meta").textContent = bits.join(" · ");
  const doms = $("pf-domains");
  doms.replaceChildren();
  if (!p.domains.length) doms.append(el("li", t("nodomains"), "meta"));
  for (const d of p.domains) doms.append(el("li", `${d.name} · ${t(d.layer)}`, "badge"));
  $("pf-about").textContent = p.about;
  $("pf-contact").textContent = p.contact;
  const edit = canEdit(p);
  $("pf-edit").hidden = !edit;
  $("pf-edit").open = false;
  if (edit) {
    $("pf-about-in").value = p.about;
    $("pf-contact-in").value = p.contact;
    $("pf-error").textContent = "";
  }
  renderPasskeys(p);
  renderPeople();
  renderNav();
}

// Your own passkeys, on your own profile (people only).
async function renderPasskeys(p) {
  const box = $("pf-passkeys");
  box.hidden = !(p.id === state.me.id && p.kind === "human" && passkeysSupported());
  if (box.hidden) return;
  $("pk-error").textContent = "";
  const list = $("pk-list");
  list.replaceChildren();
  let keys = [];
  try {
    keys = await listPasskeys(api);
  } catch {
    $("pk-error").textContent = t("pk-unavailable");
    return;
  }
  if (!keys.length) list.append(el("li", t("pk-none"), "meta"));
  for (const k of keys) {
    const li = el("li", null, "row");
    const used = k.last_used_at ? `${t("pk-used")} ${formatDateTime(k.last_used_at)}` : t("pk-never");
    li.append(el("span", k.name), el("span", `${t("since")} ${formatDay(k.created_at)} · ${used}`, "meta"));
    const rm = el("button", t("pk-remove"), "ds-btn");
    rm.type = "button";
    rm.addEventListener("click", async () => {
      if (!confirm(t("pk-confirm"))) return;
      await removePasskey(api, k.id).catch(() => {});
      renderPasskeys(p);
    });
    li.append(rm);
    list.append(li);
  }
}

$("pk-add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("pk-error").textContent = "";
  try {
    await addPasskey(api, $("pk-name").value.trim());
    $("pk-name").value = "";
    openProfile(state.me.id);
  } catch {
    $("pk-error").textContent = t("pk-failed");
  }
});

$("pk-login").addEventListener("click", async () => {
  $("login-error").textContent = "";
  try {
    await signInWithPasskey(api);
    boot();
  } catch {
    $("login-error").textContent = t("pk-failed");
  }
});

function showConv() {
  state.profile = null;
  $("profile").hidden = true;
  $("conv").hidden = false;
  renderPeople();
}

function layerWord(m) {
  if (m.sender_role === "trusted") return t("trusted");
  return t(LAYERS[m.sender_layer] || "none");
}

// Message text with its web addresses as real links (built as DOM nodes, never as HTML).
function linkified(text) {
  const p = el("p", null, "text");
  let last = 0;
  for (const m of text.matchAll(/https?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)\]]/g)) {
    p.append(text.slice(last, m.index));
    const a = el("a", m[0]);
    a.href = m[0];
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    p.append(a);
    last = m.index + m[0].length;
  }
  p.append(text.slice(last));
  return p;
}

function renderMessage(m) {
  const li = el("li");
  li.append(avatar(m.sender));
  const body = el("div", null, m.kind === "task" ? "body task" : "body");
  li.append(body);
  const head = el("div", null, "row");
  const who = el("button", name(m.sender), "from");
  who.type = "button";
  who.addEventListener("click", () => openProfile(m.sender));
  head.append(who, el("span", layerWord(m), "badge"));
  const time = el("time", formatDateTime(m.created_at));
  time.dateTime = m.created_at;
  head.append(" ", time);
  body.append(head);
  if (m.kind === "task") {
    body.append(el("div", `${t("task")} ${name(m.assignee)} · ${t(m.status)}`, "meta"));
  } else if (m.kind === "question") {
    body.append(el("div", t("question"), "meta"));
  }
  body.append(linkified(m.text));
  if (m.kind === "task" && m.assignee === state.me.id && ["open", "accepted"].includes(m.status)) {
    const row = el("div", null, "row");
    const choices = m.status === "open" ? ["accepted", "done", "refused"] : ["done", "refused"];
    for (const s of choices) {
      const b = el("button", t({ accepted: "accept", done: "finish", refused: "refuse" }[s]));
      b.type = "button";
      b.addEventListener("click", async () => {
        try {
          await api("POST", `/v0/messages/${m.id}/status`, { status: s });
          openConv(m.conversation);
        } catch (err) {
          $("send-error").textContent = err.message;
        }
      });
      row.append(b);
    }
    body.append(row);
  }
  return li;
}

async function openConv(id) {
  const conv = state.convs.find((c) => c.id === id);
  if (!conv) return;
  showConv();
  state.current = conv;
  state.unread.delete(id);
  $("layout").classList.add("open");
  $("conv-title").textContent = conv.title;
  $("conv-meta").textContent = `${conv.domain} · ${t(conv.visibility)}`;
  const messages = await api("GET", `/v0/conversations/${id}/messages?after=0&limit=500`);
  if (!state.current || state.current.id !== id) return; // another conversation was opened
  const list = $("messages");
  list.replaceChildren();
  state.shown = new Set();
  if (!messages.length) list.append(el("li", t("empty"), "meta"));
  for (const m of messages) { state.shown.add(m.seq); list.append(renderMessage(m)); }
  list.scrollTop = list.scrollHeight;
  if (messages.length) api("POST", `/v0/conversations/${id}/read`, { up_to: messages[messages.length - 1].seq }).then(() => overview && overview.nudge()).catch(() => {});
  $("composer").hidden = false;
  fillPeople($("assignee"), conv.visibility === "public" ? null : await api("GET", `/v0/conversations/${id}/members`));
  $("invite-box").hidden = conv.visibility !== "circle";
  if (conv.visibility === "circle") fillPeople($("invite-who"), null);
  renderNav();
}

function fillPeople(select, only) {
  select.replaceChildren();
  for (const p of state.people.values()) {
    if (!p.active || (only && !only.includes(p.id))) continue;
    const o = el("option", p.name);
    o.value = p.id;
    select.append(o);
  }
}

function onLive(m) {
  state.lastSeq = Math.max(state.lastSeq, m.seq);
  if (overview && m.sender !== state.me.id) overview.nudge();
  if (state.current && m.conversation === state.current.id) {
    if (state.shown.has(m.seq)) return;
    state.shown.add(m.seq);
    api("POST", `/v0/conversations/${m.conversation}/read`, { up_to: m.seq }).catch(() => {});
    const list = $("messages");
    if (list.firstChild && list.firstChild.classList.contains("meta")) list.replaceChildren();
    list.append(renderMessage(m));
    list.scrollTop = list.scrollHeight;
  } else {
    state.unread.set(m.conversation, (state.unread.get(m.conversation) || 0) + 1);
    if (!state.convs.some((c) => c.id === m.conversation)) refreshConvs();
    renderNav();
  }
}

function setLive(ok) {
  $("live").textContent = ok ? t("live") : t("offline");
}

function connectLive() {
  if (state.source) state.source.close();
  const source = new EventSource(`/v0/stream?after=${state.lastSeq}`);
  state.source = source;
  source.addEventListener("open", () => setLive(true));
  source.addEventListener("message", (e) => onLive(JSON.parse(e.data)));
  // "end": signed out, token revoked or blocked. Check who we are again.
  source.addEventListener("end", () => { source.close(); boot(); });
  source.addEventListener("error", () => {
    setLive(false);
    if (source.readyState === EventSource.CLOSED) setTimeout(boot, 3000);
  });
}

async function refreshConvs() {
  state.convs = await api("GET", "/v0/conversations");
  renderNav();
}

async function boot() {
  try {
    state.me = await api("GET", "/v0/me");
  } catch {
    if (state.source) state.source.close();
    state.me = null;
    $("login").hidden = false;
    $("app").hidden = true;
    $("pk-login-box").hidden = !passkeysSupported() || location.protocol !== "https:";
    if (location.protocol !== "https:" && !["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
      $("login-error").textContent = t("https");
    }
    return;
  }
  $("login").hidden = true;
  $("app").hidden = false;
  const people = await api("GET", "/v0/participants");
  state.people = new Map(people.map((p) => [p.id, p]));
  const domains = await api("GET", "/v0/domains");
  const ds = $("nc-domain");
  ds.replaceChildren();
  for (const d of domains) {
    const o = el("option", `${d.name} (${t(d.layer)})`);
    o.value = d.name;
    ds.append(o);
  }
  fillPeople($("nc-members"), null);
  renderPeople();
  await refreshConvs();
  // Start the live stream after the newest message that exists now.
  state.lastSeq = state.me.last_seq || 0;
  renderMe();
  connectLive();
  overview.show();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("POST", "/v0/session", { token: $("token").value.trim() });
    $("token").value = "";
    $("login-error").textContent = "";
    boot();
  } catch {
    $("login-error").textContent = t("badtoken");
  }
});

$("signout").addEventListener("click", async () => {
  await api("DELETE", "/v0/session").catch(() => {});
  location.reload();
});

$("back").addEventListener("click", () => {
  $("layout").classList.remove("open");
  state.current = null;
  renderNav();
});

$("pf-back").addEventListener("click", () => {
  $("layout").classList.remove("open");
  showConv();
  renderNav();
});

// Wie opens on your own profile on a wide screen; on a phone the list comes first.
$("tab-who").addEventListener("click", () => {
  if (!state.profile && state.me && window.innerWidth > 600) openProfile(state.me.id);
});

$("whoami").addEventListener("click", () => { $("menu").open = false; openProfile(state.me.id); });

$("pf-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = state.profile;
  const path = id === state.me.id ? "/v0/profile" : `/v0/participants/${encodeURIComponent(id)}/profile`;
  try {
    await api("PUT", path, { about: $("pf-about-in").value, contact: $("pf-contact-in").value });
    await openProfile(id);
  } catch (err) {
    $("pf-error").textContent = err.message;
  }
});

$("lang").addEventListener("click", () => {
  lang = lang === "nl" ? "en" : "nl";
  localStorage.setItem("hub-lang", lang);
  applyLang();
  $("menu").open = false;
});

$("kind").addEventListener("change", () => {
  const task = $("kind").value === "task";
  $("assignee").hidden = !task;
  document.querySelector("label[for=assignee]").hidden = !task;
});

$("composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { text: $("text").value, kind: $("kind").value };
  if (body.kind === "task") body.assignee = $("assignee").value;
  try {
    await api("POST", `/v0/conversations/${state.current.id}/messages`, body);
    $("text").value = "";
    $("send-error").textContent = "";
  } catch (err) {
    $("send-error").textContent = err.message;
  }
});

$("text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("composer").requestSubmit();
});

$("new-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const vis = $("nc-vis").value;
  const members = vis === "public" ? [] : [...$("nc-members").selectedOptions].map((o) => o.value);
  try {
    const conv = await api("POST", "/v0/conversations", {
      domain: $("nc-domain").value, visibility: vis,
      title: $("nc-title").value, members,
    });
    $("new-error").textContent = "";
    $("nc-title").value = "";
    $("new-conv").open = false;
    await refreshConvs();
    openConv(conv.id);
  } catch (err) {
    $("new-error").textContent = err.message;
  }
});

$("invite-btn").addEventListener("click", async () => {
  try {
    await api("POST", `/v0/conversations/${state.current.id}/members`, { participant: $("invite-who").value });
    openConv(state.current.id);
  } catch (err) {
    $("send-error").textContent = err.message;
  }
});

// A secret link carries the token after "#join=". The part after "#" never
// reaches the server or its logs; we trade it for a session and wipe it from
// the address bar and history at once.
async function joinFromLink() {
  const m = location.hash.match(/^#join=(hub_[A-Za-z0-9_-]{20,})$/);
  if (!m) return;
  history.replaceState(null, "", location.pathname + location.search);
  try {
    const current = await api("GET", "/v0/me");
    // Already signed in: do not swap accounts behind the person's back.
    if (!confirm(t("switch"))) return;
    void current;
  } catch {
    // not signed in: go on
  }
  try {
    await api("POST", "/v0/session", { token: m[1] });
  } catch {
    $("login-error").textContent = t("badlink");
  }
}

const hbApi = initHandbook({ $, el, t, api, name, state });
overview = initOverview({ $, el, t, api, name, state, openConv, renderNav, openProposal: hbApi.openProposal });
applyLang();
joinFromLink().finally(boot);
