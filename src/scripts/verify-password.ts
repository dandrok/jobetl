import "dotenv/config";
import * as argon2 from "argon2";
import { digestParameters, digestUsesCurrentOptions, readPassword } from "./prompt-password";

/**
 * Checks a candidate password against the Argon2id digest in `.env`.
 *
 * This cannot recover a forgotten password -- Argon2id is one-way. What it can
 * do is answer "is the password I think I set the one the server will accept?",
 * which is the question that actually locks people out of a fresh deployment.
 *
 * Usage:
 *   npm run verify:password
 *   DASHBOARD_PASSWORD_HASH='$argon2id$...' npm run verify:password
 *   npm run verify:password -- --hash '$argon2id$...'
 */
function digestFromArgs(argv: string[]): string | undefined {
  const index = argv.indexOf("--hash");
  if (index === -1) return undefined;
  return argv[index + 1];
}

/**
 * `.env` values are usually quoted because the digest contains `$`. dotenv
 * strips a matching pair, but a line pasted with the variable name still on it
 * is a common mistake, so accept both shapes.
 */
function normaliseDigest(raw: string): string {
  let value = raw.trim();
  const assignment = /^DASHBOARD_PASSWORD_HASH\s*=\s*(.*)$/s.exec(value);
  if (assignment) value = assignment[1].trim();
  if (
    (value.startsWith("'") && value.endsWith("'")) ||
    (value.startsWith('"') && value.endsWith('"'))
  ) {
    value = value.slice(1, -1);
  }
  return value;
}

async function run() {
  const raw = digestFromArgs(process.argv.slice(2)) ?? process.env.DASHBOARD_PASSWORD_HASH;

  if (!raw || raw.trim() === "") {
    console.error("DASHBOARD_PASSWORD_HASH is not set.");
    console.error("Pass it with --hash '<digest>' or export it before running.");
    process.exit(2);
  }

  const digest = normaliseDigest(raw);
  if (!digest.startsWith("$argon2")) {
    console.error("That does not look like an Argon2id digest.");
    console.error(`Got: ${digest.slice(0, 12)}... (${digest.length} chars)`);
    process.exit(2);
  }

  console.log(`Digest parameters: ${digestParameters(digest)}`);
  if (!digestUsesCurrentOptions(digest)) {
    console.log(
      "Warning: this digest was made with different cost parameters than the " +
        "current ARGON2_OPTIONS. It still works (argon2.verify reads the cost " +
        "from the digest), but the server warns about it at boot."
    );
  }

  // Never trim: the login endpoint hashes exactly what the client sends.
  const candidate = await readPassword("Dashboard password: ");

  const matches = await argon2.verify(digest, candidate);
  console.log(matches ? "MATCH - this password unlocks the dashboard." : "NO MATCH.");

  process.exitCode = matches ? 0 : 1;
}

run().catch((error) => {
  console.error("Verification failed:", error);
  process.exit(1);
});
