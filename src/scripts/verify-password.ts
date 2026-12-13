import * as argon2 from "argon2";
import { digestParameters, digestUsesCurrentOptions, readPassword } from "./prompt-password";

/**
 * Checks a candidate password against an Argon2id digest.
 *
 * Argon2id is one-way: this cannot recover a forgotten password. It answers the
 * other question -- "is the password I think I set the one this digest accepts?"
 *
 * The digest is passed explicitly and is never read from `.env`: an implicit
 * lookup silently checks whichever hash happens to be in the file, which is
 * exactly the wrong thing when you are comparing a digest from another machine.
 *
 * Usage:
 *   npm run verify:password -- --hash '$argon2id$v=19$m=19456,t=2,p=1$...'
 *
 * The candidate password is read from stdin without echo, never from argv.
 */
const USAGE = `Usage:
  npm run verify:password -- --hash '<digest>'

The digest is required. The password is then read from stdin (not echoed).
Exit codes: 0 = match, 1 = no match, 2 = bad arguments.`;

function digestFromArgs(argv: string[]): string | undefined {
  const index = argv.indexOf("--hash");
  if (index === -1) return undefined;
  return argv[index + 1];
}

/**
 * `.env` values are usually quoted because the digest contains `$`, and copying
 * the whole line is the common shape, so accept that too.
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
  const raw = digestFromArgs(process.argv.slice(2));

  if (!raw || raw.trim() === "") {
    console.error("Missing --hash.\n");
    console.error(USAGE);
    process.exit(2);
  }

  const digest = normaliseDigest(raw);
  if (!digest.startsWith("$argon2")) {
    console.error("That does not look like an Argon2id digest.");
    console.error(`Got: ${digest.slice(0, 12)}... (${digest.length} chars)\n`);
    console.error(USAGE);
    process.exit(2);
  }

  console.log(`Digest parameters: ${digestParameters(digest)}`);
  if (!digestUsesCurrentOptions(digest)) {
    console.log(
      "Note: this digest was made with different cost parameters than the " +
        "current ARGON2_OPTIONS. It still verifies (argon2.verify reads the cost " +
        "from the digest), but the server warns about it at boot."
    );
  }

  // Never trim: the login endpoint hashes exactly what the client sends.
  const candidate = await readPassword("Password to check: ");

  // The digest itself is a common thing to paste here by mistake; verifying it
  // as a password would only ever produce a confusing NO MATCH.
  if (candidate.startsWith("$argon2")) {
    console.error(
      "\nThat is a digest, not a password. Pass it with --hash and type the password here."
    );
    process.exit(2);
  }

  if (candidate === "") {
    console.error("\nEmpty password (did stdin close early?).");
    process.exit(2);
  }

  const matches = await argon2.verify(digest, candidate);
  console.log(matches ? "MATCH - this password unlocks the dashboard." : "NO MATCH.");

  process.exitCode = matches ? 0 : 1;
}

run().catch((error) => {
  console.error("Verification failed:", error);
  process.exit(1);
});
