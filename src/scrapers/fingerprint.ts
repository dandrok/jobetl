import type { JobListing } from "@core/types";

/**
 * Seniority, contract and modality noise that boards inside the same posting.
 * "Senior Frontend Developer (K/M/N) - Remote" and "Senior Frontend Developer"
 * are one vacancy published twice, not two.
 */
const NOISE_PATTERNS: RegExp[] = [
  "\\b[kfmd]\\s*/\\s*[kmf](\\s*/\\s*[a-z])?\\b", // k/m/n, f/m/x, d/k, k/m
  "\\b(mid|senior|junior|staff|lead|principal|regular|starszy|starsza|młodszy|mlodszy)\\b",
  "\\b(remote|zdaln[aey]|zdalnie|hybrid|hybrydow[aey]|hybrydowo|onsite|stacjonarn[aey])\\b",
  "\\b(b2b|uop|contract|kontrakt)\\b",
  "\\b(pln|eur|usd|zł|zl)\\b",
  "\\b(full|part)[\\s-]?time\\b",
  "\\b(100%|fullremote|fully remote)\\b"
].map((pattern) => new RegExp(pattern, "gi"));

function fold(value: string): string {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/ł/gi, "l")
    .toLowerCase();
}

/** Lowercase, accent-free, punctuation-free key for matching. */
export function normalizeKey(value: string): string {
  let text = fold(value);
  for (const pattern of NOISE_PATTERNS) {
    text = text.replace(pattern, " ");
  }
  return text
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Cross-board identity of a vacancy: company + title, with the seniority and
 * modality noise removed.
 *
 * Location is deliberately NOT part of the key. The same requisition is often
 * re-published per city, and the point of the fingerprint is to collapse those
 * into one record. The cost is that a company running two genuinely different
 * reqs with the same title collapses to one — rare, and cheaper than paying
 * Jina and DeepSeek twice for the same ad.
 */
export function jobFingerprint(listing: Pick<JobListing, "company" | "title">): string {
  return `${normalizeKey(listing.company)}|${normalizeKey(listing.title)}`;
}

/**
 * Companies an adapter had to fall back on when the board omitted the employer.
 * Two "Unknown" ads with the same title are not the same vacancy.
 */
const UNRELIABLE_COMPANIES = new Set(["", "unknown", "n a", "na"]);

/**
 * Dedupe key for one listing.
 *
 * Falls back to `externalId` when the employer is missing or a placeholder, so
 * records from boards that omit the company cannot collapse into each other.
 */
export function listingKey(listing: JobListing): string {
  const company = normalizeKey(listing.company);
  return company && !UNRELIABLE_COMPANIES.has(company)
    ? jobFingerprint(listing)
    : `externalId:${listing.externalId}`;
}

/**
 * Collapse the same vacancy discovered on several boards.
 *
 * Keeps the first occurrence, so the source order in config decides which URL
 * wins — put the board with the cleaner detail page first.
 */
export function dedupeAcrossSources(listings: JobListing[]): JobListing[] {
  const seen = new Map<string, JobListing>();

  for (const listing of listings) {
    const key = listingKey(listing);
    if (!seen.has(key)) {
      seen.set(key, listing);
    }
  }

  return [...seen.values()];
}
