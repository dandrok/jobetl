import { describe, expect, test } from "vitest";

import { filterListingsByAge, filterListingsBySourceAge, toIsoDate } from "@scrapers/recency";
import type { JobListing, SourceConfigMap } from "@core/types";

function listing(overrides: Partial<JobListing> & { postedAt?: string }): JobListing {
  return {
    externalId: "test:1",
    source: "remoteok",
    url: "https://example.com/job/1",
    title: "Senior Frontend Developer",
    company: "Acme",
    ...overrides
  };
}

const NOW = new Date("2026-12-01T09:00:00.000Z");

describe("toIsoDate", () => {
  test("parses RFC 822 dates from RSS", () => {
    expect(toIsoDate("Wed, 11 Nov 2026 17:01:01 +0000")).toBe("2026-11-11T17:01:01.000Z");
  });

  test("parses epoch seconds", () => {
    expect(toIsoDate(1796044487)).toBe(new Date(1796044487 * 1000).toISOString());
  });

  test("accepts ISO strings unchanged in value", () => {
    expect(toIsoDate("2026-11-29T04:40:42+00:00")).toBe("2026-11-29T04:40:42.000Z");
  });

  test("returns undefined for junk instead of throwing", () => {
    expect(toIsoDate("not a date")).toBeUndefined();
    expect(toIsoDate("")).toBeUndefined();
    expect(toIsoDate(null)).toBeUndefined();
    expect(toIsoDate({})).toBeUndefined();
  });
});

describe("filterListingsByAge", () => {
  test("drops listings older than the window", () => {
    const fresh = listing({ externalId: "test:fresh", postedAt: "2026-11-30T00:00:00.000Z" });
    const stale = listing({ externalId: "test:stale", postedAt: "2026-11-01T00:00:00.000Z" });

    const kept = filterListingsByAge([fresh, stale], 14, NOW);

    expect(kept.map((item) => item.externalId)).toEqual(["test:fresh"]);
  });

  test("keeps undated listings, because a board that hides the date cannot be judged", () => {
    const undated = listing({ externalId: "test:undated" });

    expect(filterListingsByAge([undated], 7, NOW)).toHaveLength(1);
  });

  test("no window means no filtering", () => {
    const stale = listing({ postedAt: "2025-01-01T00:00:00.000Z" });

    expect(filterListingsByAge([stale], undefined, NOW)).toHaveLength(1);
    expect(filterListingsByAge([stale], 0, NOW)).toHaveLength(1);
  });

  test("applies each source's own window", () => {
    const sources = {
      justjoinit: { enabled: true, baseUrl: "https://justjoin.it", maxListings: 10, filters: {} },
      nofluffjobs: {
        enabled: true,
        baseUrl: "https://nofluffjobs.com",
        maxListings: 10,
        filters: {}
      },
      bulldogjob: {
        enabled: true,
        baseUrl: "https://bulldogjob.com",
        maxListings: 10,
        filters: {}
      },
      pracujpl: { enabled: true, baseUrl: "https://it.pracuj.pl", maxListings: 10, filters: {} },
      thesmartjobs: {
        enabled: true,
        baseUrl: "https://thesmartjobs.com",
        maxListings: 10,
        filters: {}
      },
      remoteok: {
        enabled: true,
        baseUrl: "https://remoteok.com",
        maxListings: 10,
        maxAgeDays: 3,
        filters: {}
      }
    } satisfies SourceConfigMap;

    const freshRemoteOk = listing({
      externalId: "remoteok:1",
      source: "remoteok",
      postedAt: "2026-11-30T00:00:00.000Z"
    });
    const staleRemoteOk = listing({
      externalId: "remoteok:2",
      source: "remoteok",
      postedAt: "2026-11-20T00:00:00.000Z"
    });
    const staleBoard = listing({
      externalId: "justjoinit:1",
      source: "justjoinit",
      postedAt: "2026-11-20T00:00:00.000Z"
    });

    const kept = filterListingsBySourceAge(
      [freshRemoteOk, staleRemoteOk, staleBoard],
      sources,
      NOW
    );

    expect(kept.map((item) => item.externalId)).toEqual(["remoteok:1", "justjoinit:1"]);
  });
});
