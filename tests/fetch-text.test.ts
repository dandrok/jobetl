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
  vi.useRealTimers();
});

describe("fetchText", () => {
  test("sends a browser-ish User-Agent, since Cloudflare-fronted boards reject a bare node UA", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "<rss/>"));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchText("https://example.com/feed")).resolves.toBe("<rss/>");

    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    const headers = init.headers as Headers;
    expect(headers.get("user-agent")).toContain("Mozilla/5.0");
    expect(headers.get("accept-language")).toContain("en-US");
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

  test("a caller header overrides the default case-insensitively instead of appending a second one", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "ok"));
    vi.stubGlobal("fetch", fetchMock);

    await fetchText("https://example.com/feed", { headers: { "user-agent": "custom-agent/2" } });

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(headers.get("user-agent")).toBe("custom-agent/2");
  });

  test("accepts a Headers instance and keeps the other defaults", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "ok"));
    vi.stubGlobal("fetch", fetchMock);

    await fetchText("https://example.com/feed", { headers: new Headers({ "X-Trace": "abc" }) });

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(headers.get("x-trace")).toBe("abc");
    expect(headers.get("user-agent")).toContain("Mozilla/5.0");
  });

  test("accepts an array of header pairs", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200, "ok"));
    vi.stubGlobal("fetch", fetchMock);

    await fetchText("https://example.com/feed", { headers: [["Accept", "application/json"]] });

    const headers = (fetchMock.mock.calls[0]?.[1] as RequestInit).headers as Headers;
    expect(headers.get("accept")).toBe("application/json");
  });

  test("propagates a caller abort without retrying", async () => {
    const controller = new AbortController();
    controller.abort();
    const fetchMock = vi
      .fn()
      .mockRejectedValue(Object.assign(new Error("aborted"), { name: "AbortError" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      fetchText("https://example.com/feed", { signal: controller.signal })
    ).rejects.toThrow(/abort/i);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  test("a caller abort during the retry backoff rejects without waiting out the delay", async () => {
    // Fake timers: the retry delay is 750 ms of real time, and a wall-clock
    // assertion here fails on a loaded CI runner rather than on a regression.
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockResolvedValue(response(503));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    const promise = fetchText("https://example.com/feed", { signal: controller.signal });

    // Let the first attempt settle so the code is parked inside sleep(750).
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    controller.abort();

    // Rejects with the delay still un-advanced: nothing left to retry, nothing
    // left to wait for.
    await expect(promise).rejects.toThrow(/abort/i);
    expect(vi.getTimerCount()).toBe(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
