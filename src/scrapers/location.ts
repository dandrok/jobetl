/**
 * Location gate for the global remote feeds.
 *
 * Those boards carry the whole world: a React role open to "Latin America" or
 * "Kenya" is worthless to a Warsaw-based contractor, and it is exactly the
 * kind of noise that makes forty new listings land in the email with nothing
 * actionable in them.
 *
 * This is an ALLOW gate, not a deny gate. A country blocklist cannot be kept
 * complete — the first live run let "Toronto" and "Argentina" through — so a
 * listing passes only when its location says Poland, Europe or the world, or
 * when the board published no location at all (missing is not a rejection; the
 * matching stage can judge the ad on its body).
 *
 * The cost is a European ad phrased unusually ("Home office") being dropped.
 * Set `polandOnly: false` in a source's filters to turn the gate off entirely.
 */
const EUROPE_FRIENDLY =
  /\b(poland|polska|warsaw|warszawa|europe|european|emea|eu|eea|worldwide|anywhere|global|international|cet|cest)\b/i;

/** True when a Poland-based candidate could plausibly take the listing. */
export function isEligibleFromPoland(location: string | undefined): boolean {
  if (!location || !location.trim()) {
    return true;
  }

  return EUROPE_FRIENDLY.test(location);
}

/**
 * Himalayas returns every country an ad is open to as one comma-separated
 * string — up to forty of them. Keep the head, say how many followed, so the
 * email stays readable.
 */
export function summariseLocation(location: string | undefined, maxParts = 3): string | undefined {
  if (!location) {
    return undefined;
  }

  const parts = location
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);

  if (parts.length <= maxParts) {
    return parts.join(", ");
  }

  return `${parts.slice(0, maxParts).join(", ")} +${parts.length - maxParts} more`;
}
