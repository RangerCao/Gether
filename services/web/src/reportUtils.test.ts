import { describe, expect, it } from "vitest";
import { formatClock, splitEvidenceMarkers, stripEvidenceMarkers } from "./reportUtils";

describe("report utils", () => {
  it("strips evidence markers and markdown noise", () => {
    expect(stripEvidenceMarkers("### 结论 [ev:11111111-1111-1111-1111-111111111111] 成立")).toBe(
      "结论 成立",
    );
    expect(stripEvidenceMarkers("`code` 与 **重点**")).toBe("code 与 重点");
  });

  it("formats timeline clocks", () => {
    expect(formatClock(0)).toBe("0:00");
    expect(formatClock(75_000)).toBe("1:15");
    expect(formatClock(3_725_000)).toBe("1:02:05");
    expect(formatClock(-1000)).toBe("0:00");
  });

  it("splits citations from body text", () => {
    const id = "11111111-1111-1111-1111-111111111111";
    const parts = splitEvidenceMarkers(`结论 [ev:${id}] 继续`);
    expect(parts).toHaveLength(3);
    expect(parts[0]).toEqual({ type: "text", value: "结论 " });
    expect(parts[1]).toEqual({ type: "citation", evidenceId: id });
    expect(parts[2]).toEqual({ type: "text", value: " 继续" });
  });

  it("keeps short or malformed markers as plain text", () => {
    const parts = splitEvidenceMarkers("[ev:short] [ev:zzzzzzzz]");
    expect(parts).toEqual([{ type: "text", value: "[ev:short] [ev:zzzzzzzz]" }]);
  });

  it("handles empty input", () => {
    expect(splitEvidenceMarkers("")).toEqual([]);
    expect(stripEvidenceMarkers("   ")).toBe("");
  });
});
