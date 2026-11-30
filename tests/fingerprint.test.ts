import { describe, expect, test } from "vitest";

import {
  dedupeAcrossSources,
  jobFingerprint,
  listingKey,
  normalizeKey
} from "@scrapers/fingerprint";
import type { JobListing } from "@core/types";

function listing(overrides: Partial<JobListing>): JobListing {
  return {
    externalId: "test:1",
    source: "justjoinit",
    url: "https://example.com/1",
    title: "Frontend Developer",
    company: "Acme",
    ...overrides
  };
}

describe("normalizeKey", () => {
  test("strips seniority, modality and gender-tag noise", () => {
    expect(normalizeKey("Senior Frontend Developer (K/M/N) - Remote")).toBe("frontend developer");
    expect(normalizeKey("Frontend Developer")).toBe("frontend developer");
  });

  test("folds Polish diacritics", () => {
    expect(normalizeKey("Starszy Programista Frontend")).toBe("programista frontend");
    expect(normalizeKey("Zdalnie")).toBe("");
    expect(normalizeKey("Inżynier")).toBe("inzynier");
  });

  test("keeps a different discipline distinct", () => {
    expect(normalizeKey("Frontend Developer")).not.toBe(normalizeKey("Backend Developer"));
  });
});

describe("jobFingerprint", () => {
  test("the same vacancy on two boards collapses to one key", () => {
    const onJustJoin = listing({
      source: "justjoinit",
      title: "Senior Frontend Developer (Remote)"
    });
    const onNoFluff = listing({
      source: "nofluffjobs",
      title: "Frontend Developer",
      company: "ACME"
    });

    expect(jobFingerprint(onJustJoin)).toBe(jobFingerprint(onNoFluff));
  });

  test("different companies stay distinct", () => {
    expect(jobFingerprint(listing({ company: "Acme" }))).not.toBe(
      jobFingerprint(listing({ company: "Globex" }))
    );
  });
});

describe("dedupeAcrossSources", () => {
  test("keeps the first occurrence and drops the same ad from another board", () => {
    const listings = [
      listing({ externalId: "justjoinit:1", source: "justjoinit", title: "Frontend Developer" }),
      listing({ externalId: "nofluffjobs:9", source: "nofluffjobs", title: "Frontend Developer" }),
      listing({ externalId: "remoteok:5", source: "remoteok", title: "Backend Engineer" })
    ];

    const deduped = dedupeAcrossSources(listings);

    expect(deduped.map((item) => item.externalId)).toEqual(["justjoinit:1", "remoteok:5"]);
  });

  test("listings from one board with distinct externalIds and distinct titles both survive", () => {
    const listings = [
      listing({ externalId: "justjoinit:1", title: "Frontend Developer" }),
      listing({ externalId: "justjoinit:2", title: "Frontend Engineer" })
    ];

    expect(dedupeAcrossSources(listings)).toHaveLength(2);
  });
});

describe("listingKey", () => {
  test("keys on the fingerprint when the employer is known", () => {
    const a = listing({ externalId: "justjoinit:1", title: "Senior Frontend Developer" });
    const b = listing({
      externalId: "nofluffjobs:2",
      source: "nofluffjobs",
      title: "Frontend Developer"
    });

    expect(listingKey(a)).toBe(listingKey(b));
  });

  test("falls back to externalId when the board omitted the company", () => {
    const a = listing({ externalId: "remoteok:1", source: "remoteok", company: "Unknown" });
    const b = listing({ externalId: "remoteok:2", source: "remoteok", company: "unknown" });

    expect(listingKey(a)).not.toBe(listingKey(b));
    expect(listingKey(a)).toBe("externalId:remoteok:1");
  });

  test("placeholder companies never collapse two different ads", () => {
    const listings = [
      listing({ externalId: "remoteok:1", source: "remoteok", company: "Unknown" }),
      listing({ externalId: "remoteok:2", source: "remoteok", company: "Unknown" })
    ];

    expect(dedupeAcrossSources(listings)).toHaveLength(2);
  });
});
