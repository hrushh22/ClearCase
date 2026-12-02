import nacl from "tweetnacl";

export type VerifiedClaim = { ok: boolean; pkg: any };

const b64 = (s: string) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

/**
 * Verify one claim's Ed25519 signature against the firm's public key, in the browser.
 * The payload is checked byte-for-byte as the server signed it (UTF-8 canonical JSON), then for expiry.
 */
export function verifyClaim(payload: string, signature: string, publicKey: string, now: Date = new Date()): VerifiedClaim {
  try {
    const pkg = JSON.parse(payload);
    const ok = nacl.sign.detached.verify(new TextEncoder().encode(payload), b64(signature), b64(publicKey));
    const fresh = !pkg.expires_at || new Date(pkg.expires_at) > now;
    return { ok: ok && fresh, pkg };
  } catch {
    return { ok: false, pkg: { claim: "(unreadable)" } };
  }
}
