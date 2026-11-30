import * as cheerio from "cheerio";

import type { JobListing, SourceConfig, WeWorkRemotelySearchFilters } from "@core/types";
import { JobListingSchema } from "@core/types";
import { Telemetry } from "@core/telemetry";
import type { SourceAdapter } from "@scrapers/types";
import { listingsPerKeyword, matchesAnyKeyword, resolveSearchKeywords } from "@scrapers/keywords";
import { searchHaystack } from "@scrapers/types";
import { isEligibleFromPoland, summariseLocation } from "@scrapers/location";
import { toIsoDate } from "@scrapers/recency";

/**
 * We Work Remotely publishes one RSS feed per category, newest first, with a
 * `pubDate` per item — which is what makes the recency window work here.
 *
 * Item titles arrive as "Company: Role", so the split is on the first colon;
 * a title with no colon keeps the whole string and falls back to the item's
 * `dc:creator`-less channel, i.e. the company stays unknown and the listing is
 * skipped by the schema's non-empty company rule.
 */
const DEFAULT_FEEDS = ["remote-programming-jobs", "remote-full-stack-programming-jobs"];

export class WeWorkRemotelyAdapter implements SourceAdapter<"weworkremotely"> {
  readonly source = "weworkremotely" as const;

  buildFeedUrl(baseUrl: string, feed: string): string {
    return new URL(`/categories/${feed}.rss`, baseUrl).toString();
  }

  parseFeed(xml: string): JobListing[] {
    const $ = cheerio.load(xml, { xmlMode: true });
    const offers = new Map<string, JobListing>();

    $("item").each((_, element) => {
      const item = $(element);
      const rawTitle = item.find("title").first().text().trim();
      const link = item.find("link").first().text().trim();

      if (!rawTitle || !link) {
        return;
      }

      const separator = rawTitle.indexOf(":");
      const company = separator > 0 ? rawTitle.slice(0, separator).trim() : "";
      const title = separator > 0 ? rawTitle.slice(separator + 1).trim() : rawTitle;

      const region = item.find("region").first().text().trim();
      const category = item.find("category").first().text().trim();
      const pubDate = item.find("pubDate").first().text().trim();
      const url = new URL(link, "https://weworkremotely.com").toString();
      const externalId = `${this.source}:${new URL(url).pathname}`;

      const result = JobListingSchema.safeParse({
        externalId,
        source: this.source,
        url,
        title,
        company,
        location: region || undefined,
        tags: category ? [category] : undefined,
        postedAt: toIsoDate(pubDate)
      });

      if (result.success) {
        offers.set(externalId, result.data);
      } else {
        Telemetry.recordScrapeValidationFailure(this.source, url, result.error);
      }
    });

    return [...offers.values()];
  }

  async discoverListings(
    config: SourceConfig<WeWorkRemotelySearchFilters>,
    fetchHtml: (url: string, init?: RequestInit) => Promise<string>
  ): Promise<JobListing[]> {
    const terms = resolveSearchKeywords(config.filters);
    const feeds = config.filters.categories?.length ? config.filters.categories : DEFAULT_FEEDS;
    const perFeedLimit = listingsPerKeyword(config.maxListings, feeds.length);
    const offers = new Map<string, JobListing>();
    let parsedCount = 0;

    for (const feed of feeds) {
      if (offers.size >= config.maxListings) {
        break;
      }

      const url = this.buildFeedUrl(config.baseUrl, feed);
      const xml = await fetchHtml(url);
      const feedListings = this.parseFeed(xml);
      parsedCount += feedListings.length;
      let added = 0;

      for (const listing of feedListings) {
        if (offers.size >= config.maxListings || added >= perFeedLimit) {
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
        offers.set(listing.externalId, listing);
        added += 1;
      }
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
      // Full region kept until here: eligibility and keyword matching read it.
      location: summariseLocation(offer.location),
      discoveredAt: new Date(scrapeTime - index * 1000).toISOString()
    }));
  }
}
