import { describe, expect, it } from "vitest";
import { displayNodeName, displayScenarioTitle, transliterate } from "./names";

describe("EN business translation & participant transliteration", () => {
  it("translates village businesses and transliterates all story participants cleanly in EN mode", () => {
    expect(displayNodeName("Млин", "p1", "en")).toBe("Mill");
    expect(displayNodeName("Ферма", "p2", "en")).toBe("Farm");
    expect(displayNodeName("Пекарня", "p3", "en")).toBe("Bakery");
    expect(displayNodeName("Магазин", "p4", "en")).toBe("Shop");

    expect(displayNodeName("Олена", "p5", "en")).toBe("Olena");
    expect(displayNodeName("Петро", "p6", "en")).toBe("Petro");
    expect(displayNodeName("Ніна", "p7", "en")).toBe("Nina");
    expect(displayNodeName("Тарас", "p8", "en")).toBe("Taras");
    expect(displayNodeName("Марія", "p9", "en")).toBe("Maria");
    expect(displayNodeName("Іван", "p10", "en")).toBe("Ivan");
    expect(displayNodeName("Дмитро", "p11", "en")).toBe("Dmytro");

    // Keeps original Cyrillic in RU mode
    expect(displayNodeName("Пекарня", "p3", "ru")).toBe("Пекарня");
    expect(displayNodeName("Олена", "p5", "ru")).toBe("Олена");
  });

  it("transliterates arbitrary Cyrillic participant and company names", () => {
    expect(transliterate("Ганна Коваль")).toBe("Hanna Koval");
    expect(transliterate("Участник 15")).toBe("Participant 15");
    expect(displayScenarioTitle("История сообщества (10 жителей)", "en")).toBe("Community Story");
  });
});
