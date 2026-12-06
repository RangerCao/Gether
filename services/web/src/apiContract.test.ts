import { describe, expect, it } from "vitest";
import type { paths } from "./openapi";

type HasGet<P extends keyof paths> = paths[P] extends { get: unknown } ? true : false;
type HasPost<P extends keyof paths> = paths[P] extends { post: unknown } ? true : false;
type Assert<T extends true> = T;

export type _HealthGet = Assert<HasGet<"/health">>;
export type _CreateTaskPost = Assert<HasPost<"/internal/tasks">>;
export type _GetTask = Assert<HasGet<"/internal/tasks/{task_id}">>;
export type _Report = Assert<HasGet<"/internal/tasks/{task_id}/report">>;
export type _Cancel = Assert<HasPost<"/internal/tasks/{task_id}/cancel">>;
export type _Chat = Assert<HasPost<"/internal/tasks/{task_id}/chat">>;
export type _Append = Assert<HasPost<"/internal/tasks/{task_id}/append">>;

const contractPaths: (keyof paths)[] = [
  "/health",
  "/internal/tasks",
  "/internal/tasks/{task_id}",
  "/internal/tasks/{task_id}/report",
  "/internal/tasks/{task_id}/resume/stream",
  "/internal/tasks/{task_id}/cancel",
  "/internal/tasks/{task_id}/chat",
  "/internal/tasks/{task_id}/append",
];

type HealthResponse =
  paths["/health"]["get"]["responses"][200]["content"]["application/json"];

describe("OpenAPI contract", () => {
  it("keeps the endpoints the frontend depends on", () => {
    expect(contractPaths).toHaveLength(8);
    for (const path of contractPaths) {
      expect(typeof path).toBe("string");
    }
  });

  it("health response remains an object payload", () => {
    const payload: HealthResponse = { status: "ok", version: "0.1.0" };
    expect(payload.status).toBe("ok");
  });
});
