import type { Client } from "langsmith";

/**
 * LangSmith tracing for the scoring stage.
 *
 * AI SDK v7 fans every `generateObject` call out to the integrations registered
 * here, so the matcher is traced without importing anything tracing-aware. It is
 * opt-in and fails soft: a missing key must never abort a run that has already
 * paid for Jina fetches and DeepSeek scores.
 */
export interface TracingEnv {
  LANGSMITH_TRACING?: string;
  LANGSMITH_API_KEY?: string;
  LANGSMITH_PROJECT?: string;
}

export interface TracingPlan {
  enabled: boolean;
  project: string;
  /** Set when tracing was requested but cannot be armed. */
  warning?: string;
}

export const DEFAULT_TRACING_PROJECT = "jobetl";

export function planTracing(env: TracingEnv = process.env): TracingPlan {
  const project = env.LANGSMITH_PROJECT?.trim() || DEFAULT_TRACING_PROJECT;
  const requested = env.LANGSMITH_TRACING === "true" || env.LANGSMITH_TRACING === "1";

  if (!requested) {
    return { enabled: false, project };
  }

  if (!env.LANGSMITH_API_KEY?.trim()) {
    return {
      enabled: false,
      project,
      warning: "LANGSMITH_TRACING is set but LANGSMITH_API_KEY is missing — tracing stays off."
    };
  }

  return { enabled: true, project };
}

let client: Client | undefined;

/**
 * Registers the LangSmith telemetry integration once, globally. No-op when
 * tracing is off or already armed, so every command can call it safely.
 */
export async function startTracing(env: TracingEnv = process.env): Promise<void> {
  const plan = planTracing(env);

  if (plan.warning) {
    console.warn(`[LANGSMITH] ${plan.warning}`);
  }

  if (!plan.enabled || client) {
    return;
  }

  const [{ Client: LangSmithClient }, { LangSmithTelemetry }, { registerTelemetry }] =
    await Promise.all([import("langsmith"), import("langsmith/experimental/vercel"), import("ai")]);

  client = new LangSmithClient({ apiKey: env.LANGSMITH_API_KEY });
  registerTelemetry(
    LangSmithTelemetry({ projectName: plan.project, client, tracingEnabled: true })
  );

  console.log(`[LANGSMITH] tracing enabled → project "${plan.project}"`);
}

/**
 * Traces are sent in batches. A CLI that finishes its work and exits drops the
 * pending batch, so the entry point awaits this before returning.
 */
export async function flushTraces(): Promise<void> {
  if (!client) {
    return;
  }

  try {
    await client.awaitPendingTraceBatches();
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`[LANGSMITH] trace flush failed: ${message}`);
  }
}
