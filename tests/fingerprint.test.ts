import { describe, expect, test } from "vitest";

import { dedupeAcrossSources, jobFingerprint, normalizeKey } from "@scrapers/fingerprint";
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
