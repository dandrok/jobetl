import { describe, expect, test } from "vitest";

import { DEFAULT_TRACING_BASE_URL, planTracing } from "@core/tracing";

describe("planTracing", () => {
  test("stays off when LANGFUSE_TRACING is absent", () => {
    expect(planTracing({})).toEqual({ enabled: false, baseUrl: DEFAULT_TRACING_BASE_URL });
  });

  test("treats any value other than true/1 as off", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: "yes",
        LANGFUSE_PUBLIC_KEY: "pk",
        LANGFUSE_SECRET_KEY: "sk"
      }).enabled
    ).toBe(false);
  });

  test("does not arm without keys, and says which one is missing", () => {
    const plan = planTracing({ LANGFUSE_TRACING: "true", LANGFUSE_PUBLIC_KEY: "pk" });

    expect(plan.enabled).toBe(false);
    expect(plan.warning).toContain("LANGFUSE_SECRET_KEY");
    expect(plan.warning).not.toContain("LANGFUSE_PUBLIC_KEY");
  });

  test("tolerates a padded, upper-case flag", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: " TRUE ",
        LANGFUSE_PUBLIC_KEY: "pk",
        LANGFUSE_SECRET_KEY: "sk"
      }).enabled
    ).toBe(true);
  });

  test("names both keys when neither is set", () => {
    const plan = planTracing({ LANGFUSE_TRACING: "true" });

    expect(plan.warning).toContain("LANGFUSE_PUBLIC_KEY");
    expect(plan.warning).toContain("LANGFUSE_SECRET_KEY");
  });

  test("arms with tracing and both keys, defaulting the base URL", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: "true",
        LANGFUSE_PUBLIC_KEY: "pk",
        LANGFUSE_SECRET_KEY: "sk"
      })
    ).toEqual({ enabled: true, baseUrl: "http://localhost:3100" });
  });

  test("honours LANGFUSE_TRACING=1 and a custom base URL", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: "1",
        LANGFUSE_PUBLIC_KEY: " pk ",
        LANGFUSE_SECRET_KEY: " sk ",
        LANGFUSE_BASE_URL: " https://cloud.langfuse.com "
      })
    ).toEqual({ enabled: true, baseUrl: "https://cloud.langfuse.com" });
  });

  test("strips trailing slashes so the OTLP path does not double up", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: "true",
        LANGFUSE_PUBLIC_KEY: "pk",
        LANGFUSE_SECRET_KEY: "sk",
        LANGFUSE_BASE_URL: "http://localhost:3100///"
      }).baseUrl
    ).toBe("http://localhost:3100");
  });

  test("falls back to the default base URL when the override is blank", () => {
    expect(
      planTracing({
        LANGFUSE_TRACING: "true",
        LANGFUSE_PUBLIC_KEY: "pk",
        LANGFUSE_SECRET_KEY: "sk",
        LANGFUSE_BASE_URL: "   "
      }).baseUrl
    ).toBe(DEFAULT_TRACING_BASE_URL);
  });
});
