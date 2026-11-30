import type { JobListing, RemoteOkSearchFilters, SourceConfig } from "@core/types";
import { JobListingSchema } from "@core/types";
import { Telemetry } from "@core/telemetry";
import type { SourceAdapter } from "@scrapers/types";
import { matchesAnyKeyword, resolveSearchKeywords } from "@scrapers/keywords";
import { searchHaystack } from "@scrapers/types";
import { isEligibleFromPoland, summariseLocation } from "@scrapers/location";
import { toIsoDate } from "@scrapers/recency";

/**
 * Remote OK serves the whole feed as one JSON array at `/api`. The first
 * element is a legal notice rather than a job, so items are detected by the
 * presence of `id`.
 *
 * Their terms require a link back to the listing, which the URL field already
 * provides. Do not strip it.
 */
interface RemoteOkItem {
  id?: string | number;
  slug?: string;
  date?: string;
  epoch?: number;
  company?: string;
  position?: string;
  location?: string;
  tags?: string[];
  url?: string;
  apply_url?: string;
  salary_min?: number;
  salary_max?: number;
}

export class RemoteOkAdapter implements SourceAdapter<"remoteok"> {
  readonly source = "remoteok" as const;

  parseApi(json: string): JobListing[] {
    let parsed: unknown;
    try {
      parsed = JSON.parse(json);
    } catch {
      Telemetry.recordScrapeZeroYield(this.source, "api");
      return [];
    }

    if (!Array.isArray(parsed)) {
      return [];
    }

    const offers = new Map<string, JobListing>();

    for (const entry of parsed as RemoteOkItem[]) {
      if (!entry || typeof entry !== "object" || entry.id === undefined || !entry.position) {
        continue;
      }

      const url = entry.url ?? entry.apply_url;
      if (!url) {
        continue;
      }

      const externalId = `${this.source}:${entry.id}`;
      const salaryText =
        entry.salary_min && entry.salary_max
          ? `${entry.salary_min}-${entry.salary_max} USD`
          : undefined;

      const result = JobListingSchema.safeParse({
        externalId,
        source: this.source,
        url,
        title: entry.position,
        company: entry.company ?? "Unknown",
        salaryText,
        location: entry.location?.trim() || undefined,
        tags: entry.tags?.length ? entry.tags : undefined,
        postedAt: toIsoDate(entry.date ?? entry.epoch)
      });

      if (result.success) {
        offers.set(externalId, result.data);
      } else {
        Telemetry.recordScrapeValidationFailure(this.source, url, result.error);
      }
    }

    return [...offers.values()];
  }

  async discoverListings(
    config: SourceConfig<RemoteOkSearchFilters>,
    fetchHtml: (url: string, init?: RequestInit) => Promise<string>
  ): Promise<JobListing[]> {
    const terms = resolveSearchKeywords(config.filters);
    const endpoint = new URL("/api", config.baseUrl).toString();
    const json = await fetchHtml(endpoint, {
      headers: { Accept: "application/json" }
    });

    const parsed = this.parseApi(json);
    const matches = parsed.filter(
      (listing) =>
        matchesAnyKeyword(searchHaystack(listing), terms) &&
        (config.filters.polandOnly === false || isEligibleFromPoland(listing.location))
    );
    const slice = matches.slice(0, config.maxListings);
    if (slice.length === 0) {
      if (parsed.length > 0) {
        Telemetry.recordScrapeFilteredOut(this.source, endpoint, parsed.length);
      } else {
        Telemetry.recordScrapeZeroYield(this.source, endpoint);
      }
    }

    const scrapeTime = Date.now();
    return slice.map((offer, index) => ({
      ...offer,
      // Full region kept until here: eligibility and keyword matching read it.
      location: summariseLocation(offer.location),
      discoveredAt: new Date(scrapeTime - index * 1000).toISOString()
    }));
  }
}
