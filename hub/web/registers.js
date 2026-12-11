// Registers part of the handbook view: lists with typed fields, and checks.
"use strict";
import { formatDateTime } from "/static/ds/i18n.js";

export function initRegisters(ctx) {
  const { $, el, t, api, name, open } = ctx;

  function cellText(f, v) {
    if (v === undefined || v === null || v === "") return "";
    const one = (x, typ) => (typ === "participant" ? name(x) : String(x));
    if (Array.isArray(v)) return v.map((x) => one(x, f.of)).join(", ");
    return one(v, f.type);
  }

  async function list() {
    const regs = await api("GET", "/v0/registers");
    const box = el("ul", null, "list");
    for (const r of regs) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      const text = el("span", null, "grow");
      text.append(el("strong", `${r.title} (${r.n})`), el("br"), el("span", r.about, "meta"));
      b.append(text);
      b.addEventListener("click", () => show(r.name));
      li.append(b);
      box.append(li);
    }
    const c = el("button", t("checks"), "ds-btn");
    c.type = "button";
    c.addEventListener("click", showChecks);
    open(t("registers"), "", [box, c]);
  }

  async function show(reg) {
    const r = await api("GET", `/v0/registers/${encodeURIComponent(reg)}`);
    const wrap = el("div", null, "ds-table-wrap");
    const table = el("table", null, "ds-table");
    const head = el("tr");
    head.append(el("th", t("key")));
    for (const f of r.fields) head.append(el("th", f.name));
    const thead = el("thead");
    thead.append(head);
    const tbody = el("tbody");
    for (const e of r.entries) {
      const tr = el("tr");
      const k = el("td");
      if (r.may_edit) {
        const b = el("button", e.key, "ds-btn");
        b.type = "button";
        b.addEventListener("click", () => form(r, e));
        k.append(b);
      } else {
        k.textContent = e.key;
      }
      tr.append(k);
      for (const f of r.fields) tr.append(el("td", cellText(f, e.data[f.name])));
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    const parts = [el("p", r.about), wrap];
    if (!r.entries.length) parts.push(el("p", t("noentries"), "meta"));
    if (r.may_edit) {
      const add = el("button", t("addentry"), "ds-btn");
      add.type = "button";
      add.addEventListener("click", () => form(r, null));
      parts.push(add);
    }
    open(r.title, `${t("register")} ${r.name} · ${r.class}`, parts);
  }

  function form(r, e) {
    const f = el("form", null, "stack");
    const inputs = {};
    const field = (label, id, value, long) => {
      const l = el("label", label, "ds-label");
      l.htmlFor = id;
      const i = el(long ? "textarea" : "input", null, long ? "ds-textarea" : "ds-input");
      i.id = id;
      i.value = value || "";
      f.append(l, i);
      return i;
    };
    const key = field(t("key"), "rg-key", e ? e.key : "");
    key.readOnly = Boolean(e);
    for (const x of r.fields) {
      let v = e ? e.data[x.name] : "";
      if (Array.isArray(v)) v = v.join(", ");
      const hint = x.type === "enum" ? ` (${x.options.join(", ")})` : x.type === "list" ? ` (${t("commas")})` : "";
      inputs[x.name] = field(x.name + (x.required ? " *" : "") + hint, `rg-${x.name}`, v, x.type === "longtext");
    }
    const reason = field(t("reason"), "rg-reason", "");
    const err = el("p", null, "error");
    err.setAttribute("role", "alert");
    const row = el("div", null, "row");
    const save = el("button", t("save"), "ds-btn ds-btn--primary");
    save.type = "submit";
    const cancel = el("button", t("cancel"), "ds-btn");
    cancel.type = "button";
    cancel.addEventListener("click", () => show(r.name));
    row.append(save, cancel);
    if (e) {
      const retire = el("button", t("retire"), "ds-btn");
      retire.type = "button";
      retire.addEventListener("click", () => submit(true));
      row.append(retire);
    }
    f.append(row, err);
    async function submit(retired) {
      const data = {};
      for (const x of r.fields) {
        const raw = inputs[x.name].value.trim();
        data[x.name] = x.type === "list" ? raw.split(",").map((s) => s.trim()).filter(Boolean) : raw;
      }
      try {
        await api("PUT", `/v0/registers/${encodeURIComponent(r.name)}/entries/${encodeURIComponent(key.value.trim())}`,
          { data, base_version: e ? e.version : 0, reason: reason.value, retired });
        await show(r.name);
      } catch (x) {
        err.textContent = x.message;
      }
    }
    f.addEventListener("submit", (ev) => { ev.preventDefault(); submit(false); });
    open(`${r.title}: ${e ? e.key : t("addentry")}`, e ? `${t("version")} ${e.version} · ${name(e.author)} · ${formatDateTime(e.updated_at)}` : "", [f]);
  }

  async function showChecks() {
    const items = await api("GET", "/v0/registers/checks");
    const box = el("ul", null, "list");
    for (const p of items) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      b.append(el("span", `${p.register} · ${p.key}: ${p.problem}`, "grow"));
      b.addEventListener("click", () => show(p.register));
      li.append(b);
      box.append(li);
    }
    if (!items.length) box.append(el("li", t("allgood"), "meta"));
    open(t("checks"), "", [box]);
  }

  return { list };
}
