import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  formatViews,
  reportApi,
  type AppendVideosResult,
  type Citation,
  type ChatHistoryItem,
  type OutlineSection,
  type ReportData,
  type StreamEvent,
} from "./api";
import { formatClock, splitEvidenceMarkers, stripEvidenceMarkers } from "./reportUtils";
import {
  downloadFeedbackJsonl,
  downloadMarkdown,
  recordFeedback,
  shareUrl,
  type FeedbackVote,
} from "./reportExport";

type ReportErrorInfo = {
  code?: string;
  message: string;
  detail?: string;
  stage?: string;
  retryable?: boolean;
};

type Props = {
  initialTaskId?: string | null;
  ready?: boolean;
  autoStart?: boolean;
  embedded?: boolean;
  onTaskRefresh?: () => void;
};

export default function ReportWorkspace({
  initialTaskId,
  ready = false,
  autoStart = false,
  embedded = false,
  onTaskRefresh,
}: Props) {
  const [taskId, setTaskId] = useState(initialTaskId ?? "");
  const [outlineText, setOutlineText] = useState("");
  const [hasOutline, setHasOutline] = useState(false);
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [chatMessages, setChatMessages] = useState<
    { role: "user" | "assistant"; content: string; citations?: Citation[] }[]
  >([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [chatExpanded, setChatExpanded] = useState(false);
  const [chatCitation, setChatCitation] = useState<Citation | null>(null);
  const chatRef = useRef<HTMLElement | null>(null);
  const chatInputRef = useRef<HTMLInputElement | null>(null);
  const [report, setReport] = useState<ReportData | null>(null);
  const [events, setEvents] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [generationProgress, setGenerationProgress] = useState(0);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorInfo, setErrorInfo] = useState<ReportErrorInfo | null>(null);
  const [feedbackVote, setFeedbackVote] = useState<FeedbackVote | null>(null);
  const [shareHint, setShareHint] = useState("");
  const [appendOpen, setAppendOpen] = useState(false);
  const [appendInput, setAppendInput] = useState("");
  const [appendBusy, setAppendBusy] = useState(false);
  const [appendError, setAppendError] = useState<string | null>(null);
  const [appendResult, setAppendResult] = useState<AppendVideosResult | null>(null);
  const plannedTask = useRef<string | null>(null);

  useEffect(() => {
    if (initialTaskId) setTaskId(initialTaskId);
    setGenerationProgress(0);
    setChatMessages([]);
    setChatInput("");
    setChatError(null);
    setChatExpanded(false);
    setChatCitation(null);
  }, [initialTaskId]);

  useEffect(() => {
    if (!chatExpanded) return;
    const closeOnOutside = (event: PointerEvent) => {
      if (chatRef.current && !chatRef.current.contains(event.target as Node)) {
        setChatExpanded(false);
        setChatCitation(null);
      }
    };
    document.addEventListener("pointerdown", closeOnOutside);
    return () => document.removeEventListener("pointerdown", closeOnOutside);
  }, [chatExpanded]);

  const citationNumber = useMemo(() => {
    const map = new Map<string, number>();
    return (evidenceId: string) => {
      if (!map.has(evidenceId)) map.set(evidenceId, map.size + 1);
      return map.get(evidenceId)!;
    };
  }, [report]);

  const claimsById = useMemo(() => {
    const map = new Map<string, string>();
    report?.claims.forEach((claim) => map.set(claim.claim_id, claim.text));
    return map;
  }, [report]);

  const citationsById = useMemo(() => {
    const map = new Map<string, Citation>();
    report?.citations?.forEach((citation) => map.set(citation.evidence_id, citation));
    return map;
  }, [report]);

  const isSingle = report?.kind === "single_video";
  const singleVideo = isSingle ? report?.video : undefined;

  function playWindow(item: NonNullable<ReportData["timeline"]>[number]) {
    if (!singleVideo) return;
    const firstId = item.evidence_ids[0];
    const citation = firstId ? citationsById.get(firstId) : undefined;
    setActiveCitation(
      citation ?? {
        evidence_id: `timeline-${item.index}`,
        video_id: "",
        start_ms: item.start_ms,
        end_ms: item.end_ms,
        modality: "asr",
        quote: item.text.slice(0, 140),
        url: singleVideo.url,
        source: "bilibili",
        source_video_id: singleVideo.source_video_id,
      },
    );
  }

  const summarySection = report?.sections?.[0];
  const summaryText = summarySection
    ? stripEvidenceMarkers(summarySection.content_md)
    : "";
  const summaryExcerpt =
    summaryText.length > 300 ? `${summaryText.slice(0, 300)}…` : summaryText;

  const outlineData = useMemo<OutlineSection[]>(() => {
    try {
      const parsed = JSON.parse(outlineText);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }, [outlineText]);

  function updateOutline(next: OutlineSection[]) {
    setOutlineText(JSON.stringify(next, null, 2));
  }

  function updateSection(index: number, patch: Partial<OutlineSection>) {
    updateOutline(
      outlineData.map((section, itemIndex) =>
        itemIndex === index ? { ...section, ...patch } : section,
      ),
    );
  }

  function moveSection(index: number, delta: number) {
    const target = index + delta;
    if (target < 0 || target >= outlineData.length) return;
    const next = [...outlineData];
    [next[index], next[target]] = [next[target], next[index]];
    updateOutline(next);
  }

  function removeSection(index: number) {
    updateOutline(outlineData.filter((_, itemIndex) => itemIndex !== index));
  }

  function addSection() {
    updateOutline([
      ...outlineData,
      { id: `s${outlineData.length + 1}`, title: "新章节", points: [] },
    ]);
  }

  async function handlePlan(event?: FormEvent) {
    event?.preventDefault();
    if (!taskId.trim()) return;
    setBusy(true);
    setError(null);
    setErrorInfo(null);
    setReport(null);
    setEvents([]);
    setGenerationProgress(5);
    let outline: OutlineSection[] | null = null;
    try {
      const result = await reportApi.plan(taskId.trim());
      outline = result.outline;
      setOutlineText(JSON.stringify(result.outline, null, 2));
      setHasOutline(true);
      setStatus(result.status);
      setGenerationProgress(15);
      setEvents([`大纲已生成：${result.outline.length} 章，正在自动生成研报`]);
    } catch (err) {
      const message = (err as Error).message;
      setError(message);
      setErrorInfo({ code: "REPORT_PLAN_FAILED", message, stage: "plan" });
    } finally {
      setBusy(false);
      if (outline) {
        // 用户不需要再点“确认并生成研报”。
        window.setTimeout(() => void handleGenerate(outline ?? undefined), 0);
      }
    }
  }

  useEffect(() => {
    if (!initialTaskId) return;
    let cancelled = false;
    reportApi
      .report(initialTaskId)
      .then((data) => {
        if (cancelled || !data.sections?.length) return;
        setReport(data);
        setStatus(data.status);
        setGenerationProgress(100);
      })
      .catch(() => {
        // PLANNING 任务还没有报告，交给下面的自动大纲流程
      });
    return () => {
      cancelled = true;
    };
  }, [initialTaskId]);

  useEffect(() => {
    if (!ready || !autoStart || !initialTaskId || plannedTask.current === initialTaskId) {
      return;
    }
    plannedTask.current = initialTaskId;
    void handlePlan();
    // 只有本次会话中新发起的任务才自动生成；刷新历史任务需用户确认。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, autoStart, initialTaskId]);

  async function handleGenerate(outlineOverride?: OutlineSection[]) {
    if (!taskId.trim()) return;
    let outline: OutlineSection[];
    try {
      outline = outlineOverride ?? (JSON.parse(outlineText) as OutlineSection[]);
    } catch {
      setError("大纲 JSON 无法解析，请先修正大纲。");
      return;
    }
    if (!outline.length) return;
    setBusy(true);
    setError(null);
    setErrorInfo(null);
    setEvents([]);
    setReport(null);
    setGenerationProgress(5);
    try {
      let done = false;
      try {
        await reportApi.streamResume(taskId.trim(), outline, (event: StreamEvent) => {
        const node = typeof event.data.node === "string" ? event.data.node : "";
        const progress =
          typeof event.data.progress === "number" ? event.data.progress : null;
        if (progress != null) setGenerationProgress(progress);
        if (event.event === "state") {
          const elapsed =
            typeof event.data.elapsed_ms === "number"
              ? ` · ${(event.data.elapsed_ms / 1000).toFixed(1)}s`
              : "";
          setEvents((current) => [...current, `节点：${node}${elapsed}`].slice(-12));
        } else if (event.event === "token") {
          const section = String(event.data.section_id ?? "");
          setEvents((current) => [...current, `章节 ${section} 已生成`].slice(-12));
        } else if (event.event === "conflict") {
          setEvents((current) => [...current, `发现冲突：${event.data.type}`].slice(-12));
        } else if (event.event === "error") {
          setError(String(event.data.message ?? "生成失败"));
          } else if (event.event === "done") {
            done = true;
            setStatus("DONE");
            setGenerationProgress(100);
          }
        });
      } catch (streamError) {
        if (done) throw streamError;
        setEvents((current) => [
          ...current,
          "SSE 中断，切换为同步生成",
        ].slice(-12));
        await reportApi.resume(taskId.trim(), outline);
      }
      const result = await reportApi.report(taskId.trim());
      setReport(result);
      setStatus(result.status);
      setGenerationProgress(100);
    } catch (err) {
      const message = (err as Error).message;
      setError(message);
      setErrorInfo({ code: "REPORT_FAILED", message, stage: "generate" });
    } finally {
      setBusy(false);
    }
  }

  async function handleChat(event: FormEvent) {
    event.preventDefault();
    const message = chatInput.trim();
    if (!report || !taskId.trim() || !message || chatBusy) return;
    const history: ChatHistoryItem[] = chatMessages
      .slice(-8)
      .map((item) => ({ role: item.role, content: item.content }));
    setChatInput("");
    setChatError(null);
    setChatMessages((current) => [...current, { role: "user", content: message }]);
    setChatBusy(true);
    try {
      const result = await reportApi.chat(taskId.trim(), message, history);
      setChatMessages((current) => [
        ...current,
        { role: "assistant", content: result.answer, citations: result.citations },
      ]);
    } catch (err) {
      setChatError((err as Error).message);
    } finally {
      setChatBusy(false);
    }
  }

  function collapseChat() {
    setChatExpanded(false);
    setChatCitation(null);
  }

  function renderChatAnswer(
    message: { content: string; citations?: Citation[] },
  ) {
    const citations = new Map(
      (message.citations ?? []).map((citation) => [citation.evidence_id, citation]),
    );
    const numbers = new Map<string, number>();
    const parts: (string | JSX.Element)[] = [];
    const pattern = /\[ev:([0-9a-fA-F-]{8,})\]/g;
    let cursor = 0;
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(message.content)) !== null) {
      parts.push(message.content.slice(cursor, match.index));
      const evidenceId = match[1];
      const citation = citations.get(evidenceId) ?? citationsById.get(evidenceId);
      if (!citation) {
        parts.push(match[0]);
      } else {
        if (!numbers.has(evidenceId)) numbers.set(evidenceId, numbers.size + 1);
        const number = numbers.get(evidenceId)!;
        parts.push(
          <button
            type="button"
            className="chat-cite"
            key={`${evidenceId}-${match.index}`}
            title={citation.quote}
            onClick={() => {
              setActiveCitation(citation);
              setChatCitation(citation);
            }}
          >
            [{number}] {formatClock(citation.start_ms)}
          </button>,
        );
      }
      cursor = match.index + match[0].length;
    }
    parts.push(message.content.slice(cursor));
    return parts;
  }

  async function handleAppend(event: FormEvent) {
    event.preventDefault();
    const videos = appendInput
      .split(/[\s,，、;；]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    if (!videos.length || !taskId || appendBusy) return;
    setAppendBusy(true);
    setAppendError(null);
    setAppendResult(null);
    try {
      const result = await api.appendVideos(taskId, videos);
      setAppendResult(result);
      if (result.changed) {
        setAppendInput("");
        onTaskRefresh?.();
      }
    } catch (err) {
      setAppendError((err as Error).message || "追加失败，请稍后重试");
    } finally {
      setAppendBusy(false);
    }
  }

  return (
    <section
      className={`report-workspace ${embedded ? "embedded" : ""} ${report ? "has-chat" : ""}`}
      id="report"
    >
      {!embedded && (
        <>
          <div className="session-head">
            <div>
              <p className="eyebrow">P3 · Report Workspace</p>
              <h2>研报与冲突裁决</h2>
            </div>
            <span className="muted">{status || "等待任务"}</span>
          </div>

          {initialTaskId ? (
            <div className="task-pill">
              <span>任务 {initialTaskId.slice(0, 8)}… · {status || "准备中"}</span>
              <button onClick={() => void handlePlan()} disabled={busy}>
                重新生成大纲
              </button>
            </div>
          ) : (
            <form className="discover-form" onSubmit={handlePlan}>
              <input
                value={taskId}
                onChange={(event) => setTaskId(event.target.value)}
                placeholder="粘贴已解析任务的 Task ID"
                aria-label="Task ID"
              />
              <button disabled={busy || taskId.trim().length < 8}>
                {busy ? "处理中…" : "生成大纲"}
              </button>
            </form>
          )}
        </>
      )}

      {error && (
        <div className="error-detail">
          <div className="error-detail-head">
            <b>{errorInfo?.code ?? "REPORT_FAILED"}</b>
            {errorInfo?.stage && <span>阶段：{errorInfo.stage}</span>}
            {errorInfo?.retryable && <span>可重试</span>}
          </div>
          <p>{errorInfo?.message ?? error}</p>
          {errorInfo?.detail && errorInfo.detail !== errorInfo.message && (
            <pre>{errorInfo.detail}</pre>
          )}
        </div>
      )}

      {ready && !autoStart && !hasOutline && !report && !busy && (
        <div className="report-prompt">
          <div>
            <b>解析已完成，尚未生成研报</b>
            <p>为避免刷新页面时自动消耗模型调用，继续生成需要你确认。</p>
          </div>
          <button onClick={() => void handlePlan()}>生成大纲并生成研报</button>
        </div>
      )}

      {report && summarySection && !busy ? (
        <section className="report-summary">
          <div className="report-summary-top">
            <div>
              <p className="eyebrow">研报摘要</p>
              <span className="summary-status">{status || "DONE"}</span>
            </div>
            <span className="summary-count">
              {report.sections.length} 章 · {report.claims.length} claims
            </span>
          </div>
          <h2>{summarySection.title}</h2>
          <p>{summaryExcerpt}</p>
          <a className="summary-link" href="#report-body">
            查看完整研报 ↓
          </a>
          <div className="report-actions">
            <a className="report-action" href="#report-chat">
              追问研报 ↓
            </a>
            <button
              type="button"
              className="report-action"
              onClick={() => downloadMarkdown(report, taskId)}
            >
              导出 Markdown
            </button>
            <button type="button" className="report-action" onClick={() => window.print()}>
              导出 PDF
            </button>
            <button
              type="button"
              className="report-action"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(shareUrl(taskId));
                  setShareHint("链接已复制");
                } catch {
                  setShareHint(shareUrl(taskId));
                }
              }}
            >
              复制分享链接
            </button>
            <button
              type="button"
              className="report-action"
              onClick={() => {
                setAppendOpen((value) => !value);
                setAppendError(null);
              }}
            >
              {appendOpen ? "收起追加" : "追加视频 +"}
            </button>
            {shareHint && <span className="report-action-hint">{shareHint}</span>}
          </div>
        </section>
      ) : (
        (busy || hasOutline || report) && (
          <div className={`progress-cluster report-progress ${embedded ? "inline" : ""}`}>
            <div className="progress-meta">
              <span className="progress-label">
                {busy && generationProgress >= 90
                  ? "证据裁决与冲突检测中"
                  : `研报生成${status ? ` · ${status}` : ""}`}
                {busy && generationProgress < 90 ? " · 自动生成中" : ""}
              </span>
              <span className="progress-value">{generationProgress}%</span>
            </div>
            <div className={`progress-track ${busy ? "active" : ""}`}>
              <div
                className="progress-fill"
                style={{ width: `${generationProgress}%` }}
              />
            </div>
          </div>
        )
      )}

      {appendOpen && (
        <section className="outline-box append-box">
          <div className="panel-head">
            <b>增量追加视频</b>
            <span>复用已解析素材，只解析新视频</span>
          </div>
          <p className="append-hint">
            粘贴 B站链接或 BV 号，多个用空格 / 逗号分隔（最多 8 个）。追加后任务回到解析与索引阶段，
            状态变为「待生成」后请重新生成研报；旧研报不会被自动覆盖。
          </p>
          <form className="chat-form" onSubmit={handleAppend}>
            <input
              value={appendInput}
              onChange={(event) => setAppendInput(event.target.value)}
              placeholder="BV1xx411c7mD 或 https://www.bilibili.com/video/BV..."
              aria-label="追加视频链接"
              disabled={appendBusy}
            />
            <button
              type="submit"
              disabled={appendBusy || !appendInput.trim() || !taskId}
            >
              {appendBusy ? "追加中…" : "追加"}
            </button>
          </form>
          {appendError && <p className="chat-error">{appendError}</p>}
          {appendResult && (
            <p className="report-action-hint">
              {appendResult.changed
                ? `已追加 ${appendResult.added} 个视频：复用 ${appendResult.reused} 个（${appendResult.reused_evidence} 条证据）/ 新解析 ${appendResult.to_parse} 个；正在重建索引，完成后请重新生成研报。`
                : `这些视频已在任务中（跳过 ${appendResult.already_present} 个 / 批内重复 ${appendResult.duplicate_in_batch} 个），无需追加。`}
            </p>
          )}
        </section>
      )}

      {hasOutline && (
        <div className="outline-box">
          <div className="outline-head">
            <div className="outline-head-title">
              <b>大纲编辑器</b>
              <span>默认收起，需要调整结构时再展开</span>
            </div>
            <div className="outline-actions">
              <button
                type="button"
                className="outline-toggle"
                onClick={() => setOutlineOpen((value) => !value)}
              >
                {outlineOpen ? "收起大纲" : "展开大纲"}
              </button>
              <button onClick={() => handleGenerate()} disabled={busy}>
                {busy ? "生成中…" : "重新生成研报"}
              </button>
            </div>
          </div>
          {outlineOpen && (
          <div className="outline-editor">
            {outlineData.map((section, index) => (
              <article className="outline-item" key={`${section.id}-${index}`}>
                <div className="outline-item-head">
                  <span>章节 {index + 1}</span>
                  <div>
                    <button type="button" onClick={() => moveSection(index, -1)}>↑</button>
                    <button type="button" onClick={() => moveSection(index, 1)}>↓</button>
                    <button type="button" onClick={() => removeSection(index)}>删除</button>
                  </div>
                </div>
                <input
                  value={section.title}
                  onChange={(event) => updateSection(index, { title: event.target.value })}
                  aria-label={`章节 ${index + 1} 标题`}
                />
                <textarea
                  value={section.points.join(String.fromCharCode(10))}
                  onChange={(event) =>
                    updateSection(index, {
                      points: event.target.value
                        .split(String.fromCharCode(10))
                        .map((point) => point.trim())
                        .filter(Boolean),
                    })
                  }
                  placeholder="每行一个要点"
                  aria-label={`章节 ${index + 1} 要点`}
                />
              </article>
            ))}
            <button type="button" className="outline-add" onClick={addSection}>
              + 添加章节
            </button>
            <details className="outline-json">
              <summary>高级：编辑 JSON</summary>
              <textarea
                value={outlineText}
                onChange={(event) => setOutlineText(event.target.value)}
                spellCheck={false}
              />
            </details>
          </div>
          )}
        </div>
      )}

      {events.length > 0 && (
        <div className="event-log">
          {events.map((item, index) => (
            <span key={`${item}-${index}`}>{item}</span>
          ))}
        </div>
      )}

      {report && isSingle && singleVideo && (
        <section className="video-card">
          {singleVideo.cover ? (
            <img
              src={singleVideo.cover}
              alt=""
              loading="lazy"
              referrerPolicy="no-referrer"
            />
          ) : (
            <div className="video-cover-fallback">Bilibili</div>
          )}
          <div className="video-card-body">
            <p className="eyebrow">
              单视频研报 · {singleVideo.source_video_id}
            </p>
            <h2>{singleVideo.title || "未命名视频"}</h2>
            <div className="video-meta">
              {singleVideo.uploader && <span>UP主 {singleVideo.uploader}</span>}
              {singleVideo.duration_ms ? (
                <span>{formatClock(singleVideo.duration_ms)}</span>
              ) : null}
              {singleVideo.views != null && (
                <span>{formatViews(singleVideo.views)} 播放</span>
              )}
              {singleVideo.published_at ? (
                <span>
                  {new Date(singleVideo.published_at * 1000).toLocaleDateString("zh-CN")}
                </span>
              ) : null}
            </div>
            <a
              className="nav-link"
              href={singleVideo.url}
              target="_blank"
              rel="noreferrer"
            >
              在 B 站打开原片 ↗
            </a>
          </div>
        </section>
      )}

      {report && (
        <div className="report-grid" id="report-body">
          <div className="report-main">
            {isSingle && report.timeline?.length ? (
              <section className="timeline-block">
                <div className="panel-head">
                  <b>内容脉络</b>
                  <span>{report.timeline.length} 段</span>
                </div>
                <ol className="timeline-list">
                  {report.timeline.map((item) => (
                    <li key={item.index}>
                      <button
                        type="button"
                        className="time-chip"
                        title="跳到原片该时间点"
                        onClick={() => playWindow(item)}
                      >
                        {formatClock(item.start_ms)}
                      </button>
                      <p>
                        {item.text.length > 160
                          ? `${item.text.slice(0, 160)}…`
                          : item.text}
                      </p>
                    </li>
                  ))}
                </ol>
              </section>
            ) : null}
            {report.sections.map((section) => (
              <article className="report-section" key={section.order_no}>
                <h3>{section.title}</h3>
                <pre>
                  {splitEvidenceMarkers(section.content_md).map((part, index) => {
                    if (part.type === "text") {
                      return <span key={index}>{part.value}</span>;
                    }
                    const evidenceId = part.evidenceId;
                    return (
                      <button
                        type="button"
                        className="cite"
                        key={`${evidenceId}-${index}`}
                        title={`点击查看原片：${evidenceId}`}
                        onClick={() => {
                          const citation = citationsById.get(evidenceId);
                          if (citation) setActiveCitation(citation);
                        }}
                      >
                        [{citationNumber(evidenceId)}]
                      </button>
                    );
                  })}
                </pre>
              </article>
            ))}
          </div>

          <aside className="insight-panel">
            <div className="trace-panel">
              <div className="panel-head">
                <b>Agent 轨迹</b>
                <span>{status}</span>
              </div>
              <div className="trace-list">
                {events.length === 0 ? (
                  <p className="muted">
                    {report ? "历史研报不保留本次生成轨迹。" : "等待生成事件…"}
                  </p>
                ) : (
                  events.map((item, index) => (
                    <div className="trace-item" key={`${item}-${index}`}>
                      <span className="trace-dot" />
                      <span>{item}</span>
                    </div>
                  ))
                )}
              </div>
              <div className="panel-head">
                <b>当前引用</b>
              </div>
              {activeCitation ? (
                <div className="active-citation">
                  <b>
                    {activeCitation.start_ms / 1000 < 60
                      ? `00:${String(Math.floor(activeCitation.start_ms / 1000)).padStart(2, "0")}`
                      : `${Math.floor(activeCitation.start_ms / 60000)}:${String(
                          Math.floor((activeCitation.start_ms % 60000) / 1000),
                        ).padStart(2, "0")}`}
                  </b>
                  <p>{activeCitation.quote}</p>
                  <small>{activeCitation.modality} · {activeCitation.source}</small>
                </div>
              ) : (
                <p className="muted">点击正文中的引用角标查看原片片段。</p>
              )}
            </div>
            <div className="insight-content">
              <div className="panel-head">
                <b>证据播放器</b>
              </div>
            {activeCitation ? (
              <div className="player-box">
                {activeCitation.source === "bilibili" && (
                  <iframe
                    key={`${activeCitation.evidence_id}-${activeCitation.start_ms}`}
                    src={`https://player.bilibili.com/player.html?bvid=${activeCitation.source_video_id}&t=${Math.floor(activeCitation.start_ms / 1000)}&autoplay=0`}
                    title="B站证据片段"
                    allowFullScreen
                  />
                )}
                {activeCitation.source === "youtube" && (
                  <iframe
                    key={`${activeCitation.evidence_id}-${activeCitation.start_ms}`}
                    src={`https://www.youtube.com/embed/${activeCitation.source_video_id}?start=${Math.floor(activeCitation.start_ms / 1000)}&autoplay=0`}
                    title="YouTube 证据片段"
                    allowFullScreen
                  />
                )}
                {activeCitation.source === "local" && (
                  <video
                    key={activeCitation.evidence_id}
                    src={activeCitation.url}
                    controls
                    autoPlay
                  />
                )}
                <p className="player-quote">{activeCitation.quote}</p>
                <a
                  className="nav-link"
                  href={`${activeCitation.url}${activeCitation.url.includes("?") ? "&" : "?"}t=${Math.floor(activeCitation.start_ms / 1000)}`}
                  target="_blank"
                  rel="noreferrer"
                >
                  在{activeCitation.source === "bilibili" ? "B站" : "原站"}打开该时间点
                </a>
              </div>
            ) : (
              <p className="muted">点击正文引用查看原片。</p>
            )}

            <div className="panel-head">
              <b>{isSingle ? "证据缺口" : "冲突裁决"}</b>
              <span>
                {isSingle
                  ? `${report.gaps?.length ?? 0} 条`
                  : `${report.conflicts.length} 组`}
              </span>
            </div>
            {isSingle ? (
              report.gaps?.length ? (
                report.gaps.map((gap) => (
                  <article className="gap-card" key={gap.claim_id}>
                    <p>{gap.text}</p>
                    <small>{gap.reason}</small>
                  </article>
                ))
              ) : (
                <p className="muted">
                  所有结论都绑定了可验证的原片证据。
                </p>
              )
            ) : report.conflicts.length === 0 ? (
              <p className="muted">
                未检测到 claim 级冲突。单视频任务通常不会有跨来源冲突。
              </p>
            ) : (
              report.conflicts.map((conflict) => (
                <article className="conflict-card" key={conflict.conflict_id}>
                  <div className="conflict-type">{conflict.type}</div>
                  <p>{conflict.summary}</p>
                  <div className="conflict-claims">
                    {conflict.claim_ids.map((claimId) => {
                      const claim = report.claims.find(
                        (item) => item.claim_id === claimId,
                      );
                      return (
                        <blockquote key={claimId}>
                          {claimsById.get(claimId) ?? claimId}
                          {claim && Object.keys(claim.qualifiers ?? {}).length > 0 && (
                            <div className="qualifier-row">
                              {Object.entries(claim.qualifiers).map(([key, value]) => (
                                <span className="qualifier-chip" key={`${claimId}-${key}`}>
                                  {key}: {value}
                                </span>
                              ))}
                            </div>
                          )}
                        </blockquote>
                      );
                    })}
                  </div>
                  <small>{conflict.evidence_ids.length} 条证据参与裁决</small>
                </article>
              ))
            )}

            {/* 多视频：冲突裁决之外，并列展示引用忠实度 guard 的证据缺口。
                单视频已有「证据缺口」面板，此处不重复渲染。 */}
            {!isSingle && report.gaps?.length ? (
              <>
                <div className="panel-head">
                  <b>证据缺口</b>
                  <span>{report.gaps.length} 条</span>
                </div>
                {report.gaps.map((gap) => (
                  <article className="gap-card" key={gap.claim_id}>
                    <p>{gap.text}</p>
                    <small>{gap.reason}</small>
                  </article>
                ))}
              </>
            ) : null}

            <div className="panel-head">
              <b>质量指标</b>
            </div>
            <dl className="metrics">
              <div>
                <dt>Claim</dt>
                <dd>{report.claims.length}</dd>
              </div>
              <div>
                <dt>Ledger</dt>
                <dd>{report.ledger.length}</dd>
              </div>
              <div>
                <dt>{isSingle ? "时间轴" : "冲突"}</dt>
                <dd>
                  {isSingle
                    ? (report.quality?.timeline_windows ?? report.timeline?.length ?? 0)
                    : report.conflicts.length}
                </dd>
              </div>
              {isSingle && (
                <div>
                  <dt>证据支撑率</dt>
                  <dd>{Math.round((report.quality?.support_rate ?? 0) * 100)}%</dd>
                </div>
              )}
              <div>
                <dt>未验证 claim</dt>
                <dd>
                  {report.claims.filter(
                    (claim) => !report.ledger.some((entry) => entry.claim_id === claim.claim_id && entry.verified),
                  ).length}
                </dd>
              </div>
            </dl>
            </div>
          </aside>
        </div>
      )}

      {report && (
        <section
          className={`report-chat ${chatExpanded ? "expanded" : ""}`}
          id="report-chat"
          ref={chatRef}
          onFocusCapture={() => setChatExpanded(true)}
          onBlurCapture={(event) => {
            const next = event.relatedTarget as Node | null;
            if (next && !event.currentTarget.contains(next)) {
              setChatExpanded(false);
            }
          }}
          onClick={() => {
            if (!chatExpanded) {
              setChatExpanded(true);
              window.requestAnimationFrame(() => chatInputRef.current?.focus());
            }
          }}
        >
          <div className="report-chat-head">
            <div className="chat-head-main">
              {chatExpanded && (
                <button
                  type="button"
                  className="chat-back"
                  onClick={collapseChat}
                  aria-label="返回研报"
                >
                  ← 返回研报
                </button>
              )}
              <p className="page-kicker">继续追问</p>
            </div>
          </div>
          <div className="chat-thread">
            {chatMessages.length === 0 ? (
              <p className="chat-empty">
                例如：“这个结论依赖哪些证据？”、“视频里有没有反方观点？”、“我该先看哪一段？”
              </p>
            ) : (
              chatMessages.map((item, index) => (
                <article className={`chat-message ${item.role}`} key={`${item.role}-${index}`}>
                  <span className="chat-role">
                    {item.role === "user" ? "你" : "Gether"}
                  </span>
                  <div className="chat-bubble">
                    <p>{item.role === "assistant" ? renderChatAnswer(item) : item.content}</p>
                  </div>
                </article>
              ))
            )}
            {chatBusy && (
              <div className="chat-typing">
                <span />
                <span />
                <span />
              </div>
            )}
          </div>
          {chatError && <p className="chat-error">{chatError}</p>}
          <form className="chat-form" onSubmit={handleChat}>
            <input
              ref={chatInputRef}
              value={chatInput}
              onChange={(event) => setChatInput(event.target.value)}
              placeholder="继续问这篇研报……"
              aria-label="追问研报"
              disabled={chatBusy}
              onKeyDown={(event) => {
                if (event.key === "Escape") collapseChat();
              }}
            />
            <button type="submit" disabled={chatBusy || !chatInput.trim()}>
              {chatBusy ? "回答中…" : "追问"}
            </button>
          </form>
          {chatCitation && (
            <div
              className="chat-evidence-modal"
              role="dialog"
              aria-modal="true"
              aria-label="证据片段"
              onClick={() => setChatCitation(null)}
            >
              <div
                className="chat-evidence-card"
                onClick={(event) => event.stopPropagation()}
              >
                <div className="chat-evidence-head">
                  <div>
                    <p className="page-kicker">证据片段</p>
                    <b>
                      {formatClock(chatCitation.start_ms)}–{formatClock(chatCitation.end_ms)}
                    </b>
                  </div>
                  <button
                    type="button"
                    className="chat-evidence-close"
                    onClick={() => setChatCitation(null)}
                    aria-label="关闭证据片段"
                  >
                    ×
                  </button>
                </div>
                {chatCitation.source === "bilibili" && (
                  <iframe
                    key={`${chatCitation.evidence_id}-${chatCitation.start_ms}`}
                    src={`https://player.bilibili.com/player.html?bvid=${chatCitation.source_video_id}&t=${Math.floor(chatCitation.start_ms / 1000)}&autoplay=0`}
                    title="证据片段"
                    allowFullScreen
                  />
                )}
                {chatCitation.source === "youtube" && (
                  <iframe
                    key={`${chatCitation.evidence_id}-${chatCitation.start_ms}`}
                    src={`https://www.youtube.com/embed/${chatCitation.source_video_id}?start=${Math.floor(chatCitation.start_ms / 1000)}&autoplay=0`}
                    title="证据片段"
                    allowFullScreen
                  />
                )}
                {chatCitation.source === "local" && (
                  <video
                    key={chatCitation.evidence_id}
                    src={chatCitation.url}
                    controls
                    autoPlay
                  />
                )}
                <p className="chat-evidence-quote">{chatCitation.quote}</p>
                <a
                  className="nav-link"
                  href={`${chatCitation.url}${chatCitation.url.includes("?") ? "&" : "?"}t=${Math.floor(chatCitation.start_ms / 1000)}`}
                  target="_blank"
                  rel="noreferrer"
                >
                  在{chatCitation.source === "bilibili" ? "B站" : "原站"}打开该时间点 ↗
                </a>
              </div>
            </div>
          )}
        </section>
      )}

      {report && (
        <div className="report-feedback">
          <div>
            <b>这条结论可信吗？</b>
            <p>你的反馈会写入本地评测集，导出后可回流到 eval/datasets。</p>
          </div>
          <div className="report-feedback-actions">
            <button
              type="button"
              className={`report-action ${feedbackVote === "up" ? "active" : ""}`}
              onClick={() => {
                recordFeedback(taskId, "up");
                setFeedbackVote("up");
              }}
            >
              有用
            </button>
            <button
              type="button"
              className={`report-action ${feedbackVote === "down" ? "active" : ""}`}
              onClick={() => {
                recordFeedback(taskId, "down");
                setFeedbackVote("down");
              }}
            >
              存疑
            </button>
            <button type="button" className="report-action" onClick={downloadFeedbackJsonl}>
              导出反馈 JSONL
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
