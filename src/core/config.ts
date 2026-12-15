import "dotenv/config";
import type { RunConfig, SourceConfigMap } from "@core/types";

if (!process.env.DATABASE_URL) {
  throw new Error("DATABASE_URL environment variable is not set.");
}

// Search terms are title/skill driven on most boards, so one broad term is not
// enough. Each source splits its maxListings budget across these terms.
const softwareKeywords = ["javascript", "typescript", "react", "node.js", "frontend", "fullstack"];
// Bulldogjob's skill slugs are case-sensitive and expect display casing.
const softwareBulldogjobKeywords = [
  "JavaScript",
  "TypeScript",
  "React",
  "Node.js",
  "Frontend",
  "Fullstack"
];
// Specific Applied AI terms run before broad "ai" so they claim budget before
// generic AI noise; "machine learning" and bare "python"/"fastapi" are omitted
// to avoid ML-research and non-AI CRUD backend waste before LLM scoring.
const aiKeywords = ["llm", "genai", "langchain", "langgraph", "rag", "ai"];
const aiBulldogjobKeywords = ["LLM", "AI", "GenAI"];

const softwareSources: SourceConfigMap = {
  justjoinit: {
    enabled: true,
    baseUrl: "https://justjoin.it",
    maxListings: 200,
    filters: {
      keywords: softwareKeywords,
      withSalaryOnly: false
    }
  },
  // Disabled: nofluffjobs.com is the only source without an AAAA record, and
  // production runs on an IPv6-only host with no IPv4 egress (see
  // deployment.md). Re-enable only where IPv4 egress exists — a public IPv4,
  // Cloud NAT (~$32/mo), or a WARP SOCKS5 proxy for this fetcher alone.
  nofluffjobs: {
    enabled: false,
    baseUrl: "https://nofluffjobs.com",
    maxListings: 200,
    filters: {
      keywords: softwareKeywords
    }
  },
  bulldogjob: {
    enabled: true,
    baseUrl: "https://bulldogjob.com",
    maxListings: 200,
    filters: {
      keywords: softwareBulldogjobKeywords
    }
  },
  pracujpl: {
    enabled: true,
    baseUrl: "https://it.pracuj.pl",
    maxListings: 200,
    filters: {
      keywords: softwareKeywords
    }
  },
  thesmartjobs: {
    enabled: true,
    baseUrl: "https://thesmartjobs.com",
    maxListings: 200,
    filters: {
      category: "it-03989325",
      sort: "freshness"
    }
  },
  // Remote feeds: RSS/JSON, no server-side keyword search, so the terms are
  // matched client-side. maxAgeDays keeps a first run from backfilling the
  // board's archive; maxListings caps what one source can add to the email.
  weworkremotely: {
    enabled: false,
    baseUrl: "https://weworkremotely.com",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: softwareKeywords
    }
  },
  remoteok: {
    enabled: false,
    baseUrl: "https://remoteok.com",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: softwareKeywords
    }
  },
  himalayas: {
    enabled: false,
    baseUrl: "https://himalayas.app",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: softwareKeywords
    }
  }
};

const aiSources: SourceConfigMap = {
  justjoinit: {
    enabled: true,
    baseUrl: "https://justjoin.it",
    maxListings: 200,
    filters: {
      keywords: aiKeywords,
      withSalaryOnly: false
    }
  },
  // Disabled for the same reason as the software profile: IPv4-only board on an
  // IPv6-only host (see deployment.md).
  nofluffjobs: {
    enabled: false,
    baseUrl: "https://nofluffjobs.com",
    maxListings: 200,
    filters: {
      keywords: aiKeywords
    }
  },
  bulldogjob: {
    enabled: true,
    baseUrl: "https://bulldogjob.com",
    maxListings: 200,
    filters: {
      keywords: aiBulldogjobKeywords
    }
  },
  pracujpl: {
    enabled: true,
    baseUrl: "https://it.pracuj.pl",
    maxListings: 200,
    filters: {
      keywords: aiKeywords
    }
  },
  thesmartjobs: {
    // No reliable AI category slug yet — leave disabled for this profile
    enabled: false,
    baseUrl: "https://thesmartjobs.com",
    maxListings: 200,
    filters: {
      category: "it-03989325",
      sort: "freshness"
    }
  },
  weworkremotely: {
    enabled: false,
    baseUrl: "https://weworkremotely.com",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: aiKeywords
    }
  },
  remoteok: {
    enabled: false,
    baseUrl: "https://remoteok.com",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: aiKeywords
    }
  },
  himalayas: {
    enabled: false,
    baseUrl: "https://himalayas.app",
    maxListings: 60,
    maxAgeDays: 14,
    filters: {
      keywords: aiKeywords
    }
  }
};

export const config: RunConfig = {
  databaseUrl: process.env.DATABASE_URL,
  fetchConcurrency: 10,
  scoreConcurrency: 10,
  profiles: {
    software: {
      enabled: true,
      resumeMarkdownPath: "./cv.md",
      matchThreshold: 0.78,
      emailSubjectPrefix: "JobETL [software]",
      sources: softwareSources
    },
    ai: {
      enabled: true,
      resumeMarkdownPath: "./cv-ai.md",
      matchThreshold: 0.75,
      emailSubjectPrefix: "JobETL [ai]",
      sources: aiSources
    }
  }
};
