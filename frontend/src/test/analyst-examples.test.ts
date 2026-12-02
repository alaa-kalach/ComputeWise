import { describe, expect, it } from "vitest";
import { EXAMPLES } from "../pages/reports/AskAnalyst";

const TEAM_NAMES = /FYP|Research Lab|Team \d/i;

describe("the analyst's example questions", () => {
  it("give the professor three questions, including his own top-ups", () => {
    expect(EXAMPLES.professor).toHaveLength(3);
    expect(EXAMPLES.professor.some((q) => /top-ups/i.test(q))).toBe(true);
  });

  it("give the department three questions about professors and accounts, and none about top-ups", () => {
    expect(EXAMPLES.department).toHaveLength(3);
    expect(EXAMPLES.department.some((q) => /top-up/i.test(q))).toBe(false);
    expect(EXAMPLES.department.some((q) => /professor/i.test(q))).toBe(true);
    expect(EXAMPLES.department.some((q) => /account/i.test(q))).toBe(true);
  });

  it("never name a team", () => {
    for (const q of [...EXAMPLES.professor, ...EXAMPLES.department]) expect(q).not.toMatch(TEAM_NAMES);
  });
});
