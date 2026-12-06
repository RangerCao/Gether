import { act } from "react-dom/test-utils";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("ConfirmDialog", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    document.body.style.overflow = "";
  });

  it("does not render when closed", () => {
    act(() => {
      root.render(
        <ConfirmDialog open={false} title="删除？" onConfirm={() => {}} onCancel={() => {}} />,
      );
    });
    expect(container.querySelector(".confirm-dialog")).toBeNull();
  });

  it("renders title, description and handles confirm", () => {
    const onConfirm = vi.fn();
    act(() => {
      root.render(
        <ConfirmDialog
          open
          tone="danger"
          title="删除这个任务？"
          description="证据与研报会一起删除。"
          confirmLabel="确认删除"
          onConfirm={onConfirm}
          onCancel={() => {}}
        />,
      );
    });
    expect(container.textContent).toContain("删除这个任务？");
    expect(container.textContent).toContain("证据与研报会一起删除。");
    expect(document.body.style.overflow).toBe("hidden");

    const submit = container.querySelector<HTMLButtonElement>(".confirm-dialog-submit");
    expect(submit?.textContent).toBe("确认删除");
    act(() => submit?.click());
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("cancels on Escape and restores body scroll", () => {
    const onCancel = vi.fn();
    act(() => {
      root.render(<ConfirmDialog open title="删除？" onConfirm={() => {}} onCancel={onCancel} />);
    });
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(onCancel).toHaveBeenCalledTimes(1);

    act(() => root.render(<ConfirmDialog open={false} title="删除？" onConfirm={() => {}} onCancel={onCancel} />));
    expect(document.body.style.overflow).toBe("");
  });
});
