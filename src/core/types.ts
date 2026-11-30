import { z } from "zod";

export const JOB_SOURCES = [
  "justjoinit",
  "nofluffjobs",
  "bulldogjob",
  "pracujpl",
  "thesmartjobs",
  "weworkremotely",
  "remoteok",
  "himalayas"
] as const;

export const JobSourceSchema = z.enum(JOB_SOURCES);
export type JobSource = z.infer<typeof JobSourceSchema>;

export const JobListingSchema = z.object({
  externalId: z.string().min(1, "externalId cannot be empty"),
  source: JobSourceSchema,
  url: z.string().url("Must be a valid URL"),
  title: z.string().min(2, "title is too short"),
  company: z.string().min(1, "company cannot be empty"),
  salaryText: z.string().min(1).optional(),
  location: z.string().min(1).optional(),
  /** Skills/categories the board itself published, used for keyword matching. */
  tags: z.array(z.string()).optional(),
  /**
   * When the board says the ad was published. Feeds that expose it (RSS
   * `pubDate`, JSON `date`/`pubDate`) fill it so the pipeline can drop stale
   * listings; boards that hide it leave it undefined and are kept.
   */
  postedAt: z.string().datetime().optional(),
  discoveredAt: z.string().datetime().optional()
});

export type JobListing = z.infer<typeof JobListingSchema>;

export interface JobOffer extends JobListing {
  offerMarkdown: string;
}

export interface MatchResult {
  score: number;
  reason: string;
  summary: string;
  shouldSave: boolean;
}

export interface MatchCandidate {
  job: JobOffer;
  match: MatchResult;
}

export type JobStatus =
  | "discovered"
  | "fetching"
  | "fetched"
  | "scoring"
  | "scored"
  | "matched"
  | "rejected"
  | "error";

export type PipelineStage = "discovering" | "fetching" | "scoring" | "mixed" | "done";

export interface PipelineProgressSnapshot {
  stage: PipelineStage;
  discovered: number;
  skipped: number;
  queuedFetch: number;
  fetching: number;
  queuedScore: number;
  scoring: number;
  matched: number;
  rejected: number;
  failed: number;
  activeFetchCompanies: string[];
  activeScoreCompanies: string[];
}

export interface StoredJob {
  externalId: string;
  source: JobSource;
  url: string;
  title: string;
  company: string;
  salaryText?: string;
  location?: string;
  offerMarkdown?: string;
  matchScore?: number;
  matchReason?: string;
  summary?: string;
  /** Scoring lane: software | ai | both | null (legacy untagged). */
  profile?: string | null;
  status: JobStatus;
  isApplied?: boolean;
  isNotInterested?: boolean;
  postedAt?: string | null;
  appliedAt?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface JustJoinItSearchFilters {
  /** Single-term search (legacy). Prefer `keywords` for new configs. */
  keyword?: string;
  /** Search terms for this source. Budget is split across them via maxListings. */
  keywords?: string[];
  categorySlug?: string;
  location?: string;
  workingMode?: "remote" | "hybrid" | "office";
  experienceLevel?: "junior" | "mid" | "senior" | "manager";
  minSalary?: number;
  salaryCurrency?: string;
  withSalaryOnly?: boolean;
}

export interface NoFluffJobsSearchFilters {
  /** Single-term search (legacy). Prefer `keywords` for new configs. */
  keyword?: string;
  /** Search terms for this source. Budget is split across them via maxListings. */
  keywords?: string[];
  location?: string;
}

export interface BulldogjobSearchFilters {
  /** Single-term search (legacy). Prefer `keywords` for new configs. */
  keyword?: string;
  /** Search terms for this source. Budget is split across them via maxListings. */
  keywords?: string[];
}

export interface PracujPlSearchFilters {
  /** Single-term search (legacy). Prefer `keywords` for new configs. */
  keyword?: string;
  /** Search terms for this source. Budget is split across them via maxListings. */
  keywords?: string[];
  location?: string;
}

export interface TheSmartJobsSearchFilters {
  category?: string;
  sort?: string;
}

export interface WeWorkRemotelySearchFilters {
  /** Single-term search (legacy). Prefer `keywords`. */
  keyword?: string;
  /** Match terms tested against title + company + region, client-side. */
  keywords?: string[];
  /** RSS feed slugs, e.g. `remote-programming-jobs`. Defaults to two programming feeds. */
  categories?: string[];
  /** Drop ads restricted to regions that exclude Europe. Defaults to true. */
  polandOnly?: boolean;
}

export interface RemoteOkSearchFilters {
  /** Single-term search (legacy). Prefer `keywords`. */
  keyword?: string;
  /** Match terms tested against title + company + location, client-side. */
  keywords?: string[];
  /** Drop ads restricted to regions that exclude Europe. Defaults to true. */
  polandOnly?: boolean;
}

export interface HimalayasSearchFilters {
  /** Single-term search (legacy). Prefer `keywords`. */
  keyword?: string;
  /** Match terms tested against title + company + location, client-side. */
  keywords?: string[];
  /** Drop ads restricted to regions that exclude Europe. Defaults to true. */
  polandOnly?: boolean;
}

export type SearchFilters = JustJoinItSearchFilters;

export interface SourceConfig<TFilters = SearchFilters> {
  enabled: boolean;
  baseUrl: string;
  filters: TFilters;
  maxListings: number;
  /**
   * How many days back a run may reach for this source. Undated listings are
   * always kept; sources without a window fall back to 14 days. This is what
   * stops a newly enabled board from backfilling its archive into one email.
   */
  maxAgeDays?: number;
}

export interface SourceConfigMap {
  justjoinit: SourceConfig<JustJoinItSearchFilters>;
  nofluffjobs: SourceConfig<NoFluffJobsSearchFilters>;
  bulldogjob: SourceConfig<BulldogjobSearchFilters>;
  pracujpl: SourceConfig<PracujPlSearchFilters>;
  thesmartjobs: SourceConfig<TheSmartJobsSearchFilters>;
  /**
   * Remote feeds are optional so an existing config (or test fixture) without
   * them keeps working: `selectSources` skips a source that has no config entry.
   */
  weworkremotely?: SourceConfig<WeWorkRemotelySearchFilters>;
  remoteok?: SourceConfig<RemoteOkSearchFilters>;
  himalayas?: SourceConfig<HimalayasSearchFilters>;
}

export type SourceConfigFor<T extends JobSource> = SourceConfigMap[T];

/** Built-in profile ids; config may add more string keys later. */
export const PROFILE_IDS = ["software", "ai"] as const;
export type BuiltinProfileId = (typeof PROFILE_IDS)[number];
export type ProfileId = string;

export interface ProfileConfig {
  enabled: boolean;
  resumeMarkdownPath: string;
  matchThreshold: number;
  emailSubjectPrefix: string;
  sources: SourceConfigMap;
}

/**
 * Global scrape config: shared DB/concurrency + named profiles.
 * Each profile owns its resume/match brief, threshold, and source filters.
 */
export interface RunConfig {
  databaseUrl: string;
  fetchConcurrency: number;
  scoreConcurrency: number;
  profiles: Record<ProfileId, ProfileConfig>;
}

/**
 * Resolved inputs for a single pipeline execution (one profile).
 * Pipeline code uses this shape so it stays independent of multi-profile orchestration.
 */
export interface ProfileRunConfig {
  profileId: ProfileId;
  databaseUrl: string;
  resumeMarkdownPath: string;
  matchThreshold: number;
  fetchConcurrency: number;
  scoreConcurrency: number;
  sources: SourceConfigMap;
  emailSubjectPrefix: string;
}

export interface RuntimeEnv {
  jinaApiKey: string;
  deepseekApiKey: string;
  resendApiKey?: string;
  senderEmail?: string;
  recipientEmail?: string;
}

export interface NotionSyncEnv {
  notionToken: string;
  notionDatabaseId: string;
}

export interface ServerEnv {
  passwordHash: string;
  port: number;
  host: string;
  isProduction: boolean;
  trustProxy: boolean;
  corsAllowedOrigin: string;
}
