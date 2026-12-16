import { afterEach, describe, expect, test, vi } from "vitest";

import { DeepSeekMatcher } from "@matching/deepseek-matcher";
import type { JobOffer } from "@core/types";

function createOffer(overrides: Partial<JobOffer> = {}): JobOffer {
  return {
    externalId: "justjoinit:test-role",
    source: "justjoinit",
    url: "https://justjoin.it/job-offer/test-role",
    title: "Senior TypeScript / AI Engineer",
    company: "Acme AI",
    offerMarkdown: "# Senior TypeScript / AI Engineer\n\nBuild LLM tools and pipelines.",
    ...overrides
  };
}

function createChatCompletionResponse(content: string): Response {
  return new Response(
    JSON.stringify({
      id: "chatcmpl-test",
      object: "chat.completion",
      created: 1765890000,
      model: "deepseek-flash",
      choices: [
        {
          index: 0,
          message: {
            role: "assistant",
            content
          },
          finish_reason: "stop"
        }
      ],
      usage: {
        prompt_tokens: 120,
        completion_tokens: 30,
        total_tokens: 150
      }
    }),
    {
      status: 200,
      headers: { "content-type": "application/json" }
    }
  );
}

describe("DeepSeekMatcher", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("calls deepseek-flash with structured JSON output, low reasoning effort, and brief before offer", async () => {
    const requests: Array<{ url: string; body: Record<string, unknown> }> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      requests.push({ url: String(input), body });
      return createChatCompletionResponse(
        JSON.stringify({
          score: 0.91,
          reason: "Strong TypeScript and LLM tooling overlap.",
          summary: "Applied AI engineer building LLM pipelines."
        })
      );
    };

    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    const matcher = new DeepSeekMatcher("test-key", { fetch: mockFetch });
    const result = await matcher.scoreOffer(createOffer(), "# Match Brief\nTypeScript + LLM");

    expect(result).toEqual({
      score: 0.91,
      reason: "Strong TypeScript and LLM tooling overlap.",
      summary: "Applied AI engineer building LLM pipelines.",
      shouldSave: true
    });

    expect(requests).toHaveLength(1);
    expect(requests[0].url).toBe("https://api.deepseek.com/chat/completions");
    expect(requests[0].body).toMatchObject({
      model: "deepseek-flash",
      reasoning_effort: "low",
      response_format: { type: "json_object" }
    });

    const messages = requests[0].body.messages as Array<{ role: string; content: string }>;
    expect(messages[0]?.role).toBe("system");
    expect(messages[0]?.content).toContain("JSON");
    expect(messages[1]?.role).toBe("user");
    expect(messages[1]?.content.indexOf("MATCH BRIEF / CV MARKDOWN:")).toBeLessThan(
      messages[1]?.content.indexOf("JOB OFFER MARKDOWN:")
    );

    // Known DeepSeek schema-injection warning is suppressed without touching global warnings state.
    expect(warnSpy).not.toHaveBeenCalled();
    expect((globalThis as { AI_SDK_LOG_WARNINGS?: unknown }).AI_SDK_LOG_WARNINGS).toBeUndefined();
  });

  test("forwards custom reasoningEffort option to DeepSeek API", async () => {
    let capturedEffort: unknown;
    const mockFetch: typeof fetch = async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      capturedEffort = body.reasoning_effort;
      return createChatCompletionResponse(
        JSON.stringify({ score: 0.5, reason: "Partial match.", summary: "Backend role." })
      );
    };

    const matcher = new DeepSeekMatcher("test-key", {
      reasoningEffort: "high",
      fetch: mockFetch
    });
    await matcher.scoreOffer(createOffer(), "# Brief");

    expect(capturedEffort).toBe("high");
  });

  test("rejects responses whose score violates matchSchema bounds", async () => {
    const mockFetch: typeof fetch = async () =>
      createChatCompletionResponse(
        JSON.stringify({
          score: 1.5,
          reason: "Out of bounds.",
          summary: "Invalid."
        })
      );

    const matcher = new DeepSeekMatcher("test-key", { fetch: mockFetch });
    await expect(matcher.scoreOffer(createOffer(), "# Brief")).rejects.toThrow();
  });
});
