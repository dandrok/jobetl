import type { z } from "zod";

export const Telemetry = {
  recordScrapeValidationFailure(source: string, url: string, error: Error | z.ZodError) {
    let formatted = error.message;
    if ("issues" in error) {
      formatted = error.issues.map((i) => `[${i.path.join(".")}] ${i.message}`).join(", ");
    }
    console.warn(`[TELEMETRY][VALIDATION_FAILURE][${source}] URL: ${url} | Errors: ${formatted}`);
  },

  recordScrapeZeroYield(source: string, url: string) {
    console.warn(
      `[TELEMETRY][ZERO_YIELD][${source}] Feed returned 0 listings — payload empty, blocked, or the parser matched nothing. URL: ${url}`
    );
  },

  /**
   * Records were parsed but none survived this source's keyword/location
   * filters. Distinct from a zero yield: nothing is broken, the ad simply did
   * not apply to this profile.
   */
  recordScrapeFilteredOut(source: string, url: string, parsed: number) {
    console.warn(
      `[TELEMETRY][FILTERED_OUT][${source}] Parsed ${parsed} listings, none passed the keyword/location filters. URL: ${url}`
    );
  }
};
