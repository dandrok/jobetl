import type { HimalayasSearchFilters, JobListing, SourceConfig } from "@core/types";
import { JobListingSchema } from "@core/types";
import { Telemetry } from "@core/telemetry";
import type { SourceAdapter } from "@scrapers/types";
import { matchesAnyKeyword, resolveSearchKeywords } from "@scrapers/keywords";
import { searchHaystack } from "@scrapers/types";
import { isEligibleFromPoland, summariseLocation } from "@scrapers/location";
import { toIsoDate } from "@scrapers/recency";

/**
 * Himalayas exposes a JSON feed with cursor pagination (the API itself says
 * offset is deprecated). Their catalogue is six figures deep, so paging stops
 * either on `maxListings` collected, an empty page, or a cursor that repeats.
 */
interface HimalayasJob {
  title?: string;
  companyName?: string;
  employmentType?: string;
  seniority?: string[];
  minSalary?: number;
  maxSalary?: number;
  currency?: string;
  salaryPeriod?: string;
  locationRestrictions?: string[];
  categories?: string[];
  pubDate?: number | string;
  applicationLink?: string;
  guid?: string;
}

interface HimalayasResponse {
  jobs?: HimalayasJob[];
  nextCursor?: string;
  totalCount?: number;
}

const MAX_PAGES = 10;

export class HimalayasAdapter implements SourceAdapter<"himalayas"> {
  readonly source = "himalayas" as const;

  parseApi(json: string): { listings: JobListing[]; nextCursor?: string } {
    let parsed: unknown;
    try {
      parsed = JSON.parse(json);
    } catch {
      Telemetry.recordScrapeZeroYield(this.source, "api");
      return { listings: [] };
    }

    // Validate the envelope before touching it: a non-object body, or `jobs`
    // that is not an array, must degrade to an empty page rather than throw
    // and abort the whole run.
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      Telemetry.recordScrapeZeroYield(this.source, "api");
      return { listings: [] };
    }

    const body = parsed as HimalayasResponse;
    const jobs = Array.isArray(body.jobs) ? body.jobs : [];
    const offers = new Map<string, JobListing>();

    for (const job of jobs) {
      if (typeof job !== "object" || job === null || Array.isArray(job)) {
        continue;
      }
      const url = job.applicationLink ?? job.guid;
      if (!url || !job.title) {
        continue;
      }

      const externalId = `${this.source}:${job.guid ?? url}`;
      const salaryText =
        job.minSalary && job.maxSalary
          ? `${job.minSalary}-${job.maxSalary} ${job.currency ?? ""}${job.salaryPeriod ? ` / ${job.salaryPeriod}` : ""}`.trim()
          : undefined;

      const result = JobListingSchema.safeParse({
        externalId,
        source: this.source,
        url,
        title: job.title,
        company: job.companyName ?? "Unknown",
        salaryText,
        location: job.locationRestrictions?.length
          ? job.locationRestrictions.join(", ")
          : undefined,
        tags: job.categories?.length ? job.categories : undefined,
        postedAt: toIsoDate(job.pubDate)
      });

      if (result.success) {
        offers.set(externalId, result.data);
      } else {
        Telemetry.recordScrapeValidationFailure(this.source, url, result.error);
      }
    }

    // `parsed` stays unknown; the cursor comes off the typed binding and only if
    // it is actually a non-empty string.
    const nextCursor =
      typeof body.nextCursor === "string" && body.nextCursor ? body.nextCursor : undefined;

    return { listings: [...offers.values()], nextCursor };
  }

  async discoverListings(
    config: SourceConfig<HimalayasSearchFilters>,
    fetchHtml: (url: string, init?: RequestInit) => Promise<string>
  ): Promise<JobListing[]> {
    const terms = resolveSearchKeywords(config.filters);
    const offers = new Map<string, JobListing>();
    let parsedCount = 0;
    let cursor: string | undefined;

    for (let page = 0; page < MAX_PAGES && offers.size < config.maxListings; page += 1) {
      const endpoint = new URL("/jobs/api", config.baseUrl);
      endpoint.searchParams.set("limit", String(Math.min(100, config.maxListings)));
      if (cursor) {
        endpoint.searchParams.set("cursor", cursor);
      }

      const json = await fetchHtml(endpoint.toString(), {
        headers: { Accept: "application/json" }
      });
      const { listings, nextCursor } = this.parseApi(json);
      parsedCount += listings.length;

      for (const listing of listings) {
        if (offers.size >= config.maxListings) {
          break;
        }
        if (offers.has(listing.externalId)) {
          continue;
        }
        if (!matchesAnyKeyword(searchHaystack(listing), terms)) {
          continue;
        }
        if (config.filters.polandOnly !== false && !isEligibleFromPoland(listing.location)) {
          continue;
        }
        offers.set(listing.externalId, {
          ...listing,
          location: summariseLocation(listing.location)
        });
      }

      if (!nextCursor || nextCursor === cursor) {
        break;
      }
      cursor = nextCursor;
    }

    const allOffers = [...offers.values()];
    if (allOffers.length === 0) {
      if (parsedCount > 0) {
        Telemetry.recordScrapeFilteredOut(this.source, config.baseUrl, parsedCount);
      } else {
        Telemetry.recordScrapeZeroYield(this.source, config.baseUrl);
      }
    }

    const scrapeTime = Date.now();
    return allOffers.slice(0, config.maxListings).map((offer, index) => ({
      ...offer,
      discoveredAt: new Date(scrapeTime - index * 1000).toISOString()
    }));
  }
}
