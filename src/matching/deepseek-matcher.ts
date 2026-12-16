import {
  createDeepSeek,
  type DeepSeekChatOptions,
  type DeepSeekProviderSettings
} from "@ai-sdk/deepseek";
import { generateText, Output, type LogWarningsFunction } from "ai";
import { z } from "zod";

import type { JobOffer, MatchResult } from "@core/types";

const DEEPSEEK_MODEL = "deepseek-flash" as const;

const matchSchema = z.object({
  score: z.number().min(0).max(1),
  reason: z.string().min(1),
  summary: z.string().min(1)
});

export interface DeepSeekMatcherOptions {
  /** Reasoning effort for `deepseek-flash` (thinking is enabled by default on V4.1 Flash). */
  reasoningEffort?: NonNullable<DeepSeekChatOptions["reasoningEffort"]>;
  /** Optional custom fetch implementation (useful for tests or proxy instrumentation). */
  fetch?: DeepSeekProviderSettings["fetch"];
}

const handleSdkWarnings: LogWarningsFunction = ({ warnings, provider, model }) => {
  for (const warning of warnings) {
    // DeepSeek's hosted endpoint uses response_format=json_object and injects the JSON
    // schema into the system message; skip that known compatibility notice while keeping real ones.
    if (warning.type === "compatibility" && warning.feature === "responseFormat JSON schema") {
      continue;
    }
    console.warn(
      `[DeepSeekMatcher] (${provider ?? "deepseek"}/${model ?? DEEPSEEK_MODEL})`,
      warning
    );
  }
};

export class DeepSeekMatcher {
  private readonly model;
  private readonly reasoningEffort;

  constructor(apiKey: string, options: DeepSeekMatcherOptions = {}) {
    const provider = createDeepSeek({ apiKey, fetch: options.fetch });
    this.model = provider(DEEPSEEK_MODEL);
    this.reasoningEffort = options.reasoningEffort ?? "low";
  }

  async scoreOffer(job: JobOffer, resumeMarkdown: string): Promise<MatchResult> {
    const result = await generateText({
      model: this.model,
      output: Output.object({ schema: matchSchema }),
      providerOptions: {
        deepseek: {
          reasoningEffort: this.reasoningEffort
        }
      },
      onWarning: handleSdkWarnings,
      prompt: [
        "You are scoring how well a job offer matches a candidate match brief.",
        "The document may be a hybrid: target roles / dealbreakers plus CV evidence,",
        "not only a classic resume. Respect hard nos and preferred titles when present.",
        "Return JSON with a score between 0 and 1, a short reason, and a short summary.",
        "",
        "MATCH BRIEF / CV MARKDOWN:",
        resumeMarkdown,
        "",
        "JOB OFFER MARKDOWN:",
        job.offerMarkdown
      ].join("\n")
    });

    return {
      ...result.output,
      shouldSave: true
    };
  }
}
