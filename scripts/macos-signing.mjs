import { execFile } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

export function resolveMacSigning(env) {
  const legacy = env.ZCODE_ENABLE_MAC_SIGN === "1";
  const mode = env.ZCODE_MAC_SIGN_MODE ?? (legacy ? "developer-id" : "adhoc");
  if (mode === "adhoc" && !legacy) return { mode, identity: "-" };
  if (mode !== "developer-id")
    throw new Error("Invalid or conflicting ZCODE_MAC_SIGN_MODE: use adhoc or developer-id");
  const identity = (env.APPLE_SIGNING_IDENTITY || env.CSC_NAME || "")
    .trim()
    .replace(/^Developer ID Application:\s*/, "");
  const profile = env.ZCODE_NOTARY_PROFILE?.trim();
  if (!identity || identity === "-" || !profile) {
    throw new Error(
      "developer-id requires APPLE_SIGNING_IDENTITY or CSC_NAME and ZCODE_NOTARY_PROFILE",
    );
  }
  return { mode, identity, profile };
}

async function submit(file, profile, execute) {
  const { stdout } = await execute("xcrun", [
    "notarytool",
    "submit",
    file,
    "--keychain-profile",
    profile,
    "--wait",
    "--output-format",
    "json",
  ]);
  const result = JSON.parse(stdout);
  if (result.status !== "Accepted") throw new Error(`Notarization ${result.status}: ${result.id}`);
}

export async function finishMacSigning(plan, file, appId, execute = run) {
  const app = file.endsWith(".app");
  await execute("codesign", ["--verify", "--strict", ...(app ? ["--deep"] : []), file]);
  const { stderr } = await execute("codesign", ["-dv", "--verbose=4", file]);
  const fields = stderr.split("\n");
  if (app && !fields.includes(`Identifier=${appId}`))
    throw new Error(`Incorrect signature identifier: ${file}`);
  if (plan.mode === "adhoc") {
    if (!fields.includes("Signature=adhoc")) throw new Error(`Expected ad-hoc signature: ${file}`);
    return;
  }
  if (
    !fields.some(
      (line) =>
        line.startsWith("Authority=Developer ID Application: ") && line.includes(plan.identity),
    )
  ) {
    throw new Error(`Expected Developer ID Application signature: ${file}`);
  }
  if (app) {
    const dir = await mkdtemp(join(tmpdir(), "zcode-notary-"));
    try {
      const archive = join(dir, "application.zip");
      await execute("ditto", ["-c", "-k", "--keepParent", file, archive]);
      await submit(archive, plan.profile, execute);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  } else {
    await submit(file, plan.profile, execute);
  }
  await execute("xcrun", ["stapler", "staple", file]);
  await execute("xcrun", ["stapler", "validate", file]);
  await execute("spctl", [
    "--assess",
    "--verbose",
    "--type",
    ...(app ? ["execute"] : ["open", "--context", "context:primary-signature"]),
    file,
  ]);
}
