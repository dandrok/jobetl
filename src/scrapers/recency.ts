import type { JobListing, JobSource, SourceConfigMap } from "@core/types";

/** Days of listings a source may contribute when it does not set its own window. */
export const DEFAULT_MAX_AGE_DAYS = 14;

/**
 * Normalise whatever a feed calls a publication date into an ISO timestamp.
 *
 * Boards disagree: RSS uses RFC 822 ("Wed, 11 Nov 2026 17:01:01 +0000"), some
 * JSON APIs use epoch seconds, others already emit ISO. Anything unparseable
 * returns undefined so the listing is treated as undated rather than dropped.
 */
export function toIsoDate(value: unknown): string | undefined {
  if (value === undefined || value === null || value === "") {
    return undefined;
  }

  if (typeof value === "number") {
    // Epoch seconds (13-digit epoch milliseconds are accepted too).
    const ms = value > 1e11 ? value : value * 1000;
    const date = new Date(ms);
    return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
  }

  if (typeof value !== "string") {
    return undefined;
  }

  const trimmed = value.trim();
  if (!trimmed) {
    return undefined;
  }

  if (/^\d+$/.test(trimmed)) {
    return toIsoDate(Number(trimmed));
  }

  const parsed = Date.parse(trimmed);
  return Number.isNaN(parsed) ? undefined : new Date(parsed).toISOString();
}

/**
 * Drop listings published before the window.
 *
 * Undated listings are KEPT on purpose: a source that exposes no publication
 * date cannot be judged, and filtering them out would silently empty that
 * source. The window exists to stop a newly enabled board from dumping its
 * whole archive into one run — not to punish boards that hide the date.
 */
export function filterListingsByAge(
  listings: JobListing[],
  maxAgeDays: number | undefined,
  now: Date = new Date()
): JobListing[] {
  if (!maxAgeDays || maxAgeDays <= 0) {
    return listings;
  }

  const cutoff = now.getTime() - maxAgeDays * 24 * 60 * 60 * 1000;

  return listings.filter((listing) => {
    if (!listing.postedAt) {
      return true;
    }
    const published = Date.parse(listing.postedAt);
    return Number.isFinite(published) ? published >= cutoff : true;
  });
}

/**
 * Apply each source's own window in one pass. Sources without `maxAgeDays`
 * fall back to `DEFAULT_MAX_AGE_DAYS`, so enabling a brand-new board can never
 * backfill its entire archive into a single run.
 */
export function filterListingsBySourceAge(
  listings: JobListing[],
  sources: SourceConfigMap,
  now: Date = new Date()
): JobListing[] {
  const windows = new Map<JobSource, number | undefined>();
  for (const [source, config] of Object.entries(sources) as [
    JobSource,
    SourceConfigMap[JobSource]
  ][]) {
    windows.set(source, config.maxAgeDays ?? DEFAULT_MAX_AGE_DAYS);
  }

  return listings.filter((listing) => {
    const window = windows.get(listing.source);
    return filterListingsByAge([listing], window, now).length === 1;
  });
}
