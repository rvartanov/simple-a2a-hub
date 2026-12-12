import { passkeysSupported, signInWithPasskey } from "/static/passkey.js";
// Consent page for OAuth clients. All server text goes in with textContent.
const nl = !(navigator.language || "nl").toLowerCase().startsWith("en");
const T = nl
  ? { ask: (c, w) => `Een app die zichzelf "${c}" noemt wil de hub gebruiken als ${w}. Het mag alles lezen en schrijven wat jij mag.`,
      target: (h) => `Na je keuze ga je naar: ${h}`, allow: "Toestaan", deny: "Weigeren",
      signin: "Inloggen", bad: "Dit verzoek klopt niet: ", badtoken: "Dit token werkt niet.",
      pk: "Inloggen met passkey", pkfail: "Inloggen met passkey lukte niet.", as: "Toestaan als",
      choose: "Kies wie de app wordt…", noagents: "De keuzelijst laadde niet. Ververs de pagina.",
      self: (n) => `${n} (jezelf)`,
      askAgent: (c, a) => `Een app die zichzelf "${c}" noemt wil de hub gebruiken als agent ${a}. Het krijgt alleen de rechten van ${a}, niet die van jou.`,
      asHelp: "Kies een agent om de app een eigen identiteit te geven, met alleen de rechten van die agent. De toegang loopt hoogstens 90 dagen." }
  : { ask: (c, w) => `An app that calls itself "${c}" wants to use the hub as ${w}. It may read and write everything you may.`,
      target: (h) => `After your choice you go to: ${h}`, allow: "Allow", deny: "Deny",
      signin: "Sign in", bad: "This request is not valid: ", badtoken: "This token does not work.",
      pk: "Sign in with a passkey", pkfail: "Signing in with a passkey did not work.", as: "Allow as",
      choose: "Choose who the app will be…", noagents: "The list did not load. Reload the page.",
      self: (n) => `${n} (yourself)`,
      askAgent: (c, a) => `An app that calls itself "${c}" wants to use the hub as agent ${a}. It gets only ${a}'s rights, not yours.`,
      asHelp: "Pick an agent to give the app its own identity, with only that agent's rights. Access lasts at most 90 days." };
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
    const body = { query, approve };
    if (approve && needChoice && $("as").value === "-") return;
    if (!$("as-box").hidden && $("as").value && $("as").value !== "-") body.as = $("as").value;
    const out = await call("POST", "/v0/oauth/decision", body);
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
    $("pk-signin").hidden = !passkeysSupported();
    return;
  }
  $("login-form").hidden = true;
  $("question").textContent = T.ask(info.client_name, me.name);
  $("target").textContent = T.target(info.redirect_host);
  let agents;
  try {
    agents = (await call("GET", "/v0/oauth/agents")).agents;
  } catch {
    // Never fall back to approving as yourself without a choice.
    $("error").textContent = T.noagents;
    return;
  }
  needChoice = agents.length > 0;
  if (agents.length) {
    const sel = $("as");
    sel.replaceChildren();
    const pick = document.createElement("option");
    pick.value = "-";
    pick.textContent = T.choose;
    pick.selected = true;
    pick.disabled = true;
    sel.append(pick);
    const mine = document.createElement("option");
    mine.value = "";
    mine.textContent = T.self(me.name);
    sel.append(mine);
    for (const a of agents) {
      const o = document.createElement("option");
      o.value = a.id;
      o.textContent = a.name;
      sel.append(o);
    }
    $("l-as").textContent = T.as;
    $("as-help").textContent = T.asHelp;
    $("as-box").hidden = false;
    const showQuestion = () => {
      const pick = agents.find((a) => a.id === sel.value);
      $("question").textContent = pick ? T.askAgent(info.client_name, pick.name) : T.ask(info.client_name, me.name);
    };
    sel.addEventListener("change", () => { showQuestion(); armAllow(); });
    showQuestion();
  }
  $("ask").hidden = false;
  armAllow();
}

// Against click tricks (a page that makes you double-click right where
// "Allow" appears): the button only works once this page has been visible
// and in focus for a moment.
let armTimer = null;
let needChoice = false;
function armAllow() {
  $("allow").disabled = true;
  clearTimeout(armTimer);
  if (needChoice && $("as").value === "-") return; // pick an identity first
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
$("pk-signin").addEventListener("click", async () => {
  try {
    await signInWithPasskey(call);
    $("error").textContent = "";
    start();
  } catch {
    $("error").textContent = T.pkfail;
  }
});
$("pk-signin").textContent = T.pk;
$("allow").addEventListener("click", () => decide(true));
$("deny").addEventListener("click", () => decide(false));
start();
