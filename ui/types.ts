export type FilterMode = "matched" | "all" | "rejected" | "applied" | "not-interested";
export type TriStateFilter = "all" | "only" | "hide";
export type SortMode = "score" | "date";

export interface StoredJob {
  externalId: string;
  source: string;
  title: string;
  company: string;
  url: string;
  location?: string;
  salaryText?: string;
  status: "matched" | "rejected";
  matchScore?: number;
  matchReason?: string;
  createdAt: string;
  isApplied: boolean;
  isNotInterested: boolean;
  appliedAt?: string;
}
