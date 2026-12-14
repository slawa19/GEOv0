import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { rng } from "../village/world";
import { phrase, PhraseBank, rolesOf, setMomentBank, type PhraseFile } from "./phrases";

const file = JSON.parse(readFileSync("public/data/phrases.ru.json", "utf8")) as PhraseFile;
const fileEn = JSON.parse(readFileSync("public/data/phrases.en.json", "utf8")) as PhraseFile;

describe("idle phrases files (ru + en)", () => {
  it("has 50 different lines in both RU and EN, each for a known situation", () => {
    for (const f of [file, fileEn]) {
      expect(f.phrases).toHaveLength(50);
      expect(new Set(f.phrases.map((p) => p.text)).size).toBe(50);
      for (const p of f.phrases) expect(["any", "debtor", "creditor", "business", "lonely"]).toContain(p.for);
    }
  });

  it("interpolates contextual {from}, {to}, {amount} placeholders in scene moments", () => {
    setMomentBank(file.moments);
    const said = phrase("pay", "evt_1", { to: "Пекарня", amount: "40" });
    expect(said).not.toContain("{to}");
    expect(said).not.toContain("{amount}");
    // Without context, falls back to templates requiring no placeholders
    const bare = phrase("pay", "evt_1");
    expect(bare).not.toContain("{");
    setMomentBank(null);
  });
});

describe("roles", () => {
  it("reads a villager's situation from the shown balance and trust lines", () => {
    expect(rolesOf({ type: "person", net_balance: "-40.00" }, 1)).toEqual(["debtor"]);
    expect(rolesOf({ type: "business", net_balance: "40.00" }, 3)).toEqual(["creditor", "business"]);
    expect(rolesOf({ type: "person", net_balance: "0.00" }, 0)).toEqual(["lonely"]);
  });
});

describe("phrase bank", () => {
  it("never gives a line meant for another situation", () => {
    const bank = new PhraseBank(file.phrases, rng(7));
    const allowed = new Set(file.phrases.filter((p) => p.for === "any" || p.for === "lonely").map((p) => p.text));
    for (let i = 0; i < 200; i++) expect(allowed.has(bank.pick(["lonely"])!)).toBe(true);
  });

  it("does not repeat a line before the others that fit have been said", () => {
    const bank = new PhraseBank(file.phrases, rng(3));
    const general = file.phrases.filter((p) => p.for === "any").length;
    const seen = new Set<string>();
    for (let i = 0; i < general; i++) seen.add(bank.pick([])!);
    expect(seen.size).toBe(general);
  });

  it("never says the same line twice in a row", () => {
    const bank = new PhraseBank(file.phrases, rng(11));
    let prev = "";
    for (let i = 0; i < 300; i++) {
      const line = bank.pick(["debtor", "business"])!;
      expect(line).not.toBe(prev);
      prev = line;
    }
  });
});
