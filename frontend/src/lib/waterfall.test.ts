import { describe, expect, it } from "vitest";
import cases from "./__fixtures__/waterfall-cases.json";
import { breakevenGross, compute, pyFixed, pySum } from "./waterfall";

describe("waterfall in the browser", () => {
  it("rounds like Python: exact half-cent ties go to even, near-ties by their binary value", () => {
    expect(pyFixed(500.125, 2)).toBe("500.12");  // exact tie, 2 is even
    expect(pyFixed(0.375, 2)).toBe("0.38");      // exact tie, 8 is even
    expect(pyFixed(2.675, 2)).toBe("2.67");      // really 2.67499999...
    expect(pyFixed(-1.005, 2)).toBe("-1.00");    // really -1.00499999...
    expect(pyFixed(33.333333, 1)).toBe("33.3");
    expect(pySum(Array(37).fill(0.1))).toBe(3.7);  // naive addition gives 3.7000000000000024
  });

  it.each(cases.map((c, i) => [i, c] as const))("matches the Python backend on case %i", (_, c: any) => {
    const out: any = compute(c.input);
    out.breakeven_gross = breakevenGross(out.fee_pct, out.costs, out.lien_total);
    // compared as JSON: Python's int 0 and JavaScript's -0 are the same amount ($0), but toEqual tells them apart
    expect(JSON.parse(JSON.stringify(out))).toEqual(JSON.parse(JSON.stringify(c.output)));
  });

  it("refuses a negative settlement", () => {
    expect(() => compute({ gross: -1, fee_pct: 0.3, expenses: [], liens: [] })).toThrow();
  });
});
