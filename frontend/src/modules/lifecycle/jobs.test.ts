import { describe, expect, it } from "vitest";
import { jobStatusLabel, lockTime, needsPerson, operatorTask, type Job, type JobStep } from "./jobs";

const step = (over: Partial<JobStep>): JobStep =>
  ({ key: "a", seq: 3, kind: "auto", status: "waiting", requires_confirm: false, confirmed_at: null, ...over }) as JobStep;
const job = (s: JobStep, status: Job["status"] = "waiting") => ({ status, current_step: s.key, steps: [s] });

describe("jobStatusLabel", () => {
  it("says what a waiting job waits for and at which step", () => {
    expect(jobStatusLabel(job(step({ status: "verify" })))).toBe("Chờ Operator kiểm tra bước 3");
    expect(jobStatusLabel(job(step({ requires_confirm: true })))).toBe("Chờ nhập lại Mã NV ở bước 3");
    expect(jobStatusLabel(job(step({ kind: "manual" })))).toBe("Chờ Operator thực hiện bước 3");
    expect(jobStatusLabel(job(step({})))).toBe("Chờ hệ thống ở bước 3");
  });
  it("falls back to the plain job status", () => {
    expect(jobStatusLabel(job(step({}), "failed"))).toBe("Lỗi");
    expect(jobStatusLabel({ status: "waiting", current_step: null, steps: [] })).toBe("Chờ xử lý");
  });
});

describe("operatorTask", () => {
  it("tells the operator what to do, or that nothing is needed", () => {
    expect(operatorTask(job(step({ status: "verify", title: "Gán tài sản" })))).toEqual({ act: true, text: expect.stringMatching(/^Bạn cần: kiểm tra kết quả bước 3 “Gán tài sản”/) });
    expect(operatorTask(job(step({ kind: "manual" }))).act).toBe(true);
    expect(operatorTask(job(step({ status: "failed" }), "failed")).text).toMatch(/Chạy lại bước/);
    expect(operatorTask({ ...job(step({ status: "in_progress" }), "running"), stalled_minutes: 30 }).act).toBe(false);
    expect(operatorTask(job(step({ status: "in_progress" }), "running"))).toEqual({ act: false, text: expect.stringMatching(/^Không cần làm gì/) });
  });
});

describe("title_change kind", () => {
  it("is labelled, gets a Job button and is listed with the Job workflows", async () => {
    const { JOB_KIND_LABEL, JOB_WORKFLOWS, WORKFLOW_LABEL } = await import("./jobs");
    const { KIND_LABEL } = await import("./labels");
    const { prepItems } = await import("./MyJobs");
    expect(KIND_LABEL.title_change).toBe("Đổi chức danh");
    expect("title_change" in JOB_KIND_LABEL).toBe(true); // drives the "Tạo Job …" button
    expect(`Tạo Job ${JOB_KIND_LABEL.title_change}`).toBe("Tạo Job đổi chức danh");
    expect(JOB_WORKFLOWS.split(",")).toContain("lifecycle.title_change");
    expect(WORKFLOW_LABEL["lifecycle.title_change"]).toBe("Đổi chức danh");
    const items = prepItems({ status: "draft", params: { kind: "title_change" } } as never);
    expect(items.map((i) => i.text).join(" ")).not.toContain("mang trả");
  });
});

const params = (effective_date: string | null, lock?: { at: string; for: string }) => ({ effective_date, lock }) as Job["params"];

describe("lockTime", () => {
  it("is 17:30 Vietnam time on the last working day, whatever the browser zone", () => {
    expect(lockTime({ params: params("2026-12-31") })!.toISOString()).toBe("2026-12-31T10:30:00.000Z");
    expect(lockTime({ params: params(null) })).toBeNull();
  });
  it("uses the override only while it belongs to the effective date", () => {
    const lock = { at: "2026-12-31T12:00:00+07:00", for: "2026-12-31" };
    expect(lockTime({ params: params("2026-12-31", lock) })!.toISOString()).toBe("2026-12-31T05:00:00.000Z");
    expect(lockTime({ params: params("2027-01-05", lock) })!.toISOString()).toBe("2027-01-05T10:30:00.000Z");
  });
});

describe("scheduled lock steps", () => {
  const next = "2099-01-01T09:00:00+07:00";
  const scheduled = (over: Partial<JobStep>, status: Job["status"] = "waiting") => ({ ...job(step({ key: "account_disable", next_run_at: next, ...over }), status), params: params("2099-01-02") });

  it("says when the lock happens and asks nothing of the operator", () => {
    for (const kind of ["auto", "manual"] as const) {
      const j = scheduled({ kind, key: kind === "manual" ? "account_lock_manual" : "account_disable" });
      expect(jobStatusLabel(j)).toBe("Hẹn khoá lúc 17:30 02/01/2099");
      expect(operatorTask(j).act).toBe(false);
      expect(operatorTask(j).text).not.toContain("Bạn cần");
      expect(needsPerson(j.steps[0]!)).toBe(false);
    }
  });
  it("still asks for the employee ID before the lock time", () => {
    const j = scheduled({ requires_confirm: true });
    expect(operatorTask(j).text).toMatch(/nhập lại Mã NV/);
    expect(needsPerson(j.steps[0]!)).toBe(true);
  });
  it("follows the current step when another step failed the job", () => {
    expect(operatorTask(job(step({ status: "verify" }), "failed")).text).toMatch(/kiểm tra kết quả/);
  });
  it("needs a person for due manual, verify and failed steps only", () => {
    expect(needsPerson(step({ kind: "manual", next_run_at: "2000-01-01T00:00:00+07:00" }))).toBe(true);
    expect(needsPerson(step({ status: "failed" }))).toBe(true);
    expect(needsPerson(step({}))).toBe(false);
  });
});
