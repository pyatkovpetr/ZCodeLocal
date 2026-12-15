import assert from "node:assert/strict";
import { test } from "node:test";

import {
  cursorProjectSlug,
  cursorProjectPaths,
  cursorSlugFromTranscript,
} from "../../packages/services/src/foreign-session-import/sessionFiles.ts";

test("Cursor 目录名和真实路径是同一个项目", () => {
  assert.equal(cursorProjectSlug("D:\\WORK\\ORION\\Orion"), "d-WORK-ORION-Orion");
  assert.equal(cursorProjectSlug("E:\\02_Projects\\aidesk"), "e-02-Projects-aidesk");
  assert.equal(cursorProjectSlug("D:\\04_Software\\ZCodePortable"), "d-04-Software-ZCodePortable");
  assert.equal(
    cursorSlugFromTranscript(
      "C:\\Users\\Petr\\.cursor\\projects\\d-WORK-ORION-Orion\\agent-transcripts\\a\\a.jsonl",
    ),
    "d-WORK-ORION-Orion",
  );
});

test("Cursor macOS paths use the project directory slug", () => {
  assert.equal(cursorProjectSlug("/Users/petr/WORK/localsuno"), "Users-petr-WORK-localsuno");
  assert.equal(cursorProjectSlug("/Users/petr/WORK/one_two"), "Users-petr-WORK-one-two");
  assert.equal(cursorProjectSlug("relative/path"), "");
});

test("Cursor cannot pick a project by scan order when two paths share a slug", () => {
  const paths = cursorProjectPaths(["/home/a-b", "/home/a/b", "/home/a-b", "/home/x", "/home/x"]);
  assert.equal(paths.get("home-a-b"), null);
  assert.equal(paths.get("home-x"), "/home/x");
});
