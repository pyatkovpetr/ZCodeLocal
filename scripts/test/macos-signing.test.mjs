import assert from "node:assert/strict";
import { test } from "node:test";
import { resolveMacSigning, finishMacSigning } from "../macos-signing.mjs";

const env = {
  ZCODE_MAC_SIGN_MODE: "developer-id",
  APPLE_SIGNING_IDENTITY: "Developer ID Application: Example (ABCDEFGHIJ)",
  ZCODE_NOTARY_PROFILE: "release",
};

test("local signing never needs Apple credentials", async () => {
  const plan = resolveMacSigning({});
  assert.equal(plan.identity, "-");
  const calls = [];
  await finishMacSigning(plan, "/tmp/Test.app", "dev.zcode.app", async (cmd) => {
    calls.push(cmd);
    return { stderr: "Identifier=dev.zcode.app\nSignature=adhoc\n" };
  });
  assert.deepEqual(calls, ["codesign", "codesign"]);
});

test("reject invalid mode, missing credentials and conflicting legacy settings", () => {
  for (const options of [
    { ZCODE_MAC_SIGN_MODE: "typo" },
    { ZCODE_ENABLE_MAC_SIGN: "1" },
    { ...env, ZCODE_NOTARY_PROFILE: "" },
    { ...env, APPLE_SIGNING_IDENTITY: "-" },
    { ZCODE_ENABLE_MAC_SIGN: "1", ZCODE_MAC_SIGN_MODE: "adhoc" },
  ]) {
    assert.throws(() => resolveMacSigning(options));
  }
  assert.equal(
    resolveMacSigning({ ...env, ZCODE_MAC_SIGN_MODE: undefined, ZCODE_ENABLE_MAC_SIGN: "1" })
      .identity,
    "Example (ABCDEFGHIJ)",
  );
});

test("official app and disk image require separate acceptance and stapling", async () => {
  for (const file of ["/tmp/Test.app", "/tmp/Test.dmg"]) {
    const calls = [];
    await finishMacSigning(resolveMacSigning(env), file, "dev.zcode.app", async (cmd, args) => {
      calls.push([cmd, ...args].join(" "));
      return {
        stderr:
          "Identifier=dev.zcode.app\nAuthority=Developer ID Application: Example (ABCDEFGHIJ)\n",
        stdout: '{"status":"Accepted"}',
      };
    });
    assert.equal(
      calls.some((s) => s.startsWith("ditto")),
      file.endsWith(".app"),
    );
    assert.match(calls.at(-3), /stapler staple/);
    assert.match(calls.at(-2), /stapler validate/);
    assert.match(calls.at(-1), /spctl/);
  }
});

test("wrong signature or rejection aborts before stapling", async () => {
  const plan = resolveMacSigning(env);
  for (const stderr of [
    "Signature=adhoc",
    "Authority=Developer ID Application: Example (ABCDEFGHIJ)",
  ]) {
    await assert.rejects(
      finishMacSigning(plan, "/tmp/Test.dmg", "", async (cmd, args) => {
        assert.notEqual(args[0], "stapler");
        return { stderr, stdout: '{"status":"Invalid"}' };
      }),
      /signature|Invalid/,
    );
  }
});
