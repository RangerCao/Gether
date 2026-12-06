import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import ReportWorkspace from "./ReportWorkspace";
import { ConfirmDialog } from "./ConfirmDialog";
import {
  api,
  formatDuration,
  formatViews,
  type Candidate,
  type DiscoverySession,
  type Health,
  type TaskHistoryItem,
} from "./api";

type ErrorInfo = {
  code?: string;
  message: string;
  detail?: string;
  stage?: string;
  url?: string;
  failures?: { url?: string; code?: string; message?: string }[];
  taskId?: string;
};

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [question, setQuestion] = useState(
    "AI 编程工具真的能提升开发效率吗？",
  );
  const [session, setSession] = useState<DiscoverySession | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [taskId, setTaskId] = useState<string | null>(() =>
    window.localStorage.getItem("gether_task_id"),
  );
  const [taskStatus, setTaskStatus] = useState<string | null>(null);
  const [taskProgress, setTaskProgress] = useState(0);
  const [taskEvidence, setTaskEvidence] = useState(0);
  const [stageMessage, setStageMessage] = useState<string | null>(null);
  const [errorInfo, setErrorInfo] = useState<ErrorInfo | null>(null);
  const [pollKey, setPollKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [history, setHistory] = useState<TaskHistoryItem[]>([]);
  const [deleteTarget, setDeleteTarget] = useState<TaskHistoryItem | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [mode, setMode] = useState<"fast" | "quality">("fast");
  const [sourceMode, setSourceMode] = useState<"search" | "single">(() =>
    window.localStorage.getItem("gether_source_mode") === "single"
      ? "single"
      : "search",
  );
  const [singleInput, setSingleInput] = useState("");
  const [singleQuestion, setSingleQuestion] = useState("");
  const [minViews, setMinViews] = useState("");
  const [showVideoList, setShowVideoList] = useState(true);
  const autoRetried = useRef<Set<string>>(new Set());
  // 只有本次会话中新发起的任务才自动继续研报；刷新页面时不自动调用 LLM。
  const [autoReport, setAutoReport] = useState(false);

  useEffect(() => {
    const shared = new URLSearchParams(window.location.search).get("task");
    if (!shared) return;
    setTaskId(shared);
    window.localStorage.setItem("gether_task_id", shared);
    setTaskStatus("PLANNING");
    setTaskProgress(100);
    setAutoReport(false);
  }, []);

  useEffect(() => {
    api
      .health()
      .then(setHealth)
      .catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    let cancelled = false;
    api
      .listTasks()
      .then((items) => {
        if (!cancelled) setHistory(items);
      })
      .catch(() => {
        // 历史任务加载失败不阻塞主流程
      });
    return () => {
      cancelled = true;
    };
  }, [taskId, taskStatus, pollKey]);

  useEffect(() => {
    if (taskStatus === "PLANNING") {
      window.setTimeout(() => {
        document.getElementById("report")?.scrollIntoView({ behavior: "smooth" });
      }, 300);
    }
  }, [taskStatus]);

  useEffect(() => {
    if (!taskId) return;
    const controller = new AbortController();
    api
      .streamTaskEvents(
        taskId,
        (event) => {
          const status =
            typeof event.data.status === "string" ? event.data.status : null;
          const progress =
            typeof event.data.progress === "number" ? event.data.progress : null;
          const evidence =
            typeof event.data.evidence_count === "number"
              ? event.data.evidence_count
              : null;
          if (status) setTaskStatus(status);
          if (progress != null) setTaskProgress(progress);
          if (evidence != null) setTaskEvidence(evidence);
          if (event.event === "stage" || event.event === "video_parsed") {
            const message = typeof event.data.message === "string" ? event.data.message : null;
            const elapsed =
              typeof event.data.elapsed_ms === "number"
                ? event.data.elapsed_ms
                : null;
            if (message) {
              setStageMessage(
                elapsed != null ? `${message} · ${(elapsed / 1000).toFixed(1)}s` : message,
              );
            }
          }
          if (event.event === "video_failed") {
            const message = typeof event.data.message === "string" ? event.data.message : "视频解析失败";
            setStageMessage(message);
            setErrorInfo({
              code: typeof event.data.code === "string" ? event.data.code : "VIDEO_FAILED",
              message,
              detail: typeof event.data.detail === "string" ? event.data.detail : undefined,
              stage: typeof event.data.stage === "string" ? event.data.stage : "video_failed",
              url: typeof event.data.url === "string" ? event.data.url : undefined,
              taskId: taskId ?? undefined,
            });
          }
          if (event.event === "parse_failed") {
            const code = typeof event.data.code === "string" ? event.data.code : "PARSE_FAILED";
            const message = typeof event.data.message === "string" ? event.data.message : "解析失败";
            setError(`${code}：${message}`);
            setErrorInfo({
              code,
              message,
              detail: typeof event.data.detail === "string" ? event.data.detail : undefined,
              stage: typeof event.data.stage === "string" ? event.data.stage : undefined,
              failures: Array.isArray(event.data.failures) ? event.data.failures as ErrorInfo["failures"] : undefined,
              taskId: taskId ?? undefined,
            });
          }
          if (event.event === "parse_finished" || status === "PLANNING" || status === "FAILED") {
            controller.abort();
          }
        },
        controller.signal,
      )
      .catch(() => {
        // SSE 不可用时保留轮询兜底
      });
    return () => controller.abort();
  }, [taskId]);

  useEffect(() => {
    if (!taskId) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const task = await api.getTask(taskId);
        if (cancelled) return;
        setTaskStatus(task.status);
        setTaskProgress(task.progress);
        setTaskEvidence(task.evidence_count);
        if (task.status === "PENDING" || task.status === "PARSING") {
          timer = window.setTimeout(poll, 2000);
        } else if (task.status === "PLANNING") {
          setNotice("解析完成，正在自动生成大纲并生成研报。");
        } else if (task.status === "FAILED") {
          setError(task.error_message ?? "解析失败");
          setErrorInfo({
            code: task.error_code ?? "FAILED",
            message: task.error_message ?? "解析失败",
            taskId: taskId,
          });
          if (
            task.error_code === "PARSE_INTERRUPTED" &&
            !autoRetried.current.has(taskId)
          ) {
            autoRetried.current.add(taskId);
            setNotice("检测到解析中断，正在自动重试一次…");
            api
              .parseTask(taskId)
              .then(() => {
                setTaskStatus("PARSING");
                setTaskProgress(1);
                setError(null);
                setPollKey((value) => value + 1);
              })
              .catch((retryError: Error) => {
                setError(`自动重试失败：${retryError.message}`);
              });
          }
        }
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
      }
    };
    poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [taskId, pollKey]);

  const facetsById = useMemo(() => {
    const map = new Map<string, string>();
    session?.facets.forEach((facet) => map.set(facet.id, facet.label));
    return map;
  }, [session]);

  const selectedCandidates = useMemo(
    () => session?.candidates.filter((item) => selected.has(item.candidate_id)) ?? [],
    [session, selected],
  );

  async function handleDiscover(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    setTaskId(null);
    try {
      const minViewsValue = minViews.trim() ? Number(minViews) : undefined;
      const result = await api.discover(question.trim(), mode, minViewsValue);
      setSession(result);
      const autoIds = result.selected.map((item) => item.candidate_id);
      setSelected(new Set(autoIds));
      if (autoIds.length === 0) {
        setNotice("没有达到自动选片条件，请查看候选并手动选择。");
        return;
      }
      setNotice(`已按综合得分自动选择 ${autoIds.length} 个视频，正在创建解析任务…`);
      const task = await api.confirm(result.session_id, autoIds);
      setAutoReport(true);
      setTaskId(task.task_id);
      window.localStorage.setItem("gether_task_id", task.task_id);
      setTaskStatus("PARSING");
      setTaskProgress(1);
      setTaskEvidence(0);
      setStageMessage("正在启动解析…");
      setPollKey((value) => value + 1);
      setNotice("已自动提交选片并启动解析，完成后会自动生成研报。");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function toggle(candidate: Candidate) {
    if (taskId) return;
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(candidate.candidate_id)) next.delete(candidate.candidate_id);
      else next.add(candidate.candidate_id);
      return next;
    });
    setTaskId(null);
    setNotice(null);
  }

  async function handleConfirm() {    if (!session || selected.size === 0) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.confirm(session.session_id, [...selected]);
      setAutoReport(true);
      setTaskId(result.task_id);
      window.localStorage.setItem("gether_task_id", result.task_id);
      setTaskStatus("PARSING");
      setTaskProgress(1);
      setTaskEvidence(0);
      setStageMessage("正在启动解析…");
      setPollKey((value) => value + 1);
      setNotice("已自动提交选片并启动解析，完成后会自动生成研报。");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function switchMode(next: "search" | "single") {
    if (next === sourceMode) return;
    setSourceMode(next);
    window.localStorage.setItem("gether_source_mode", next);
    setShowVideoList(true);
    setSession(null);
    setSelected(new Set());
    setTaskId(null);
    setTaskStatus(null);
    setTaskProgress(0);
    setTaskEvidence(0);
    setStageMessage(null);
    setAutoReport(false);
    window.localStorage.removeItem("gether_task_id");
    setError(null);
    setErrorInfo(null);
    setNotice(null);
  }

  async function handleSingle(event: FormEvent) {
    event.preventDefault();
    const value = singleInput.trim();
    if (!value) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    setTaskId(null);
    try {
      const result = await api.createSingle(
        value,
        singleQuestion.trim() || undefined,
        mode,
      );
      setAutoReport(true);
      setTaskId(result.task_id);
      window.localStorage.setItem("gether_task_id", result.task_id);
      setTaskStatus("PARSING");
      setTaskProgress(1);
      setTaskEvidence(0);
      setStageMessage("正在启动解析…");
      setPollKey((current) => current + 1);
      setNotice(
        `已提交单视频任务：${result.video?.title || value}，解析完成后自动生成研报。`,
      );
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function openTask(item: TaskHistoryItem) {
    setAutoReport(false);
    setTaskId(item.id);
    window.localStorage.setItem("gether_task_id", item.id);
    setTaskStatus(item.status);
    setTaskProgress(item.progress);
    setTaskEvidence(item.evidence_count);
    setStageMessage(null);
    setSession(null);
    const nextMode = item.question.startsWith("单视频研报")
      ? "single"
      : "search";
    setSourceMode(nextMode);
    window.localStorage.setItem("gether_source_mode", nextMode);
    setSelected(new Set());
    setError(item.error_message ?? null);
    setNotice(
      item.status === "DONE"
        ? "已打开历史研报。"
        : item.status === "FAILED"
          ? "该任务已失败，可重新解析。"
          : "已打开历史任务。",
    );
    setPollKey((value) => value + 1);
    window.setTimeout(() => {
      document.getElementById("report")?.scrollIntoView({ behavior: "smooth" });
    }, 200);
  }

  function handleDeleteTask(item: TaskHistoryItem) {
    setDeleteTarget(item);
  }

  async function refreshHistory() {
    try {
      const items = await api.listTasks();
      setHistory(items);
    } catch {
      // 刷新失败保留本地状态，避免把已删除任务又闪回来
    }
  }

  async function confirmDeleteTask() {
    const item = deleteTarget;
    if (!item || deleteBusy) return;
    setDeleteBusy(true);
    setHistory((current) => current.filter((task) => task.id !== item.id));
    try {
      await api.deleteTask(item.id);
      if (taskId === item.id) closeTask();
      await refreshHistory();
      setNotice("任务已删除。");
    } catch (err) {
      setError((err as Error).message);
      await refreshHistory();
    } finally {
      setDeleteBusy(false);
      setDeleteTarget(null);
    }
  }

  function closeTask() {
    setTaskId(null);
    setTaskStatus(null);
    setTaskProgress(0);
    setTaskEvidence(0);
    setStageMessage(null);
    setAutoReport(false);
    setSession(null);
    setSelected(new Set());
    setError(null);
    setErrorInfo(null);
    setNotice(null);
    window.localStorage.removeItem("gether_task_id");
  }

  async function handleParse() {
    if (!taskId) return;
    setAutoReport(true);
    setBusy(true);
    setError(null);
    try {
      await api.parseTask(taskId);
      setTaskStatus("PARSING");
      setTaskProgress(1);
      setNotice("解析任务已触发，页面会自动刷新状态。");
      setPollKey((value) => value + 1);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app-shell">
      <aside className="app-sidebar">
        <div className="brand-lockup">
          <span className="brand-mark">G</span>
          <div>
            <b>Gether</b>
            <span>video research workspace</span>
          </div>
        </div>

        <div className="sidebar-context">
          <span>当前工作区</span>
          <b>视频证据研究</b>
          <small>两种研究方式，同一套证据链</small>
        </div>

        <nav className="mode-nav" aria-label="研究模式">
          <button
            type="button"
            className={`mode-link ${sourceMode === "search" ? "active" : ""}`}
            aria-current={sourceMode === "search" ? "page" : undefined}
            onClick={() => switchMode("search")}
          >
            <span className="mode-link-name">多视频研究</span>
            <span className="mode-link-desc">比较多个来源，找出共识与分歧</span>
          </button>
          <button
            type="button"
            className={`mode-link ${sourceMode === "single" ? "active" : ""}`}
            aria-current={sourceMode === "single" ? "page" : undefined}
            onClick={() => switchMode("single")}
          >
            <span className="mode-link-name">单视频研报</span>
            <span className="mode-link-desc">把一个 B站视频读成可回查的研报</span>
          </button>
        </nav>

        <div className="sidebar-recent">
          <div className="sidebar-section-head">
            <span>最近任务</span>
            <span>{history.length}</span>
          </div>
          <div className="sidebar-task-list">
            {history.length === 0 ? (
              <p className="sidebar-empty">还没有任务。</p>
            ) : (
              history.slice(0, 6).map((item) => (
                <div
                  className={`sidebar-task ${item.id === taskId ? "active" : ""}`}
                  key={item.id}
                >
                  <button
                    type="button"
                    className="sidebar-task-main"
                    onClick={() => openTask(item)}
                  >
                    <span className={`task-dot ${item.status.toLowerCase()}`} />
                    <span className="sidebar-task-body">
                      <span className="sidebar-task-title">
                        {item.question || "未命名任务"}
                      </span>
                      <span className="sidebar-task-meta">
                        {item.status} · {item.evidence_count} 证据
                      </span>
                    </span>
                  </button>
                  <button
                    type="button"
                    className="sidebar-task-delete"
                    onClick={() => void handleDeleteTask(item)}
                    aria-label={`删除任务 ${item.question || item.id}`}
                    title="删除任务"
                  >
                    删除
                  </button>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="sidebar-footer">
          <span className={`engine-status ${health ? "ok" : ""}`}>
            <i />
            {health ? "执行层在线" : "正在连接执行层"}
          </span>
          <span>v0.1</span>
        </div>
      </aside>

      <div className="app-main">
        <header className="topbar">
          <div className="breadcrumb">
            <span>工作台</span>
            <span>/</span>
            <b>{sourceMode === "search" ? "多视频研究" : "单视频研报"}</b>
          </div>
          <div className="topbar-actions">
            {taskId && <a className="nav-link" href="#report">当前任务 ↓</a>}
            <span className="topbar-version">Local workspace</span>
          </div>
        </header>

        <div className="main-content">
          {!taskId && (
          <header className="page-head">
            <div className="page-head-copy">
              <p className="page-kicker">
                {sourceMode === "search" ? "多视频研究" : "单视频研报"}
              </p>
              <h1>
                {sourceMode === "search"
                  ? "用多个视频，回答一个问题"
                  : "把一条视频，读成一份研报"}
              </h1>
              <p className="page-desc">
                {sourceMode === "search"
                  ? "输入需要比较的研究问题，系统会检索多个来源、解析长视频，并把共识与分歧整理成一份可回查的研报。"
                  : "输入 B站 BV 号或链接，直接解析原片，生成带时间轴、证据缺口和可回查引用的六段式研报。"}
              </p>
            </div>
            <div className="page-head-meta">
              <span className="page-head-count">
                {sourceMode === "search" ? "多来源" : "单条视频"}
              </span>
              <span className="page-head-note">
                {sourceMode === "search" ? "自动选片 · 证据优先" : "原片解析 · 时间轴回查"}
              </span>
            </div>
          </header>

          )}

          {!taskId && (
          <section className="mode-stage" aria-label="当前研究模式">
            <div className="process-steps">
              {(sourceMode === "search"
                ? ["提出问题", "检索与选片", "解析原片", "生成研报"]
                : ["提供视频", "解析原片", "生成研报"]
              ).map((label, index) => (
                <span
                  className={`process-step ${taskId ? "reached" : index === 0 ? "active" : ""}`}
                  key={label}
                >
                  {label}
                </span>
              ))}
            </div>

            {sourceMode === "search" ? (
              <form className="composer multi-composer" onSubmit={handleDiscover}>
                <div className="composer-head">
                  <div>
                    <b>从一个研究问题开始</b>
                    <p>系统会自动拆解问题、检索视频并选择覆盖不同立场的来源。</p>
                  </div>
                  <span className="composer-hint">快速模式默认 4 个视频</span>
                </div>
                <input
                  className="composer-question"
                  value={question}
                  onChange={(event) => setQuestion(event.target.value)}
                  placeholder="例如：AI 编程工具真的能提升开发效率吗？"
                  aria-label="研究问题"
                />
                <div className="composer-controls">
                  <label className="control-field">
                    <span>最低播放量</span>
                    <input
                      type="number"
                      min="0"
                      step="1000"
                      value={minViews}
                      onChange={(event) => setMinViews(event.target.value)}
                      placeholder="默认 8000"
                      aria-label="最低播放量"
                    />
                  </label>
                  <label className="control-field">
                    <span>解析模式</span>
                    <select
                      value={mode}
                      onChange={(event) => setMode(event.target.value as "fast" | "quality")}
                    >
                      <option value="fast">快速 · 并行研报</option>
                      <option value="quality">高质量 · 逐章审稿</option>
                    </select>
                  </label>
                  <button className="primary-action" disabled={busy || question.trim().length < 2}>
                    {busy ? "正在检索…" : "检索并生成研报"}
                  </button>
                </div>
              </form>
            ) : (
              <div className="single-layout">
                <form className="composer single-composer" onSubmit={handleSingle}>
                  <div className="composer-head">
                    <div>
                      <b>给一条视频做完整研报</b>
                      <p>固定六段式结构：结论、脉络、观点与依据、关键数据、局限、行动建议。</p>
                    </div>
                    <span className="composer-hint">支持 BV 号 / 完整链接</span>
                  </div>
                  <label className="composer-field">
                    <span>B站视频</span>
                    <input
                      value={singleInput}
                      onChange={(event) => setSingleInput(event.target.value)}
                      placeholder="BV1xx411c7mD 或 https://www.bilibili.com/video/BV…"
                      aria-label="B站视频 BV 号或链接"
                    />
                  </label>
                  <label className="composer-field">
                    <span>想确认什么（可选）</span>
                    <input
                      value={singleQuestion}
                      onChange={(event) => setSingleQuestion(event.target.value)}
                      placeholder="留空则做完整总结"
                      aria-label="针对视频的问题"
                    />
                  </label>
                  <div className="composer-controls">
                    <label className="control-field">
                      <span>解析模式</span>
                      <select
                        value={mode}
                        onChange={(event) => setMode(event.target.value as "fast" | "quality")}
                      >
                        <option value="fast">快速 · 并行写作</option>
                        <option value="quality">高质量 · 逐章审稿</option>
                      </select>
                    </label>
                    <button className="primary-action" disabled={busy || !singleInput.trim()}>
                      {busy ? "正在提交…" : "生成单视频研报"}
                    </button>
                  </div>
                </form>
                <aside className="single-outcomes">
                  <p className="outcomes-label">你会得到</p>
                  <ol>
                    <li>视频信息卡与一句话结论</li>
                    <li>按时间轴铺开的内容脉络</li>
                    <li>核心观点、依据与关键数据</li>
                    <li>论证质量、证据缺口与行动建议</li>
                  </ol>
                  <p className="outcomes-note">
                    引用可以回跳到原片时间点；不做跨视频冲突检测，单视频只做证据完整性判断。
                  </p>
                </aside>
              </div>
            )}
          </section>
          )}

          {taskId && (
            <>
              <header className="page-head task-page-head">
                <div className="page-head-copy">
                  <p className="page-kicker">
                    当前任务 · {taskStatus ?? "PENDING"}
                  </p>
                  <h1>
                    {sourceMode === "single" ? "单视频研报" : "多视频研究"}
                  </h1>
                  <p className="page-desc">
                    {stageMessage ??
                      (taskStatus === "PARSING"
                        ? "正在解析视频并建立证据链。"
                        : taskStatus === "PLANNING"
                          ? "解析完成，正在准备研报大纲。"
                          : "任务已完成，研报与证据已归档。")}
                  </p>
                </div>
                <button className="ghost-action" type="button" onClick={closeTask}>
                  返回研究入口
                </button>
              </header>
              <div className="task-progress-strip">
                <div>
                  <b>{taskStatus ?? "PENDING"}</b>
                  <span>{taskEvidence} 条证据</span>
                  {stageMessage && <span>{stageMessage}</span>}
                </div>
                <div className="task-progress-value">{taskProgress}%</div>
              </div>
            </>
          )}

      {error && (
        <div className="error-detail">
          <div className="error-detail-head">
            <b>{errorInfo?.code ?? "请求失败"}</b>
            {errorInfo?.stage && <span>阶段：{errorInfo.stage}</span>}
            {errorInfo?.taskId && <code>{errorInfo.taskId.slice(0, 8)}</code>}
          </div>
          <p>{errorInfo?.message ?? error}</p>
          {errorInfo?.detail && errorInfo.detail !== errorInfo.message && (
            <pre>{errorInfo.detail}</pre>
          )}
          {errorInfo?.url && (
            <p className="muted">
              失败视频：
              <a href={errorInfo.url} target="_blank" rel="noreferrer">
                {errorInfo.url}
              </a>
            </p>
          )}
          {errorInfo?.failures?.length ? (
            <ul>
              {errorInfo.failures.map((failure, index) => (
                <li key={index}>
                  {failure.code ?? "FAILED"}：{failure.message ?? "未知错误"}
                  {failure.url ? `（${failure.url}）` : ""}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      )}
      {notice && <p className="notice">{notice}</p>}

      {session && (
        <>
          <div className="session-head">
            <div>
              <p className="eyebrow">检索计划</p>
              <h2>{session.question}</h2>
              {session.rewritten_question && (
                <p className="muted">检索改写：{session.rewritten_question}</p>
              )}
            </div>
            <div className="session-actions">
              <button
                type="button"
                className="list-toggle"
                onClick={() => setShowVideoList((value) => !value)}
              >
                {showVideoList
                  ? "收起视频列表"
                  : `展开视频列表 · ${session.candidates.length}`}
              </button>
              <div className="session-stats">
                <span>{session.candidates.length} 个候选</span>
                <strong>{selected.size} 个已选</strong>
              </div>
            </div>
          </div>

          {session.ranking && (
            <div className="ranking-banner">
              <span className="ranking-label">{session.ranking.label}</span>
              <span>
                Score = {session.ranking.weights.m.toFixed(2)}R +{" "}
                {session.ranking.weights.n.toFixed(2)}A +{" "}
                {session.ranking.weights.p.toFixed(2)}F
              </span>
              <small>{session.ranking.reason}</small>
            </div>
          )}

          {session.negative_terms?.length ? (
            <p className="muted">
              负向词：{session.negative_terms.join("、")}
            </p>
          ) : null}

          <div className="facet-row">
            {session.facets.map((facet) => (
              <span className="facet" key={facet.id}>
                <b>{facet.label}</b>
                <small>{facet.stance}</small>
              </span>
            ))}
          </div>

          {session.sufficiency?.warnings?.length ? (
            <div className="warnings">
              <b>检索提示</b>
              <ul>
                {session.sufficiency.warnings.slice(0, 4).map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="muted">
              覆盖率 {(session.sufficiency?.coverage ?? 0) * 100}% ·{" "}
              过滤级别 {session.sufficiency?.filter?.level ?? "primary"}
            </p>
          )}

          {showVideoList && (
          <section className="candidate-list">
            {session.candidates.map((candidate) => {
              const active = selected.has(candidate.candidate_id);
              return (
                <article
                  className={`candidate ${active ? "selected" : ""}`}
                  key={candidate.candidate_id}
                >
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={active}
                      disabled={Boolean(taskId)}
                      onChange={() => toggle(candidate)}
                    />
                    <span />
                  </label>
                  <div className="candidate-body">
                    <div className="candidate-title">
                      <a href={candidate.url} target="_blank" rel="noreferrer">
                        {candidate.title}
                      </a>
                      {candidate.selected && (
                        <span className="auto-badge">自动选中</span>
                      )}
                      <span className="score">
                        {candidate.final_score.toFixed(2)}
                      </span>
                    </div>
                    <div className="candidate-meta">
                      <span>{candidate.source === "bilibili" ? "B站" : candidate.source}</span>
                      <span>{candidate.uploader ?? "未知作者"}</span>
                      <span>{formatViews(candidate.views)} 播放</span>
                      <span>{formatDuration(candidate.duration_ms)}</span>
                      <span>
                        {candidate.published_at
                          ? new Date(candidate.published_at * 1000).toLocaleDateString("zh-CN")
                          : "发布时间未知"}
                      </span>
                      <span>相关性 {candidate.relevance.toFixed(2)}</span>
                      <span>权威 {candidate.authority.toFixed(2)}</span>
                      <span>时效 {candidate.freshness.toFixed(2)}</span>
                      <span>综合 {candidate.final_score.toFixed(2)}</span>
                      {candidate.topic_score != null && (
                        <span>主题 {candidate.topic_score.toFixed(2)}</span>
                      )}
                      {candidate.metrics?.content_type && (
                        <span>{candidate.metrics.content_type}</span>
                      )}
                      {candidate.metrics?.tag_hits?.length ? (
                        <span className="tag-hit">
                          标签命中：{candidate.metrics.tag_hits.join("、")}
                        </span>
                      ) : null}
                      {candidate.topic_gate === false && (
                        <span className="reject-badge">
                          主题不匹配{candidate.rejection_reason ? ` · ${candidate.rejection_reason}` : ""}
                        </span>
                      )}
                    </div>
                    {candidate.description && (
                      <p className="candidate-desc">
                        {candidate.description.slice(0, 220)}
                        {candidate.description.length > 220 ? "…" : ""}
                      </p>
                    )}
                    <div className="candidate-facets">
                      {candidate.matched_facets.map((id) => (
                        <span key={id}>{facetsById.get(id) ?? id}</span>
                      ))}
                    </div>
                    {candidate.reason && (
                      <p className="reason">{candidate.reason}</p>
                    )}
                  </div>
                </article>
              );
            })}
          </section>
          )}

          <div className="confirm-bar">
            <div>
              {taskId ? (
                <div className="progress-cluster">
                  <div className="task-summary-head">
                    <b>{selectedCandidates.length}</b> 个视频已提交
                    <span className={`task-dot ${taskStatus?.toLowerCase() ?? ""}`} />
                  </div>
                  <div className="progress-meta">
                    <span className="progress-label">
                      {taskStatus === "PENDING" && "等待开始解析"}
                      {taskStatus === "PARSING" && "正在解析"}
                      {taskStatus === "PLANNING" && "解析完成"}
                      {taskStatus === "DONE" && "解析完成"}
                      {taskStatus === "FAILED" && "解析中断/失败，请重新解析"}
                      {!taskStatus && "准备中"}
                    </span>
                    <span className="progress-value">
                      {taskStatus === "PLANNING" ? 100 : taskProgress}%
                    </span>
                  </div>
                  <div
                    className={`progress-track ${
                      taskStatus === "PARSING" ? "active" : ""
                    } ${taskStatus === "FAILED" ? "failed" : ""}`}
                  >
                    <div
                      className="progress-fill"
                      style={{
                        width: `${
                          taskStatus === "PLANNING" ? 100 : taskProgress
                        }%`,
                      }}
                    />
                  </div>
                  <p className="progress-sub">
                    {taskEvidence} 条证据 · {taskStatus ?? "PENDING"}
                    {stageMessage ? ` · ${stageMessage}` : ""}
                  </p>
                </div>
              ) : (
                <>
                  <b>{selectedCandidates.length}</b> 个视频已按综合得分自动选中
                  <p className="muted">
                    检索完成后会自动创建任务并启动解析，无需手动确认。
                  </p>
                </>
              )}
            </div>
            <div className="confirm-actions">
              {taskId && <code>{taskId}</code>}
              {taskId && (
                <span className="task-status">
                  {taskStatus ?? "PENDING"} · {taskProgress}% · {taskEvidence} 证据
                </span>
              )}
              {taskId ? (
                taskStatus === "FAILED" ? (
                  <button onClick={handleParse} disabled={busy}>
                    重试解析
                  </button>
                ) : (
                  <span className="task-status">
                    {taskStatus === "PARSING" ? "自动解析中" : "自动流程运行中"}
                  </span>
                )
              ) : (
                <button
                  onClick={handleConfirm}
                  disabled={busy || selected.size === 0}
                >
                  {busy ? "创建中…" : "启动自动流程"}
                </button>
              )}
            </div>
          </div>
        </>
      )}

      {taskId && (
        <ReportWorkspace
          initialTaskId={taskId}
          ready={taskStatus === "PLANNING"}
          autoStart={autoReport}
          embedded
          onTaskRefresh={() => setPollKey((value) => value + 1)}
        />
      )}

          <ConfirmDialog
            open={Boolean(deleteTarget)}
            title="删除这个任务？"
            description={deleteTarget ? `「${deleteTarget.question || deleteTarget.id.slice(0, 8)}」的证据、研报与时间轴会一起删除，且不可恢复。` : undefined}
            confirmLabel="确认删除"
            cancelLabel="保留任务"
            tone="danger"
            busy={deleteBusy}
            onConfirm={() => void confirmDeleteTask()}
            onCancel={() => {
              if (!deleteBusy) setDeleteTarget(null);
            }}
          />

          <footer className="app-footer">
            <span>B站 / YouTube 视频证据 · 时间戳回链</span>
            <span>Gether · evidence-first research</span>
          </footer>
        </div>
      </div>
    </div>
  );
}
