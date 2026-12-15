import { describe, expect, it } from "vitest";
import type { Episode, RunStatus } from "../core/types";
import type { Overlay } from "../render/overlay";
import { StoryTeller } from "./storyTeller";

const ep = (index: number, time_ms: number): Episode => ({
  index,
  time_ms,
  caption: { ru: `эпизод ${index}`, en: `episode ${index}` },
  pause_after: true,
  kind: "note",
});
const episodes = [ep(0, 3000), ep(1, 8000), ep(2, 13000), ep(3, 18000)];
const status = (sim: number): RunStatus => ({ run_id: "r", scenario_id: "s", state: "paused", sim_time_ms: sim });

function teller() {
  const captions: (string | null)[] = [];
  const overlay = { caption: (t: string | null) => captions.push(t) } as unknown as Overlay;
  return { story: new StoryTeller(overlay, episodes), captions };
}

describe("story teller", () => {
  it("shows each episode once the run reaches its time, one after another", () => {
    const { story, captions } = teller();
    story.onStatus(status(0));
    story.onStatus(status(3000));
    story.tick(0);
    expect(captions.at(-1)).toBe("эпизод 0");
    expect(story.settled(0)).toBe(false);
    story.onStatus(status(8000));
    story.tick(1000); // still reading episode 0
    expect(captions.at(-1)).toBe("эпизод 0");
    story.tick(60_000);
    expect(captions.at(-1)).toBe("эпизод 1");
    expect(story.settled(120_000)).toBe(true);
  });

  it("joining midway shows only the latest episode, not the whole history", () => {
    const { story, captions } = teller();
    story.onStatus(status(14000));
    story.tick(0);
    story.tick(60_000);
    story.tick(120_000);
    expect(captions.filter(Boolean)).toEqual(["эпизод 2"]);
  });

  it("hurry() lets the viewer skip the reading time", () => {
    const { story } = teller();
    story.onStatus(status(0));
    story.onStatus(status(3000));
    story.tick(0);
    expect(story.settled(10)).toBe(false);
    story.hurry(10);
    expect(story.settled(10)).toBe(true);
  });
});
