import { afterEach, describe, expect, it, vi } from "vitest";
import { streamPost } from "@shared/services/api";

function sseResponse(chunks: string[]) {
  const enc = new TextEncoder();
  const body = new ReadableStream({
    start(c) {
      chunks.forEach((x) => c.enqueue(enc.encode(x)));
      c.close();
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => vi.restoreAllMocks());

describe("streamPost", () => {
  it("parses events split across chunks and ignores keep-alives", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      sseResponse(['event: open\ndata: {}\n\n: keep-alive\n\nevent: node_st', 'art\ndata: {"node":"understand"}\n\nevent: token\ndata: {"text":"Hi"}\n\n', "event: done\ndata: {}\n\n"]),
    );
    const seen: [string, any][] = [];
    await streamPost("/api/x", {}, (e, d) => seen.push([e, d]));
    expect(seen.map((s) => s[0])).toEqual(["open", "node_start", "token", "done"]);
    expect(seen[1][1]).toEqual({ node: "understand" });
  });

  it("throws an ApiError with the server message", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "Conversation not found" }), { status: 404 }));
    await expect(streamPost("/api/x", {}, () => {})).rejects.toThrow("Conversation not found");
  });
});
