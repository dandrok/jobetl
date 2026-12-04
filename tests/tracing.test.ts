import { describe, expect, test } from "vitest";

import { DEFAULT_TRACING_PROJECT, planTracing } from "@core/tracing";

describe("planTracing", () => {
  test("stays off when LANGSMITH_TRACING is absent", () => {
    expect(planTracing({})).toEqual({ enabled: false, project: DEFAULT_TRACING_PROJECT });
  });

  test("treats any value other than true/1 as off", () => {
    expect(planTracing({ LANGSMITH_TRACING: "yes", LANGSMITH_API_KEY: "k" }).enabled).toBe(false);
  });

  test("does not arm without an API key, and says why", () => {
    const plan = planTracing({ LANGSMITH_TRACING: "true" });

    expect(plan.enabled).toBe(false);
    expect(plan.warning).toContain("LANGSMITH_API_KEY");
  });

  test("arms with tracing and a key, defaulting the project name", () => {
    expect(planTracing({ LANGSMITH_TRACING: "true", LANGSMITH_API_KEY: "k" })).toEqual({
      enabled: true,
      project: "jobetl"
    });
  });

  test("honours LANGSMITH_TRACING=1 and a custom project", () => {
    expect(
      planTracing({
        LANGSMITH_TRACING: "1",
        LANGSMITH_API_KEY: "k",
        LANGSMITH_PROJECT: " jobetl-dev "
      })
    ).toEqual({ enabled: true, project: "jobetl-dev" });
  });

  test("falls back to the default project when the override is blank", () => {
    expect(
      planTracing({ LANGSMITH_TRACING: "true", LANGSMITH_API_KEY: "k", LANGSMITH_PROJECT: "   " })
        .project
    ).toBe(DEFAULT_TRACING_PROJECT);
  });
});
