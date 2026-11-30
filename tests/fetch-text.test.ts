import { afterEach, describe, expect, test, vi } from "vitest";

import { fetchText } from "@pipeline/run";

function response(status: number, body = "ok"): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => body
  } as Response;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchText", () => {
  test("sends a browser-ish User-Agent, since Cloudflare-fronted boards reject a bare node UA", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "<rss/>"));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/feed")).resolves.toBe("<rss/>");

    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect((init.headers as Record<string, string>)["User-Agent"]).toContain("Mozilla/5.0");
  });

  test("retries a 503 once and returns the second response", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(503))
      .mockResolvedValueOnce(response(200, "<rss/>"));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/feed")).resolves.toBe("<rss/>");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  test("does not retry a 404", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(404));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/missing")).rejects.toThrow(/404/);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  test("gives up after the retry budget and rethrows the last error", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(503));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/feed")).rejects.toThrow(/503/);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  test("retries a thrown network error", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("ECONNRESET"))
      .mockResolvedValueOnce(response(200, "ok"));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/feed")).resolves.toBe("ok");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  test("honours a caller-provided signal instead of its own timeout", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "ok"));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await fetchText("https://example.com/feed", { signal: controller.signal });

    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(init.signal).toBe(controller.signal);
  });
});
