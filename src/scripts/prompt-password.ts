import { ARGON2_OPTIONS } from "@server/auth/password";

const CTRL_C = String.fromCharCode(3);
const CTRL_D = String.fromCharCode(4);
const ERASE = new Set([String.fromCharCode(127), String.fromCharCode(8)]);

// Input can arrive faster than it is consumed -- piped stdin delivers every
// line in a single chunk -- so leftovers persist between prompts.
let buffered = "";

function applyErase(line: string): string {
  let out = "";
  for (const char of line) {
    if (ERASE.has(char)) {
      out = out.slice(0, -1);
    } else {
      out += char;
    }
  }
  return out;
}

/** Pulls one complete line out of the buffer, or null if none has arrived yet. */
function takeLine(): string | null {
  let end = -1;
  for (let i = 0; i < buffered.length; i += 1) {
    const char = buffered[i];
    if (char === "\n" || char === "\r" || char === CTRL_D) {
      end = i;
      break;
    }
  }
  if (end === -1) return null;

  const line = buffered.slice(0, end);
  let next = end + 1;
  if (buffered[end] === "\r" && buffered[next] === "\n") next += 1;
  buffered = buffered.slice(next);
  return applyErase(line);
}

/**
 * Prompts for a password without echoing it.
 *
 * Read from stdin rather than argv: command-line arguments land in shell
 * history and are visible to any local user via `ps`.
 */
export function readPassword(prompt: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const input = process.stdin;
    const output = process.stdout;

    output.write(prompt);

    const ready = takeLine();
    if (ready !== null) {
      output.write("\n");
      resolve(ready);
      return;
    }

    const cleanup = () => {
      input.off("data", onData);
      input.off("end", onEnd);
      if (input.isTTY) input.setRawMode(false);
      input.pause();
      output.write("\n");
    };

    const onData = (chunk: string) => {
      if (chunk.includes(CTRL_C)) {
        cleanup();
        reject(new Error("Aborted"));
        return;
      }
      buffered += chunk;
      const line = takeLine();
      if (line !== null) {
        cleanup();
        resolve(line);
      }
    };

    // Input closed without a trailing newline.
    const onEnd = () => {
      const rest = applyErase(buffered);
      buffered = "";
      cleanup();
      resolve(rest);
    };

    // Raw mode stops the terminal echoing keystrokes; piped input has no TTY
    // and needs no suppression.
    if (input.isTTY) input.setRawMode(true);
    input.setEncoding("utf8");
    input.resume();
    input.on("data", onData);
    input.on("end", onEnd);
  });
}

/** The Argon2 cost parameters encoded in a digest, for display. */
export function digestParameters(hash: string): string {
  const match = /^\$argon2id\$v=\d+\$m=(\d+),t=(\d+),p=(\d+)\$/.exec(hash);
  if (!match) return "not an Argon2id digest";
  const [, memory, time, parallel] = match;
  return `m=${memory} KiB, t=${time}, p=${parallel}`;
}

/** True when a digest was produced with the current ARGON2_OPTIONS. */
export function digestUsesCurrentOptions(hash: string): boolean {
  return (
    digestParameters(hash) ===
    `m=${ARGON2_OPTIONS.memoryCost} KiB, t=${ARGON2_OPTIONS.timeCost}, p=${ARGON2_OPTIONS.parallelism}`
  );
}
