import type { JobListing, JobSource, SourceConfigFor } from "@core/types";

export interface SourceAdapter<T extends JobSource = JobSource> {
  readonly source: T;
  discoverListings(
    config: SourceConfigFor<T>,
    fetchHtml: (url: string, init?: RequestInit) => Promise<string>
  ): Promise<JobListing[]>;
}

export type SourceAdapterMap = {
  [K in JobSource]: SourceAdapter<K>;
};

/**
 * Text a client-side keyword match runs against: title, company, location and
 * any tags the board published. Kept in one place so every no-search feed
 * filters on the same fields.
 */
export function searchHaystack(
  listing: Pick<JobListing, "title" | "company" | "location" | "tags">
): string {
  return [listing.title, listing.company, listing.location ?? "", (listing.tags ?? []).join(" ")]
    .filter(Boolean)
    .join(" ");
}

export interface SelectedSource<T extends JobSource = JobSource> {
  source: T;
  adapter: SourceAdapter<T>;
  config: SourceConfigFor<T>;
}
