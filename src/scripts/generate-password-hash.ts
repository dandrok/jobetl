import * as argon2 from "argon2";
import { ARGON2_OPTIONS } from "@server/auth/password";
import { readPassword } from "./prompt-password";

async function run() {
  // Never trim: the login endpoint hashes exactly what the client sends, so
  // normalising here would produce a digest the real password cannot match.
  const password = await readPassword("Dashboard password: ");

  if (password.length < 12) {
    console.error("Password must be at least 12 characters.");
    process.exit(1);
  }

  // Input is not echoed, so a typo would otherwise yield a hash for a password
  // nobody knows.
  if ((await readPassword("Confirm password:    ")) !== password) {
    console.error("Passwords do not match.");
    process.exit(1);
  }

  const hash = await argon2.hash(password, ARGON2_OPTIONS);
  const { memoryCost, timeCost, parallelism } = ARGON2_OPTIONS;

  console.log(`Argon2id - m=${memoryCost} KiB, t=${timeCost}, p=${parallelism}`);
  console.log("\nAdd this line to .env (single quotes matter - the hash contains $):\n");
  console.log(`DASHBOARD_PASSWORD_HASH='${hash}'\n`);
  console.log("Check it later with: npm run verify:password\n");
}

run().catch((error) => {
  console.error("Failed to generate hash:", error);
  process.exit(1);
});
