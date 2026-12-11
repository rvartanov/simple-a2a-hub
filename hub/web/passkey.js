// Passkeys in the browser: sign in, add, list and remove (WebAuthn).
// The server sends options as JSON (base64url); the browser needs ArrayBuffers.

const b64 = {
  toBuf(s) {
    const pad = "=".repeat((4 - (s.length % 4)) % 4);
    const bin = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(bin, (c) => c.charCodeAt(0)).buffer;
  },
  fromBuf(buf) {
    let bin = "";
    for (const b of new Uint8Array(buf)) bin += String.fromCharCode(b);
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  },
};

export const passkeysSupported = () =>
  typeof window.PublicKeyCredential === "function" && !!navigator.credentials;

function creationOptions(o) {
  if (PublicKeyCredential.parseCreationOptionsFromJSON) return PublicKeyCredential.parseCreationOptionsFromJSON(o);
  return {
    ...o,
    challenge: b64.toBuf(o.challenge),
    user: { ...o.user, id: b64.toBuf(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: b64.toBuf(c.id) })),
  };
}

function requestOptions(o) {
  if (PublicKeyCredential.parseRequestOptionsFromJSON) return PublicKeyCredential.parseRequestOptionsFromJSON(o);
  return {
    ...o,
    challenge: b64.toBuf(o.challenge),
    allowCredentials: (o.allowCredentials || []).map((c) => ({ ...c, id: b64.toBuf(c.id) })),
  };
}

function toJSON(cred) {
  if (typeof cred.toJSON === "function") return cred.toJSON();
  const r = cred.response;
  const out = { id: cred.id, rawId: b64.fromBuf(cred.rawId), type: cred.type, response: { clientDataJSON: b64.fromBuf(r.clientDataJSON) } };
  if (r.attestationObject) out.response.attestationObject = b64.fromBuf(r.attestationObject);
  if (r.authenticatorData) {
    out.response.authenticatorData = b64.fromBuf(r.authenticatorData);
    out.response.signature = b64.fromBuf(r.signature);
    if (r.userHandle) out.response.userHandle = b64.fromBuf(r.userHandle);
  }
  return out;
}

// Sign in with a passkey; resolves to the signed-in participant.
export async function signInWithPasskey(api) {
  const options = await api("POST", "/v0/session/passkey/options", {});
  const cred = await navigator.credentials.get({ publicKey: requestOptions(options) });
  return api("POST", "/v0/session/passkey", { credential: toJSON(cred) });
}

// Add a passkey for the signed-in person.
export async function addPasskey(api, name) {
  const options = await api("POST", "/v0/passkeys/options", {});
  const cred = await navigator.credentials.create({ publicKey: creationOptions(options) });
  return api("POST", "/v0/passkeys", { credential: toJSON(cred), name });
}

export const listPasskeys = (api) => api("GET", "/v0/passkeys").then((r) => r.passkeys);
export const removePasskey = (api, id) => api("DELETE", `/v0/passkeys/${encodeURIComponent(id)}`);
