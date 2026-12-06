import { beforeEach, describe, expect, it } from "vitest";
import type { ReportData } from "./api";
import {
  feedbackJsonl,
  loadFeedback,
  recordFeedback,
  reportToMarkdown,
  shareUrl,
} from "./reportExport";

const report = {
  task_id: "t1",
  status: "DONE",
  kind: "single_video",
  video: { title: "测试视频", uploader: "UP", source_video_id: "BV1", url: "https://b23.tv/x" },
  sections: [
    { order_no: 1, title: "结论", content_md: "这是结论 [ev:11111111-1111-1111-1111-111111111111]。", status: "DONE" },
  ],
  claims: [],
  ledger: [],
  conflicts: [],
  citations: [
    { evidence_id: "e1", video_id: "v1", start_ms: 65000, end_ms: 70000, modality: "asr", quote: "引用", url: "https://b23.tv/x" },
  ],
  timeline: [{ index: 0, start_ms: 65000, end_ms: 70000, text: "时间轴片段", evidence_ids: ["e1"] }],
} as unknown as ReportData;

describe("report export", () => {
  beforeEach(() => window.localStorage.clear());

  it("renders markdown with sections, timeline and citations", () => {
    const md = reportToMarkdown(report, "t1");
    expect(md).toContain("# 测试视频");
    expect(md).toContain("## 结论");
    expect(md).toContain("这是结论 。");
    expect(md).toContain("- 1:05 时间轴片段");
    expect(md).toContain("1. 引用（asr）");
  });

  it("builds a share URL with task parameter", () => {
    const url = shareUrl("t1");
    expect(url).toContain("task=t1");
    expect(url.startsWith("http")).toBe(true);
  });

  it("records one feedback per task and exports JSONL", () => {
    recordFeedback("t1", "up");
    recordFeedback("t1", "down");
    const all = loadFeedback();
    expect(all).toHaveLength(1);
    expect(all[0].vote).toBe("down");
    const lines = feedbackJsonl().split("\n");
    expect(lines).toHaveLength(1);
    expect(JSON.parse(lines[0]).task_id).toBe("t1");
  });
});
