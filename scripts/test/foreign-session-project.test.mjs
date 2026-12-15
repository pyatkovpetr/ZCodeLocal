import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setDataBaseDir } from "../../packages/services/src/paths.ts";
import { TaskIndexRepo } from "../../packages/services/src/session/taskIndexRepo.ts";
import { persistForeignSessionImport } from "../../packages/services/src/zcode-agent/persistForeignSessionImport.ts";

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), "foreign-project-"));
  setDataBaseDir(root);
  const repo = new TaskIndexRepo(undefined, "local", join(root, "index.sqlite"));
  t.after(async () => {
    repo.close();
    setDataBaseDir(null);
    await rm(root, { recursive: true, force: true });
  });
  const projects = await repo.getProjectRepository();
  const save = (linkedProjectId, sessionId = "one") =>
    persistForeignSessionImport({
      taskIndexRepo: repo,
      workspacePath: root,
      migrationSource: "codex",
      linkedProjectId,
      transcript: {
        source: "codex",
        workspacePath: root,
        sessionId,
        title: "example",
        createdAt: 100,
        updatedAt: 200,
        messages: [{ role: "user", content: "test", timestamp: 100 }],
      },
    });
  return { root, save, projects, repo };
}

test("missing project rolls back the task instead of silently importing it unassigned", async (t) => {
  const { save, projects } = await fixture(t);
  await assert.rejects(save("missing"), /project/);
  assert.equal(projects.readTree().tasks.length, 0);
});

test("a mismatched project cannot acquire the source directory", async (t) => {
  const { root, save, projects } = await fixture(t);
  const other = projects.saveProject({ roots: [join(root, "other")] });
  await assert.rejects(save(other.id), /project/);
  assert.equal(projects.readTree().tasks.length, 0);
  assert.equal(projects.readTree().projects[0].roots.length, 1);
});

test("retry attaches an unassigned import exactly once and survives reload", async (t) => {
  const { root, save, projects, repo } = await fixture(t);
  await save(undefined);
  const project = projects.saveProject({ roots: [root] });
  await save(project.id);
  await save(project.id);
  repo.close();
  const tasks = (await repo.getProjectRepository()).readTree().tasks;
  assert.equal(tasks.length, 1);
  assert.equal(tasks[0].projectId, project.id);
});

test("stale cached root cannot claim an ambiguous directory", async (t) => {
  const { root, save, projects } = await fixture(t);
  const first = projects.saveProject({ roots: [root] });
  projects.saveProject({ roots: [root], name: "Other" });
  await assert.rejects(save(first.id), /project/);
  assert.equal(projects.readTree().tasks.length, 0);
});

test("ordinary sync preserves unassigned ownership and explicit reimport repairs it", async (t) => {
  const { root, save, projects, repo } = await fixture(t);
  const meta = await save(undefined);
  const project = projects.saveProject({ roots: [root] });
  await repo.applyCliFacts({ meta });
  assert.equal(projects.readTree().tasks[0].projectId, null);
  await save(project.id);
  assert.equal(projects.readTree().tasks[0].projectId, project.id);
});
