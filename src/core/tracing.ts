import type { LangfuseSpanProcessor } from "@langfuse/otel";
import type { NodeSDK } from "@opentelemetry/sdk-node";

/**
 * Langfuse tracing for the scoring stage.
 *
 * AI SDK v7 fans every `generateObject` call out to the integrations registered
 * with `registerTelemetry`, so the matcher is traced without importing anything
 * tracing-aware. Traces are exported over OTLP to a Langfuse instance — by
 * default the local `docker-compose.langfuse.yml` stack, not Langfuse Cloud. It
 * is opt-in and fails soft: a missing key must never abort a run that has
 * already paid for Jina fetches and DeepSeek scores.
 */
export interface TracingEnv {
  LANGFUSE_TRACING?: string;
  LANGFUSE_PUBLIC_KEY?: string;
  LANGFUSE_SECRET_KEY?: string;
  LANGFUSE_BASE_URL?: string;
  /** Left to OTel itself when set; see the diagnostic logger note in startTracing. */
  OTEL_LOG_LEVEL?: string;
}

export interface TracingPlan {
  enabled: boolean;
  baseUrl: string;
  /** Set when tracing was requested but cannot be armed. */
  warning?: string;
}

export const DEFAULT_TRACING_BASE_URL = "http://localhost:3100";

function read(value: string | undefined): string {
  return value?.trim() ?? "";
}

export function planTracing(env: TracingEnv = process.env): TracingPlan {
  const baseUrl = (read(env.LANGFUSE_BASE_URL) || DEFAULT_TRACING_BASE_URL).replace(/\/+$/, "");
  const flag = read(env.LANGFUSE_TRACING).toLowerCase();
  const requested = flag === "true" || flag === "1";

  if (!requested) {
    return { enabled: false, baseUrl };
  }

  const missing = [
    ["LANGFUSE_PUBLIC_KEY", read(env.LANGFUSE_PUBLIC_KEY)],
    ["LANGFUSE_SECRET_KEY", read(env.LANGFUSE_SECRET_KEY)]
  ]
    .filter(([, value]) => value === "")
    .map(([name]) => name);

  if (missing.length > 0) {
    return {
      enabled: false,
      baseUrl,
      warning: `LANGFUSE_TRACING is set but ${missing.join(" and ")} ${
        missing.length === 1 ? "is" : "are"
      } missing — tracing stays off.`
    };
  }

  return { enabled: true, baseUrl };
}

let armed: { sdk: NodeSDK; processor: LangfuseSpanProcessor } | undefined;

/**
 * Arms the OpenTelemetry tracer provider with Langfuse's span processor and
 * registers the AI SDK integration, once, globally. No-op when tracing is off or
 * already armed, so every command can call it safely.
 */
export async function startTracing(env: TracingEnv = process.env): Promise<void> {
  const plan = planTracing(env);

  if (plan.warning) {
    console.warn(`[LANGFUSE] ${plan.warning}`);
  }

  if (!plan.enabled || armed) {
    return;
  }

  try {
    const [
      { LangfuseSpanProcessor },
      { LangfuseVercelAiSdkIntegration },
      { NodeSDK },
      { registerTelemetry },
      { diag, DiagConsoleLogger, DiagLogLevel }
    ] = await Promise.all([
      import("@langfuse/otel"),
      import("@langfuse/vercel-ai-sdk"),
      import("@opentelemetry/sdk-node"),
      import("ai"),
      import("@opentelemetry/api")
    ]);

    // Export failures (401s, collector down) happen in the background after the spans
    // were dropped, and OTel's diagnostic logger is a silent no-op unless someone sets
    // it. NodeSDK only does that when OTEL_LOG_LEVEL is set, so default the unset case
    // to errors: spans stay non-fatal, but a broken collector is no longer invisible.
    if (read(env.OTEL_LOG_LEVEL) === "") {
      diag.setLogger(new DiagConsoleLogger(), DiagLogLevel.ERROR);
    }

    const processor = new LangfuseSpanProcessor({
      // Trimmed here as well: planTracing validated the trimmed values, and a padded
      // .env entry would otherwise 401 every export while still printing "enabled".
      publicKey: read(env.LANGFUSE_PUBLIC_KEY),
      secretKey: read(env.LANGFUSE_SECRET_KEY),
      baseUrl: plan.baseUrl
    });
    const sdk = new NodeSDK({ spanProcessors: [processor] });

    sdk.start();
    registerTelemetry(new LangfuseVercelAiSdkIntegration());
    armed = { sdk, processor };
  } catch (error: unknown) {
    // A broken exporter must not sink a run that has already paid for Jina and DeepSeek.
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`[LANGFUSE] tracing could not be armed: ${message}`);
    return;
  }

  console.log(`[LANGFUSE] tracing enabled → ${plan.baseUrl}`);
}

/**
 * Spans are exported in batches. A CLI that finishes its work and exits drops
 * the pending batch, so the entry point awaits this before returning.
 */
export async function flushTraces(): Promise<void> {
  const active = armed;

  if (!active) {
    return;
  }

  armed = undefined;

  try {
    await active.processor.forceFlush();
    await active.sdk.shutdown();
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`[LANGFUSE] trace flush failed: ${message}`);
  }
}
