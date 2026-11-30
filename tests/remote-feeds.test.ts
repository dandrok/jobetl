import { describe, expect, test, vi } from "vitest";

import { HimalayasAdapter } from "@scrapers/himalayas";
import { RemoteOkAdapter } from "@scrapers/remoteok";
import { WeWorkRemotelyAdapter } from "@scrapers/weworkremotely";
import type {
  HimalayasSearchFilters,
  RemoteOkSearchFilters,
  WeWorkRemotelySearchFilters
} from "@core/types";

const WWR_XML = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>We Work Remotely: Remote jobs</title>
    <item>
      <title>Acme Corp: Senior Frontend Developer</title>
      <region>Europe Only</region>
      <category>Full-Stack Programming</category>
      <pubDate>Wed, 11 Nov 2026 17:01:01 +0000</pubDate>
      <link>https://weworkremotely.com/remote-jobs/acme-senior-frontend-developer</link>
    </item>
    <item>
      <title>Globex: Head of Sales</title>
      <region>Anywhere in the World</region>
      <pubDate>Tue, 10 Nov 2026 09:00:00 +0000</pubDate>
      <link>https://weworkremotely.com/remote-jobs/globex-head-of-sales</link>
    </item>
    <item>
      <title>TitleWithoutCompany</title>
      <pubDate>Tue, 10 Nov 2026 09:00:00 +0000</pubDate>
      <link>https://weworkremotely.com/remote-jobs/no-company</link>
    </item>
  </channel>
</rss>`;

const REMOTEOK_JSON = JSON.stringify([
  { legal: "API terms" },
  {
    id: "1138346",
    date: "2026-11-29T04:40:42+00:00",
    company: "Tomra",
    position: "Senior Frontend Engineer",
    location: "Worldwide",
    url: "https://remoteok.com/remote-jobs/tomra-1138346",
    tags: ["react", "typescript"],
    salary_min: 60000,
    salary_max: 90000
  },
  {
    id: "1138347",
    date: "2026-11-28T04:40:42+00:00",
    company: "Initech",
    position: "Account Executive",
    location: "USA Only",
    url: "https://remoteok.com/remote-jobs/initech-1138347",
    tags: ["sales"]
  }
]);

const HIMALAYAS_JSON = JSON.stringify({
  totalCount: 2,
  nextCursor: "",
  jobs: [
    {
      title: "Fullstack Engineer (React/Node)",
      companyName: "Northwind",
      locationRestrictions: ["Poland", "Germany"],
      categories: ["Full Stack Programming"],
      pubDate: 1796044487,
      applicationLink: "https://himalayas.app/companies/northwind/jobs/fullstack-engineer",
      guid: "https://himalayas.app/companies/northwind/jobs/fullstack-engineer",
      minSalary: 180000,
      maxSalary: 240000,
      currency: "EUR",
      salaryPeriod: "yearly"
    },
    {
      title: "Nurse Practitioner",
      companyName: "Clinic Co",
      locationRestrictions: ["United States"],
      pubDate: 1796044487,
      applicationLink: "https://himalayas.app/companies/clinic/jobs/nurse",
      guid: "https://himalayas.app/companies/clinic/jobs/nurse"
    }
  ]
});

function wwrConfig(overrides: Partial<WeWorkRemotelySearchFilters> = {}) {
  return {
    enabled: true,
    baseUrl: "https://weworkremotely.com",
    maxListings: 10,
    filters: { keywords: ["frontend"], ...overrides }
  };
}

describe("WeWorkRemotelyAdapter", () => {
  test("splits 'Company: Role' and reads the pubDate", () => {
    const listings = new WeWorkRemotelyAdapter().parseFeed(WWR_XML);

    expect(listings).toHaveLength(2);
    expect(listings[0]).toMatchObject({
      company: "Acme Corp",
      title: "Senior Frontend Developer",
      location: "Europe Only",
      postedAt: "2026-11-11T17:01:01.000Z"
    });
    expect(listings[0]?.externalId).toBe(
      "weworkremotely:/remote-jobs/acme-senior-frontend-developer"
    );
  });

  test("drops an item with no company in the title", () => {
    const listings = new WeWorkRemotelyAdapter().parseFeed(WWR_XML);

    expect(listings.some((listing) => listing.title === "TitleWithoutCompany")).toBe(false);
  });

  test("keeps only keyword matches and respects the feed budget", async () => {
    const fetchHtml = vi.fn().mockResolvedValue(WWR_XML);
    const listings = await new WeWorkRemotelyAdapter().discoverListings(
      wwrConfig(),
      fetchHtml as unknown as (url: string) => Promise<string>
    );

    expect(listings.map((listing) => listing.title)).toEqual(["Senior Frontend Developer"]);
  });

  test("builds a category feed URL", () => {
    expect(
      new WeWorkRemotelyAdapter().buildFeedUrl("https://weworkremotely.com", "remote-design-jobs")
    ).toBe("https://weworkremotely.com/categories/remote-design-jobs.rss");
  });
});

describe("RemoteOkAdapter", () => {
  test("skips the legal-notice element and maps dates, salary and tags", () => {
    const listings = new RemoteOkAdapter().parseApi(REMOTEOK_JSON);

    expect(listings).toHaveLength(2);
    expect(listings[0]).toMatchObject({
      externalId: "remoteok:1138346",
      company: "Tomra",
      title: "Senior Frontend Engineer",
      salaryText: "60000-90000 USD",
      postedAt: "2026-11-29T04:40:42.000Z"
    });
  });

  test("returns nothing instead of throwing on a non-JSON body", () => {
    expect(new RemoteOkAdapter().parseApi("<html>blocked</html>")).toEqual([]);
  });

  test("filters client-side on title", async () => {
    const fetchHtml = vi.fn().mockResolvedValue(REMOTEOK_JSON);
    const config = {
      enabled: true,
      baseUrl: "https://remoteok.com",
      maxListings: 10,
      filters: { keywords: ["react"] } satisfies RemoteOkSearchFilters
    };

    const listings = await new RemoteOkAdapter().discoverListings(
      config,
      fetchHtml as unknown as (url: string) => Promise<string>
    );

    expect(listings.map((listing) => listing.title)).toEqual(["Senior Frontend Engineer"]);
  });
});

describe("HimalayasAdapter", () => {
  test("reads pubDate epochs, salary and location restrictions", () => {
    const { listings } = new HimalayasAdapter().parseApi(HIMALAYAS_JSON);

    expect(listings).toHaveLength(2);
    expect(listings[0]).toMatchObject({
      company: "Northwind",
      title: "Fullstack Engineer (React/Node)",
      location: "Poland, Germany",
      salaryText: "180000-240000 EUR / yearly"
    });
    expect(listings[0]?.postedAt).toBe(new Date(1796044487 * 1000).toISOString());
  });

  test("stops paging when the cursor repeats instead of advancing", async () => {
    const page = (cursor: string, title: string, slug: string) =>
      JSON.stringify({
        totalCount: 2,
        nextCursor: cursor,
        jobs: [
          {
            title,
            companyName: "Northwind",
            locationRestrictions: ["Poland"],
            categories: ["Full Stack Programming"],
            pubDate: 1796044487,
            applicationLink: `https://himalayas.app/companies/northwind/jobs/${slug}`,
            guid: `https://himalayas.app/companies/northwind/jobs/${slug}`
          }
        ]
      });

    // Page 1 hands back "page-2"; page 2 hands back "page-2" again, so the guard
    // on a non-advancing cursor is what stops the loop (not the empty-cursor exit).
    const fetchHtml = vi
      .fn()
      .mockResolvedValueOnce(page("page-2", "Fullstack Engineer (React/Node)", "one"))
      .mockResolvedValueOnce(page("page-2", "Fullstack Developer (React)", "two"));

    const config = {
      enabled: true,
      baseUrl: "https://himalayas.app",
      maxListings: 10,
      filters: { keywords: ["react"] } satisfies HimalayasSearchFilters
    };

    const listings = await new HimalayasAdapter().discoverListings(
      config,
      fetchHtml as unknown as (url: string) => Promise<string>
    );

    expect(fetchHtml).toHaveBeenCalledTimes(2);
    expect(listings.map((listing) => listing.title)).toEqual([
      "Fullstack Engineer (React/Node)",
      "Fullstack Developer (React)"
    ]);
  });

  test("keeps paging after an empty page when the cursor advances", async () => {
    const emptyPage = JSON.stringify({ totalCount: 1, nextCursor: "page-2", jobs: [] });
    const lastPage = JSON.stringify({
      totalCount: 1,
      jobs: [
        {
          title: "React Engineer",
          companyName: "Northwind",
          locationRestrictions: ["Poland"],
          pubDate: 1796044487,
          applicationLink: "https://himalayas.app/companies/northwind/jobs/react",
          guid: "https://himalayas.app/companies/northwind/jobs/react"
        }
      ]
    });

    const fetchHtml = vi.fn().mockResolvedValueOnce(emptyPage).mockResolvedValueOnce(lastPage);
    const config = {
      enabled: true,
      baseUrl: "https://himalayas.app",
      maxListings: 10,
      filters: { keywords: ["react"] } satisfies HimalayasSearchFilters
    };

    const listings = await new HimalayasAdapter().discoverListings(
      config,
      fetchHtml as unknown as (url: string) => Promise<string>
    );

    // An empty page is not the end of the feed: the cursor still pointed forward.
    expect(fetchHtml).toHaveBeenCalledTimes(2);
    expect(listings.map((listing) => listing.title)).toEqual(["React Engineer"]);
  });

  test("returns no cursor when the field is missing or not a string", () => {
    expect(
      new HimalayasAdapter().parseApi(JSON.stringify({ jobs: [] })).nextCursor
    ).toBeUndefined();
    expect(
      new HimalayasAdapter().parseApi(JSON.stringify({ jobs: [], nextCursor: 42 })).nextCursor
    ).toBeUndefined();
    expect(
      new HimalayasAdapter().parseApi(JSON.stringify({ jobs: [], nextCursor: "" })).nextCursor
    ).toBeUndefined();
  });

  test("rejects a malformed envelope without throwing", () => {
    for (const body of ["[]", '"text"', "null", '{"jobs": "nope"}', '{"jobs": [null, 5]}']) {
      const parsed = new HimalayasAdapter().parseApi(body);
      expect(parsed.listings).toEqual([]);
      expect(parsed.nextCursor).toBeUndefined();
    }
  });

  test("evaluates the full location list, not the truncated one, for eligibility", async () => {
    const body = JSON.stringify({
      totalCount: 1,
      nextCursor: "",
      jobs: [
        {
          title: "Senior React Engineer",
          companyName: "Wide Open Co",
          // Poland sits past the summarisation cutoff of three entries.
          locationRestrictions: ["United States", "Canada", "Brazil", "Poland"],
          pubDate: 1796044487,
          applicationLink: "https://himalayas.app/companies/wide/jobs/senior-react",
          guid: "https://himalayas.app/companies/wide/jobs/senior-react"
        }
      ]
    });
    const fetchHtml = vi.fn().mockResolvedValue(body);
    const config = {
      enabled: true,
      baseUrl: "https://himalayas.app",
      maxListings: 10,
      filters: { keywords: ["react"] } satisfies HimalayasSearchFilters
    };

    const listings = await new HimalayasAdapter().discoverListings(
      config,
      fetchHtml as unknown as (url: string) => Promise<string>
    );

    expect(listings).toHaveLength(1);
    expect(listings[0]?.location).toBe("United States, Canada, Brazil +1 more");
  });
});
