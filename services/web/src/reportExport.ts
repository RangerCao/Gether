import type { ReportData } from "./api";

export type FeedbackVote = "up" | "down";

export type FeedbackRecord = {
  task_id: string;
  vote: FeedbackVote;
  created_at: string;
};

const FEEDBACK_KEY = "gether_feedback";

export function reportToMarkdown(report: ReportData, taskId: string): string {
  const lines: string[] = [];
  lines.push(`# ${report.video?.title || "Gether 研报"}`);
  lines.push("");
  if (report.video?.uploader) {
    lines.push(`> 来源：${report.video.uploader} · 任务 ${taskId}`);
    lines.push("");
  }
  for (const section of report.sections) {
    lines.push(`## ${section.title}`);
    lines.push("");
    lines.push(section.content_md.replace(/\[ev:[^\]]+\]/g, "").trim());
    lines.push("");
  }
  if (report.timeline?.length) {
    lines.push("## 内容时间轴");
    lines.push("");
    for (const item of report.timeline) {
      const total = Math.max(Math.floor(item.start_ms / 1000), 0);
      const minutes = Math.floor(total / 60);
      const seconds = total % 60;
      lines.push(`- ${minutes}:${String(seconds).padStart(2, "0")} ${item.text}`);
    }
    lines.push("");
  }
  if (report.citations?.length) {
    lines.push("## 引用");
    lines.push("");
    report.citations.forEach((citation, index) => {
      lines.push(`${index + 1}. ${citation.quote}（${citation.modality}）`);
    });
  }
  return lines.join("\n").trim() + "\n";
}

export function shareUrl(taskId: string): string {
  const url = new URL(window.location.href);
  url.searchParams.set("task", taskId);
  url.hash = "";
  return url.toString();
}

export function loadFeedback(): FeedbackRecord[] {
  try {
    const raw = window.localStorage.getItem(FEEDBACK_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? (parsed as FeedbackRecord[]) : [];
  } catch {
    return [];
  }
}

export function recordFeedback(taskId: string, vote: FeedbackVote): FeedbackRecord {
  const record: FeedbackRecord = {
    task_id: taskId,
    vote,
    created_at: new Date().toISOString(),
  };
  const all = loadFeedback().filter((item) => item.task_id !== taskId);
  all.push(record);
  try {
    window.localStorage.setItem(FEEDBACK_KEY, JSON.stringify(all));
  } catch {
    // 隐私模式下不持久化
  }
  return record;
}

export function feedbackJsonl(): string {
  return loadFeedback()
    .map((item) => JSON.stringify(item))
    .join("\n");
}

export function downloadText(filename: string, text: string, type = "text/plain"): void {
  const blob = new Blob([text], { type: `${type};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function downloadMarkdown(report: ReportData, taskId: string): void {
  downloadText(`gether-${taskId.slice(0, 8)}.md`, reportToMarkdown(report, taskId), "text/markdown");
}

export function downloadFeedbackJsonl(): void {
  downloadText("gether-feedback.jsonl", feedbackJsonl(), "application/jsonl");
}
