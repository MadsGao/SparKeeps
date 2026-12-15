const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const reader = vm.createContext({ window: { addEventListener() {} } });
vm.runInContext(fs.readFileSync(path.join(__dirname, "../js/releases.js"), "utf8"), reader);

test("bundled and remote entries share one newest-first order", () => {
  const entries = [
    { id: "bundled-dec", date: "2026-12-02" },
    { id: "bundled-nov", date: "2026-11-25" },
    { id: "remote-aug", date: "2026-08-29" },
    { id: "remote-oct", date: "2026-10-06" },
    { id: "remote-sep", date: "2026-09-21" },
  ];
  assert.deepEqual(Array.from(reader.orderReleaseNotes(entries), item => item.id),
    ["bundled-dec", "bundled-nov", "remote-oct", "remote-sep", "remote-aug"]);
});

test("sorts same-day publication times, with deterministic IDs for exact ties", () => {
  const entries = [
    { id: "b", date: "2026-10-01T18:00:00Z" },
    { id: "a", date: "2026-10-01T18:00:00Z" },
    { id: "c", date: "2026-10-01T19:00:00Z" },
    { id: "d", date: "2026-10-01" },
  ];
  for (const list of [entries, [...entries].reverse()]) {
    assert.deepEqual(Array.from(reader.orderReleaseNotes(list), item => item.id), ["c", "a", "b", "d"]);
  }
});

test("deduplicates by ID and normalized version, favoring the newest valid record", () => {
  const entries = [
    { id: "legacy-copy", version: "0.1.10", date: "2026-10-01" },
    { id: "github-1", version: " v0.1.10 ", date: "2026-11-01" },
    { id: "github-1", version: "v0.1.10", date: "2026-09-01" },
    { id: "github-other", version: "v0.1.9", date: "2026-10-11" },
  ];
  assert.deepEqual(Array.from(reader.orderReleaseNotes(entries), item => item.id), ["github-1", "github-other"]);
});

test("invalid calendar values sort last without a publication time", () => {
  for (const value of [null, 0, "", "2026-02-30", "2026-13-01", "2026-10-03T00:00:00oops", "2026-10-03T25:00:00Z"]) {
    assert.equal(reader.releaseTimestamp(value), null);
  }
  const entries = [{ id: "invalid", date: "2026-02-30" }, { id: "valid", date: "2024-02-29" }];
  const sorted = reader.orderReleaseNotes(entries);
  assert.deepEqual(Array.from(sorted, item => item.id), ["valid", "invalid"]);
  assert.equal(sorted[1].timestamp, null);
});
