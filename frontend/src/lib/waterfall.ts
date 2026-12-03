/**
 * The settlement waterfall in the browser, for the static demo (no server). A line-for-line port of
 * backend/app/waterfall.py, with Python's arithmetic where it differs from JavaScript's:
 *   - round(x, n) rounds the exact binary value, ties to even (JS toFixed rounds ties up)
 *   - sum() of floats is compensated (Neumaier) since Python 3.12
 * waterfall.test.ts checks it against results the Python code produced (scripts/make_waterfall_fixture.py).
 */

export type Lien = { name: string; amount: number; reduction?: number; include?: boolean; kind?: string };
export type WaterfallInput = { gross: number; fee_pct: number; expenses: number[]; liens: Lien[] };

/** x rounded to `digits` decimals as Python's round() does it: on the exact binary value, ties to even. */
export function pyFixed(x: number, digits: number): string {
  const [int, frac = ""] = Math.abs(x).toFixed(100).split(".");  // toFixed(100) is exact for these magnitudes
  const keep = frac.slice(0, digits), rest = frac.slice(digits);
  const last = Number((int + keep).slice(-1));
  const up = rest[0] > "5" || (rest[0] === "5" && (/[1-9]/.test(rest.slice(1)) || last % 2 === 1));
  let digitsStr = (BigInt(int + keep) + (up ? 1n : 0n)).toString().padStart(digits + 1, "0");
  if (digits > 0) digitsStr = `${digitsStr.slice(0, -digits)}.${digitsStr.slice(-digits)}`;
  return (x < 0 || Object.is(x, -0) ? "-" : "") + digitsStr;
}

export const pyRound = (x: number, digits: number) => Number(pyFixed(x, digits));

/** Python 3.12's sum() over floats (Neumaier compensated summation). */
export function pySum(xs: number[]): number {
  let total = 0, c = 0;
  for (const x of xs) {
    const t = total + x;
    c += Math.abs(total) >= Math.abs(x) ? (total - t) + x : (x - t) + total;
    total = t;
  }
  return c && Number.isFinite(c) ? total + c : total;
}

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));

export function compute(inp: WaterfallInput) {
  if (inp.gross < 0) throw new Error("gross must be >= 0");
  const fee_pct = clamp(inp.fee_pct, 0, 1);
  const gross = pyRound(inp.gross, 2);
  const fee = pyRound(gross * fee_pct, 2);
  const costs = pyRound(pySum(inp.expenses), 2);
  let remaining = gross - fee - costs;
  let lien_total = 0;
  const rows = inp.liens.filter((l) => l.include ?? true).map((lien, i) => {
    const red = clamp(lien.reduction ?? 0, 0, 1);
    const net = pyRound(lien.amount * (1 - red), 2);
    const paid = pyRound(clamp(remaining, 0, net), 2);
    remaining -= net;
    lien_total += net;
    const status = paid >= net - 0.005 ? "full" : paid > 0 ? "partial" : "none";
    return { name: lien.name, kind: lien.kind ?? "bill", position: i + 1, billed: pyRound(lien.amount, 2), reduction: red, net,
             saved: pyRound(lien.amount - net, 2), paid, status, covered_pct: net ? pyRound(paid / net, 4) : 1 };
  });
  const client_net = pyRound(gross - fee - costs - lien_total, 2);
  const steps: any[] = [{ label: "Gross settlement", value: gross, kind: "gross" },
                        { label: `Attorney fee (${pyFixed(fee_pct * 100, 1)}%)`, value: -fee, kind: "fee" },
                        { label: "Case costs", value: -costs, kind: "costs" }];
  steps.push(...rows.map((r) => ({ label: r.name, value: -r.net, kind: "lien", status: r.status })));
  steps.push({ label: "Client net", value: client_net, kind: "net" });
  return { gross, fee_pct, fee, costs, liens: rows, lien_total: pyRound(lien_total, 2), client_net, shortfall: client_net < 0, steps };
}

/** Smallest gross at which every included lien is fully paid (client net >= 0). */
export const breakevenGross = (fee_pct: number, costs: number, lien_total: number) =>
  fee_pct >= 1 ? null : pyRound((costs + lien_total) / (1 - fee_pct), 2);
