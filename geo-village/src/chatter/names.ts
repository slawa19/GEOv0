// Localization of participant, business, and scenario names for English mode:
// - Known village businesses & common labels translate cleanly into English (`Млин` -> `Mill`, `Пекарня` -> `Bakery`, ...)
// - Personal & custom company names transliterate cleanly from Ukrainian/Russian Cyrillic into Latin
//   (`Олена` -> `Olena`, `Петро` -> `Petro`, `Ніна` -> `Nina`, `Марія` -> `Maria`, `Іван` -> `Ivan`, `Дмитро` -> `Dmytro`).

import type { Lang } from "./phrases";

const KNOWN_EN: Record<string, string> = {
  // Businesses in community-story-10 & common scenarios
  млин: "Mill",
  мельница: "Mill",
  ферма: "Farm",
  пекарня: "Bakery",
  магазин: "Shop",
  крамниця: "Shop",
  лавка: "Shop",
  кафе: "Cafe",
  кавярня: "Coffee Shop",
  "кав'ярня": "Coffee Shop",
  майстерня: "Workshop",
  мастерская: "Workshop",
  аптека: "Pharmacy",
  школа: "School",
  кооператив: "Co-op",
  склад: "Warehouse",
  ринок: "Market",
  рынок: "Market",
  // Story names (pinned for 100% canonical spelling)
  олена: "Olena",
  петро: "Petro",
  ніна: "Nina",
  тарас: "Taras",
  марія: "Maria",
  іван: "Ivan",
  дмитро: "Dmytro",
  // Scenario titles
  "история сообщества": "Community Story",
  "история общины": "Community Story",
  "деревня geo": "GEO Village",
  деревня: "Village",
};

const CHAR_MAP: Record<string, string> = {
  а: "a", б: "b", в: "v", г: "h", ґ: "g", д: "d", е: "e", ё: "yo", є: "ye",
  ж: "zh", з: "z", и: "y", і: "i", ї: "yi", й: "i", к: "k", л: "l", м: "m",
  н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f", х: "kh",
  ц: "ts", ч: "ch", ш: "sh", щ: "shch", ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya",
  "'": "", "’": "",
};

const INITIAL_MAP: Record<string, string> = {
  є: "Ye", ї: "Yi", й: "Y", ю: "Yu", я: "Ya",
};

/** Transliterate Cyrillic text into readable Latin (preserving existing Latin, numbers, and punctuation). */
export function transliterate(input: string): string {
  if (!/[А-Яа-яЁёІіЇїЄєҐґ]/.test(input)) return input;

  const partMatch = /^(?:Участник|Учасник)\s+(\d+)$/i.exec(input.trim());
  if (partMatch) return `Participant ${partMatch[1]}`;

  const isRussianText = /[ыъэё]/i.test(input);

  return input
    .replace(/ія\b/gi, "ia")
    .split(/(\s+|-)/)
    .map((word) => {
      if (!word || /^\s+$/.test(word) || word === "-") return word;
      const lowerWord = word.toLowerCase();
      if (KNOWN_EN[lowerWord]) return KNOWN_EN[lowerWord];

      let out = "";
      for (let i = 0; i < word.length; i++) {
        const ch = word[i];
        const low = ch.toLowerCase();
        const isUpper = ch !== low;
        if (i === 0 && INITIAL_MAP[low]) {
          out += isUpper ? INITIAL_MAP[low] : INITIAL_MAP[low].toLowerCase();
          continue;
        }
        let mapped = CHAR_MAP[low];
        if (mapped === undefined) {
          out += ch;
          continue;
        }
        if (isRussianText && low === "г") mapped = "g";
        if (isRussianText && low === "и") mapped = "i";
        if (!mapped) continue;
        out += isUpper ? mapped[0].toUpperCase() + mapped.slice(1) : mapped;
      }
      return out;
    })
    .join("");
}

/** Localized display name for a participant or business node. */
export function displayNodeName(rawName: string | null | undefined, fallbackId: string, lang: Lang): string {
  const base = (rawName ?? "").trim() || fallbackId;
  if (lang === "ru") return base;
  const known = KNOWN_EN[base.toLowerCase()];
  if (known) return known;
  return transliterate(base);
}

/** Localized display title for the scenario wooden sign. */
export function displayScenarioTitle(rawTitle: string | null | undefined, lang: Lang): string {
  const clean = (rawTitle ?? "Деревня GEO").replace(/\s*\(.*\)\s*$/, "").trim();
  if (lang === "ru") return clean || "Деревня GEO";
  const known = KNOWN_EN[clean.toLowerCase()];
  if (known) return known;
  return transliterate(clean);
}
