import { describe, expect, test } from "vitest";

import { isEligibleFromPoland, summariseLocation } from "@scrapers/location";

describe("isEligibleFromPoland", () => {
  test("keeps Europe-friendly and worldwide ads", () => {
    for (const location of [
      "Poland",
      "Europe Only",
      "EMEA",
      "Anywhere in the World",
      "Worldwide",
      "Poland, Germany, Czechia",
      "CET ±3"
    ]) {
      expect(isEligibleFromPoland(location), location).toBe(true);
    }
  });

  test("drops a location with no Europe signal", () => {
    expect(isEligibleFromPoland(undefined)).toBe(true);
    expect(isEligibleFromPoland("")).toBe(true);
    expect(isEligibleFromPoland("Toronto")).toBe(false);
    expect(isEligibleFromPoland("Argentina")).toBe(false);
  });

  test("drops regions that exclude Europe", () => {
    for (const location of [
      "Latin America",
      "USA Only",
      "Kenya",
      "Brazil/Remote",
      "Asia Only",
      "United States",
      "Australia Only"
    ]) {
      expect(isEligibleFromPoland(location), location).toBe(false);
    }
  });
});

describe("summariseLocation", () => {
  test("keeps short lists intact", () => {
    expect(summariseLocation("Poland, Germany")).toBe("Poland, Germany");
  });

  test("truncates a forty-country restriction list", () => {
    const long = Array.from({ length: 40 }, (_, index) => `Country ${index}`).join(", ");

    expect(summariseLocation(long)).toBe("Country 0, Country 1, Country 2 +37 more");
  });

  test("passes undefined through", () => {
    expect(summariseLocation(undefined)).toBeUndefined();
  });
});
