import { describe, expect, it } from "vitest";
import { emptyLive, reduceLive } from "@/pages/Chat/parts";

describe("chat live progress reducer", () => {
  it("tracks nodes, capabilities and tokens", () => {
    let s = emptyLive();
    s = reduceLive(s, "node_start", { node: "understand", title: "Understand the request" });
    expect(s.nodes[0].status).toBe("running");
    s = reduceLive(s, "node_end", { node: "understand", status: "ok", summary: "done", duration_ms: 5 });
    expect(s.nodes[0]).toMatchObject({ status: "ok", summary: "done" });
    s = reduceLive(s, "capability_start", { id: "VM-001", name: "Remediation" });
    s = reduceLive(s, "playbook_step", { capability_id: "VM-001", name: "Compute metrics" });
    expect(s.capabilities[0].step).toBe("Compute metrics");
    s = reduceLive(s, "capability_end", { id: "VM-001", status: "ok", signals: 1 });
    expect(s.capabilities[0]).toMatchObject({ status: "ok", signals: 1 });
    s = reduceLive(reduceLive(s, "token", { text: "Bottom " }), "token", { text: "line" });
    expect(s.tokens).toBe("Bottom line");
  });
});
