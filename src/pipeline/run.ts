import { readFile } from "node:fs/promises";
import { APICallError, RetryError } from "ai";

import { loadRuntimeEnv } from "@core/env";
import { JinaReaderClient } from "@jina/client";
import { DeepSeekMatcher } from "@matching/deepseek-matcher";
import type { ProgressReporter } from "@progress/single-line-progress-reporter";
import { createSourceAdapters } from "@scrapers/index";
import { dedupeAcrossSources } from "@scrapers/fingerprint";
import { filterListingsBySourceAge } from "@scrapers/recency";
import { selectSources } from "@scrapers/select";
import type { SelectedSource, SourceAdapterMap } from "@scrapers/types";
import { PostgresJobRepository } from "@storage/postgres-job-repository";
import { AsyncQueue } from "@pipeline/async-queue";
import { shouldSkipJobForProfile } from "@pipeline/profile-skip";
import type { SourceCheckResult } from "@pipeline/check-sources";
import {
  JOB_SOURCES,
  type JobListing,
  type JobOffer,
  type JobSource,
  type JobStatus,
  type MatchCandidate,
  type MatchResult,
  type PipelineProgressSnapshot,
  ProfileRunConfig,
  StoredJob
} from "@core/types";

export interface RunSummary {
  scanned: number;
  skipped: number;
  fetched: number;
  matched: number;
  rejected: number;
  failed: number;
  stored: number;
  matchedCandidates: MatchCandidate[];
  sourceReports?: SourceCheckResult[];
}

export interface PipelineRepository {
  upsertDiscoveredJob(job: JobListing): Promise<void>;
  getJobStatus(externalId: string): Promise<JobStatus | undefined>;
  getJob(externalId: string): Promise<StoredJob | undefined>;
  markJobFetching(externalId: string): Promise<void>;
  saveFetchedOffer(externalId: string, offerMarkdown: string): Promise<void>;
  markJobScoring(externalId: string): Promise<void>;
  markJobError(externalId: string): Promise<void>;
  saveScoredJob(candidate: MatchCandidate, profileId?: string): Promise<void>;
}

export interface PipelineDependencies {
  adapters: SourceAdapterMap;
  fetchListingHtml(url: string, init?: RequestInit): Promise<string>;
  loadResumeMarkdown(path: string): Promise<string>;
  fetchOfferMarkdown(url: string): Promise<string>;
  scoreOffer(job: JobOffer, resumeMarkdown: string): Promise<MatchResult>;
  countStoredJobs(): Promise<number>;
  repository: PipelineRepository;
}

export interface RunPipelineOptions {
  source?: JobSource;
}

function createProgressSnapshot(): PipelineProgressSnapshot {
  return {
    stage: "discovering",
    discovered: 0,
    skipped: 0,
    queuedFetch: 0,
    fetching: 0,
    queuedScore: 0,
    scoring: 0,
    matched: 0,
    rejected: 0,
    failed: 0,
    activeFetchCompanies: [],
    activeScoreCompanies: []
  };
}

/** Boards behind Cloudflare reject a bare `undici`/`node` UA and stall for ~30 s first. */
const DEFAULT_FETCH_HEADERS: Record<string, string> = {
  "User-Agent":
    "Mozilla/5.0 (compatible; jobetl/1.0; +https://github.com/dandrok/jobetl) AppleWebKit/537.36 (KHTML, like Gecko)",
  "Accept-Language": "en-US,en;q=0.9,pl;q=0.8"
};
const FETCH_TIMEOUT_MS = 20_000;
const FETCH_ATTEMPTS = 2;

/**
 * Merge the caller's headers over the defaults.
 *
 * Built through `Headers` rather than object spread so a `Headers` instance or
 * a `[key, value][]` array is accepted, and so an override is case-insensitive:
 * a caller passing `{"user-agent": ...}` replaces the default rather than being
 * appended to it as a second `User-Agent`.
 */
function mergeHeaders(callerHeaders?: HeadersInit): Headers {
  const headers = new Headers(DEFAULT_FETCH_HEADERS);

  if (callerHeaders) {
    new Headers(callerHeaders).forEach((value, key) => {
      headers.set(key, value);
    });
  }

  return headers;
}

function abortError(): Error {
  const error = new Error("The operation was aborted.");
  error.name = "AbortError";
  return error;
}

/** Sleep that a caller's abort can cut short. */
async function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) {
    throw abortError();
  }

  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);

    function onAbort(): void {
      clearTimeout(timer);
      reject(abortError());
    }

    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Fetch a listing page or feed.
 *
 * Three things the plain `fetch` did not do, each of which cost a source in
 * production: send a browser-ish User-Agent (Cloudflare-fronted boards answer
 * `node` with a slow 503), bound the request with a timeout (one board sat for
 * 30 s before failing), and retry once on 5xx/429.
 *
 * The retry budget belongs to the wrapper, never to the caller: a caller's
 * abort propagates immediately and is not retried, while the wrapper's own
 * timeout is treated as transient and retried.
 */
export async function fetchText(url: string, init?: RequestInit): Promise<string> {
  let lastError: unknown;
  const callerSignal = init?.signal ?? undefined;

  for (let attempt = 1; attempt <= FETCH_ATTEMPTS; attempt += 1) {
    let status: number | undefined;

    try {
      const response = await fetch(url, {
        ...init,
        headers: mergeHeaders(init?.headers),
        signal: callerSignal ?? AbortSignal.timeout(FETCH_TIMEOUT_MS)
      });

      if (response.ok) {
        return await response.text();
      }

      status = response.status;
      lastError = new Error(`Request failed for ${url} with ${response.status}`);
    } catch (error) {
      if (callerSignal?.aborted) {
        throw error;
      }
      lastError = error;
    }

    // A 4xx other than 429 will not improve on a second call: fail now rather
    // than burn the retry budget.
    if (status !== undefined && status < 500 && status !== 429) {
      break;
    }

    if (attempt < FETCH_ATTEMPTS) {
      await sleep(750 * attempt, callerSignal);
    }
  }

  throw lastError instanceof Error ? lastError : new Error(String(lastError));
}

interface DiscoveredSourceResult {
  source: JobSource;
  listings: JobListing[];
  report: SourceCheckResult;
}

async function discoverSourceSafe(
  selectedSource: SelectedSource,
  fetchHtml: (url: string, init?: RequestInit) => Promise<string>,
  capturedWarnings: string[]
): Promise<DiscoveredSourceResult> {
  const start = performance.now();
  try {
    const listings = await selectedSource.adapter.discoverListings(
      selectedSource.config,
      fetchHtml
    );
    const latencyMs = Math.round(performance.now() - start);
    const failurePattern = `[VALIDATION_FAILURE][${selectedSource.source}]`;
    const validationFailures = capturedWarnings.filter((w) => w.includes(failurePattern)).length;
    const status = listings.length === 0 ? ("degraded" as const) : ("ok" as const);
    return {
      source: selectedSource.source,
      listings,
      report: {
        source: selectedSource.source,
        status,
        listings: listings.length,
        latencyMs,
        validationFailures
      }
    };
  } catch (error) {
    const latencyMs = Math.round(performance.now() - start);
    const failurePattern = `[VALIDATION_FAILURE][${selectedSource.source}]`;
    const validationFailures = capturedWarnings.filter((w) => w.includes(failurePattern)).length;
    console.error(
      `Failed to discover listings for source ${selectedSource.source}:`,
      error instanceof Error ? error.message : String(error)
    );
    return {
      source: selectedSource.source,
      listings: [],
      report: {
        source: selectedSource.source,
        status: "error" as const,
        listings: 0,
        latencyMs,
        validationFailures,
        error: error instanceof Error ? error.message : String(error)
      }
    };
  }
}

function dedupeListings(listings: JobListing[]): JobListing[] {
  const uniqueListings = new Map<string, JobListing>();

  for (const listing of listings) {
    if (!uniqueListings.has(listing.externalId)) {
      uniqueListings.set(listing.externalId, listing);
    }
  }

  return [...uniqueListings.values()];
}

function createPipelineDependencies(
  config: ProfileRunConfig,
  overrides: Partial<PipelineDependencies> = {}
): PipelineDependencies {
  const defaultRepository = new PostgresJobRepository(config.databaseUrl);
  const defaultCountStoredJobs = async (): Promise<number> => {
    const jobs = await defaultRepository.listJobs();
    return jobs.length;
  };
  const missingCountStoredJobs = async (): Promise<number> => {
    throw new Error(
      "Pipeline countStoredJobs dependency is required when using a custom repository"
    );
  };
  const repository = overrides.repository ?? defaultRepository;
  let jina: JinaReaderClient | undefined;
  let matcher: DeepSeekMatcher | undefined;

  function ensureClients(): { jina: JinaReaderClient; matcher: DeepSeekMatcher } {
    if (!jina || !matcher) {
      const env = loadRuntimeEnv();
      jina = new JinaReaderClient(env.jinaApiKey);
      matcher = new DeepSeekMatcher(env.deepseekApiKey);
    }

    return { jina, matcher };
  }

  return {
    adapters: overrides.adapters ?? createSourceAdapters(),
    fetchListingHtml: overrides.fetchListingHtml ?? fetchText,
    loadResumeMarkdown: overrides.loadResumeMarkdown ?? ((path: string) => readFile(path, "utf8")),
    fetchOfferMarkdown:
      overrides.fetchOfferMarkdown ??
      (async (url: string) => ensureClients().jina.fetchMarkdown(url)),
    scoreOffer:
      overrides.scoreOffer ??
      (async (job: JobOffer, resumeMarkdown: string) =>
        ensureClients().matcher.scoreOffer(job, resumeMarkdown)),
    countStoredJobs:
      overrides.countStoredJobs ??
      (overrides.repository ? missingCountStoredJobs : defaultCountStoredJobs),
    repository
  };
}

const FATAL_DEEPSEEK_STATUS_CODES = new Set([401, 402, 403, 404]);

function isFatalDeepSeekError(error: unknown): boolean {
  const root = RetryError.isInstance(error) ? (error.lastError ?? error) : error;
  if (APICallError.isInstance(root) && root.statusCode !== undefined) {
    return FATAL_DEEPSEEK_STATUS_CODES.has(root.statusCode);
  }

  const msg = root instanceof Error ? root.message : String(root);
  const lowerMsg = msg.toLowerCase();
  return (
    lowerMsg.includes("401") ||
    lowerMsg.includes("402") ||
    lowerMsg.includes("403") ||
    lowerMsg.includes("unauthorized") ||
    lowerMsg.includes("payment required") ||
    lowerMsg.includes("api key") ||
    lowerMsg.includes("invalid key") ||
    lowerMsg.includes("insufficient balance") ||
    lowerMsg.includes("authentication")
  );
}

export async function runPipeline(
  config: ProfileRunConfig,
  progress?: ProgressReporter,
  dependencyOverrides: Partial<PipelineDependencies> = {},
  options: RunPipelineOptions = {}
): Promise<RunSummary> {
  const dependencies = createPipelineDependencies(config, dependencyOverrides);
  try {
    const snapshot = createProgressSnapshot();
    const activeFetchCompanies = new Map<string, string>();
    const activeScoreCompanies = new Map<string, string>();
    const emitSnapshot = (method: "start" | "update"): void => {
      if (!progress) {
        return;
      }

      const progressSnapshot: PipelineProgressSnapshot = {
        ...snapshot,
        activeFetchCompanies: Array.from(activeFetchCompanies.values()),
        activeScoreCompanies: Array.from(activeScoreCompanies.values())
      };

      progress[method](progressSnapshot);
    };
    const selectedSources = selectSources(config, dependencies.adapters, options.source);
    const warnings: string[] = [];
    const originalWarn = console.warn;
    console.warn = (...args: unknown[]) => {
      warnings.push(args.map(String).join(" "));
      originalWarn(...args);
    };

    let discoveryResults: DiscoveredSourceResult[];
    try {
      discoveryResults = await Promise.all(
        selectedSources.map((selectedSource) =>
          discoverSourceSafe(selectedSource, dependencies.fetchListingHtml, warnings)
        )
      );
    } finally {
      console.warn = originalWarn;
    }

    const sourceReportsMap = new Map<JobSource, SourceCheckResult>(
      discoveryResults.map((r) => [r.source, r.report])
    );
    const sourceReports: SourceCheckResult[] = JOB_SOURCES.map((source) => {
      return (
        sourceReportsMap.get(source) ?? {
          source,
          status: "skipped" as const,
          listings: 0,
          latencyMs: 0,
          validationFailures: 0
        }
      );
    });

    const discoveredListings = discoveryResults.map((r) => r.listings);
    const dedupedListings = dedupeListings(discoveredListings.flat());
    const freshListings = filterListingsBySourceAge(dedupedListings, config.sources);
    const listings = dedupeAcrossSources(freshListings);
    const staleDropped = dedupedListings.length - freshListings.length;
    const duplicatesCollapsed = freshListings.length - listings.length;
    if (staleDropped > 0) {
      warnings.push(`Dropped ${staleDropped} listings older than the per-source window.`);
    }
    if (duplicatesCollapsed > 0) {
      warnings.push(
        `Collapsed ${duplicatesCollapsed} duplicate listings published on several boards.`
      );
    }
    snapshot.discovered = listings.length;
    emitSnapshot("start");
    let resumeMarkdownPromise: Promise<string> | undefined;
    const getResumeMarkdown = async (): Promise<string> => {
      if (!resumeMarkdownPromise) {
        resumeMarkdownPromise = dependencies.loadResumeMarkdown(config.resumeMarkdownPath);
      }

      return resumeMarkdownPromise;
    };
    const summary: RunSummary = {
      scanned: listings.length,
      skipped: 0,
      fetched: 0,
      matched: 0,
      rejected: 0,
      failed: 0,
      stored: 0,
      matchedCandidates: [],
      sourceReports
    };
    const listingsToProcess: JobListing[] = [];

    const batchSize = 10;
    for (let i = 0; i < listings.length; i += batchSize) {
      const batch = listings.slice(i, i + batchSize);
      await Promise.all(
        batch.map(async (listing) => {
          await dependencies.repository.upsertDiscoveredJob(listing);
          const existing = await dependencies.repository.getJob(listing.externalId);
          const currentStatus = existing?.status;
          if (shouldSkipJobForProfile(currentStatus, existing?.profile, config.profileId)) {
            summary.skipped += 1;
            snapshot.skipped += 1;
          } else {
            listingsToProcess.push(listing);
            snapshot.queuedFetch += 1;
          }
        })
      );
    }
    emitSnapshot("update");

    if (listingsToProcess.length > 0) {
      await getResumeMarkdown();
    }

    const fetchWorkerCount = Math.max(config.fetchConcurrency, 1);
    const scoreWorkerCount = Math.max(config.scoreConcurrency, 1);
    const fetchQueue = new AsyncQueue<JobListing>(fetchWorkerCount);
    const scoreQueue = new AsyncQueue<JobOffer>(scoreWorkerCount);
    let fatalError: Error | undefined;
    const abortFatal = (error: Error): void => {
      if (fatalError) {
        return;
      }
      fatalError = error;
      fetchQueue.close();
      scoreQueue.close();
    };

    async function runFetchWorker(): Promise<void> {
      while (true) {
        const listing = await fetchQueue.dequeue();
        if (!listing || fatalError) {
          return;
        }

        snapshot.stage = "fetching";
        snapshot.queuedFetch -= 1;
        snapshot.fetching += 1;
        activeFetchCompanies.set(listing.externalId, listing.company);
        emitSnapshot("update");

        let queuedForScore = false;
        let preserveTerminalStatus = false;

        try {
          const existing = await dependencies.repository.getJob(listing.externalId);
          const isTerminal = existing?.status === "matched" || existing?.status === "rejected";
          preserveTerminalStatus = isTerminal;
          // Avoid wiping a prior profile match with intermediate statuses during re-score.
          if (!isTerminal) {
            await dependencies.repository.markJobFetching(listing.externalId);
          }
          const cachedMarkdown = existing?.offerMarkdown?.trim();
          const offerMarkdown =
            cachedMarkdown && cachedMarkdown.length > 0
              ? cachedMarkdown
              : await dependencies.fetchOfferMarkdown(listing.url);
          if (!cachedMarkdown) {
            await dependencies.repository.saveFetchedOffer(listing.externalId, offerMarkdown);
            summary.fetched += 1;
          }

          if (fatalError) {
            snapshot.fetching -= 1;
            activeFetchCompanies.delete(listing.externalId);
            emitSnapshot("update");
            return;
          }

          snapshot.fetching -= 1;
          activeFetchCompanies.delete(listing.externalId);
          snapshot.queuedScore += 1;
          queuedForScore = true;
          emitSnapshot("update");
          await scoreQueue.enqueue({ ...listing, offerMarkdown });
        } catch (error) {
          if (queuedForScore) {
            snapshot.queuedScore -= 1;
          } else {
            snapshot.fetching -= 1;
            activeFetchCompanies.delete(listing.externalId);
          }

          if (fatalError) {
            emitSnapshot("update");
            return;
          }

          if (!preserveTerminalStatus) {
            try {
              await dependencies.repository.markJobError(listing.externalId);
            } catch (markError) {
              console.error(
                `\nFailed to mark job error for ${listing.company} (${listing.url}):`,
                markError instanceof Error ? markError.message : String(markError)
              );
            }
          }
          summary.failed += 1;
          snapshot.failed += 1;
          emitSnapshot("update");
          console.error(
            `\nFailed to fetch offer for ${listing.company} (${listing.url}):`,
            error instanceof Error ? error.message : String(error)
          );
        }
      }
    }

    async function runScoreWorker(): Promise<void> {
      while (true) {
        const offer = await scoreQueue.dequeue();
        if (!offer || fatalError) {
          return;
        }

        snapshot.stage = "scoring";
        snapshot.queuedScore -= 1;
        snapshot.scoring += 1;
        activeScoreCompanies.set(offer.externalId, offer.company);
        emitSnapshot("update");

        let preserveTerminalStatus = false;
        try {
          const existingForScore = await dependencies.repository.getJob(offer.externalId);
          const isTerminal =
            existingForScore?.status === "matched" || existingForScore?.status === "rejected";
          preserveTerminalStatus = isTerminal;
          if (!isTerminal) {
            await dependencies.repository.markJobScoring(offer.externalId);
          }
          const resumeMarkdown = await getResumeMarkdown();
          const match = await dependencies.scoreOffer(offer, resumeMarkdown);
          const candidate: MatchCandidate = {
            job: offer,
            match: {
              ...match,
              shouldSave: match.score >= config.matchThreshold
            }
          };

          await dependencies.repository.saveScoredJob(candidate, config.profileId);
          snapshot.scoring -= 1;
          activeScoreCompanies.delete(offer.externalId);
          if (candidate.match.shouldSave) {
            summary.matched += 1;
            snapshot.matched += 1;
            summary.matchedCandidates.push(candidate);
          } else {
            summary.rejected += 1;
            snapshot.rejected += 1;
          }
          emitSnapshot("update");
        } catch (error) {
          const fatalWrapped = isFatalDeepSeekError(error)
            ? new Error(
                `Fatal DeepSeek API Error: ${error instanceof Error ? error.message : String(error)}. Aborting pipeline.`,
                { cause: error }
              )
            : undefined;
          if (fatalWrapped) {
            abortFatal(fatalWrapped);
          }

          snapshot.scoring -= 1;
          activeScoreCompanies.delete(offer.externalId);
          if (!preserveTerminalStatus) {
            try {
              await dependencies.repository.markJobError(offer.externalId);
            } catch (markError) {
              console.error(
                `\nFailed to mark job error for ${offer.company} (${offer.url}):`,
                markError instanceof Error ? markError.message : String(markError)
              );
            }
          }
          summary.failed += 1;
          snapshot.failed += 1;
          emitSnapshot("update");
          console.error(
            `\nFailed to score offer for ${offer.company} (${offer.url}):`,
            error instanceof Error ? error.message : String(error)
          );

          if (fatalWrapped) {
            throw fatalWrapped;
          }
        }
      }
    }

    const scoreWorkers = Array.from({ length: scoreWorkerCount }, () => runScoreWorker());
    const scoreWorkersSettled = Promise.allSettled(scoreWorkers);
    const fetchWorkers = Array.from({ length: fetchWorkerCount }, () => runFetchWorker());

    let workerFailure: unknown;
    try {
      try {
        for (const listing of listingsToProcess) {
          if (fatalError) {
            break;
          }
          await fetchQueue.enqueue(listing);
        }
      } catch (error) {
        if (!fatalError) {
          throw error;
        }
      } finally {
        fetchQueue.close();
      }

      await Promise.all(fetchWorkers);
    } catch (error) {
      if (!fatalError) {
        workerFailure = error;
      }
    } finally {
      fetchQueue.close();
      await Promise.allSettled(fetchWorkers);
      scoreQueue.close();
    }

    const scoreResults = await scoreWorkersSettled;
    if (fatalError) {
      throw fatalError;
    }
    if (workerFailure !== undefined) {
      throw workerFailure;
    }
    const rejectedScore = scoreResults.find(
      (result): result is PromiseRejectedResult => result.status === "rejected"
    );
    if (rejectedScore) {
      throw rejectedScore.reason;
    }

    summary.stored = await dependencies.countStoredJobs();
    snapshot.stage = "done";
    emitSnapshot("update");

    return summary;
  } finally {
    if (!dependencyOverrides.repository) {
      await dependencies.repository.close();
    }
  }
}
