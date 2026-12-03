import { describe, expect, it } from "vitest";
import { fmtAge, fmtMs } from "./api";

describe("status page formatting", () => {
  it("shows milliseconds with sensible precision", () => {
    expect(fmtMs(0.42)).toBe("0.4 ms");
    expect(fmtMs(37.6)).toBe("38 ms");
    expect(fmtMs(1530)).toBe("1.5 s");
    expect(fmtMs(61000)).toBe("61 s");
  });
  it("shows ages in the largest natural unit", () => {
    expect(fmtAge(null)).toBe("—");
    expect(fmtAge(45)).toBe("45 s");
    expect(fmtAge(600)).toBe("10 min");
    expect(fmtAge(7200)).toBe("2 h");
    expect(fmtAge(3 * 86400)).toBe("3 days");
  });
});
