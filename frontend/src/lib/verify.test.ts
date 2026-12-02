import nacl from "tweetnacl";
import { describe, expect, it } from "vitest";
import fixture from "./__fixtures__/signed-claim.json";
import { verifyClaim } from "./verify";

const toB64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes));

function signLocally(pkg: Record<string, string>) {
  const keys = nacl.sign.keyPair();
  const payload = JSON.stringify(pkg);
  const signature = toB64(nacl.sign.detached(new TextEncoder().encode(payload), keys.secretKey));
  return { payload, signature, publicKey: toB64(keys.publicKey), otherKey: toB64(nacl.sign.keyPair().publicKey) };
}

const pkg = { claim: "Current stage: Treatment.", case_ref: "CC-1", expires_at: "2099-01-01T00:00:00+00:00" };

describe("verifyClaim", () => {
  it("accepts a claim signed by the Python backend (UTF-8 canonical JSON)", () => {
    const r = verifyClaim(fixture.payload, fixture.signature, fixture.public_key);
    expect(r.ok).toBe(true);
    expect(r.pkg.claim).toContain("Muñoz");
  });

  it("rejects the backend's claim once a single character is changed", () => {
    const tampered = fixture.payload.replace("$1,250.00", "$7,250.00");
    expect(tampered).not.toBe(fixture.payload);
    expect(verifyClaim(tampered, fixture.signature, fixture.public_key).ok).toBe(false);
  });

  it("rejects a valid signature checked against a different firm's key", () => {
    const s = signLocally(pkg);
    expect(verifyClaim(s.payload, s.signature, s.publicKey).ok).toBe(true);
    expect(verifyClaim(s.payload, s.signature, s.otherKey).ok).toBe(false);
  });

  it("rejects an expired claim even when the signature is valid", () => {
    const s = signLocally({ ...pkg, expires_at: "2026-01-01T00:00:00+00:00" });
    expect(verifyClaim(s.payload, s.signature, s.publicKey, new Date("2025-12-31T00:00:00Z")).ok).toBe(true);
    expect(verifyClaim(s.payload, s.signature, s.publicKey, new Date("2026-01-02T00:00:00Z")).ok).toBe(false);
  });

  it("fails closed on garbage input instead of throwing", () => {
    expect(verifyClaim("not json", "%%%", "%%%")).toEqual({ ok: false, pkg: { claim: "(unreadable)" } });
  });
});
