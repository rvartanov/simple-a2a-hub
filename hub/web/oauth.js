"use strict";
// Consent page for OAuth clients. All server text goes in with textContent.
const nl = !(navigator.language || "nl").toLowerCase().startsWith("en");
const T = nl
  ? { ask: (c, w) => `Een app die zichzelf "${c}" noemt wil de hub gebruiken als ${w}. Het mag alles lezen en schrijven wat jij mag.`,
      target: (h) => `Na je keuze ga je naar: ${h}`, allow: "Toestaan", deny: "Weigeren",
      signin: "Inloggen", bad: "Dit verzoek klopt niet: ", badtoken: "Dit token werkt niet." }
  : { ask: (c, w) => `An app that calls itself "${c}" wants to use the hub as ${w}. It may read and write everything you may.`,
      target: (h) => `After your choice you go to: ${h}`, allow: "Allow", deny: "Deny",
      signin: "Sign in", bad: "This request is not valid: ", badtoken: "This token does not work." };
const $ = (id) => document.getElementById(id);
const query = Object.fromEntries(new URLSearchParams(location.search));

async function call(method, path, body) {
  const res = await fetch(path, {
    method, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Hub": "1" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error_description || data.message || data.error || res.status);
  return data;
}

async function decide(approve) {
  try {
    const out = await call("POST", "/v0/oauth/decision", { query, approve });
    location.href = out.redirect;
  } catch (e) {
    $("error").textContent = T.bad + e.message;
  }
}

async function start() {
  $("allow").textContent = T.allow;
  $("deny").textContent = T.deny;
  $("l-signin").textContent = T.signin;
  if (!nl) document.documentElement.lang = "en";
  let info;
  try {
    info = await call("GET", "/v0/oauth/request" + location.search);
  } catch (e) {
    $("error").textContent = T.bad + e.message;
    return;
  }
  let me;
  try {
    me = await call("GET", "/v0/me");
  } catch {
    $("login-form").hidden = false;
    return;
  }
  $("login-form").hidden = true;
  $("question").textContent = T.ask(info.client_name, me.name);
  $("target").textContent = T.target(info.redirect_host);
  $("ask").hidden = false;
  armAllow();
}

// Against click tricks (a page that makes you double-click right where
// "Allow" appears): the button only works once this page has been visible
// and in focus for a moment.
let armTimer = null;
function armAllow() {
  $("allow").disabled = true;
  clearTimeout(armTimer);
  if (document.visibilityState === "visible" && document.hasFocus()) {
    armTimer = setTimeout(() => { $("allow").disabled = false; }, 700);
  }
}
document.addEventListener("visibilitychange", armAllow);
window.addEventListener("focus", armAllow);
window.addEventListener("blur", () => { clearTimeout(armTimer); $("allow").disabled = true; });

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await call("POST", "/v0/session", { token: $("token").value.trim() });
    $("token").value = "";
    $("error").textContent = "";
    start();
  } catch {
    $("error").textContent = T.badtoken;
  }
});
$("allow").addEventListener("click", () => decide(true));
$("deny").addEventListener("click", () => decide(false));
start();
