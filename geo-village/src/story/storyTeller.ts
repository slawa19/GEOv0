// The narrator: shows each story episode's caption when the run reaches its time, holds it long enough to read,
// reports episode progress (e.g. 3 / 9) to the overlay, and tells the app when the story may go on after `pause_after`.

import type { Episode, RunStatus, RunStatusEvent } from "../core/types";
import type { Overlay } from "../render/overlay";

const baseReadMs = (text: string) => Math.min(11000, 2600 + text.length * 42);

export class StoryTeller {
  private pending: Episode[] = [];
  private shown = new Set<number>();
  private current: { ep: Episode; ordinal: number; since: number } | null = null;
  private started = false;
  private paused = false;
  speed = 1;

  constructor(
    private readonly overlay: Overlay,
    private readonly episodes: readonly Episode[],
    private lang: "ru" | "en" = "ru",
  ) {}

  setLang(lang: "ru" | "en") {
    if (this.lang === lang) return;
    this.lang = lang;
    if (this.current) {
      this.overlay.captionMeta?.({ index: this.current.ordinal, total: this.episodes.length, paused: this.paused });
      this.overlay.caption(this.text(this.current.ep));
    }
  }

  get total(): number {
    return this.episodes.length;
  }

  /** Start over (a new run of the same story). */
  reset() {
    this.pending = [];
    this.shown.clear();
    this.current = null;
    this.started = false;
    this.paused = false;
    this.overlay.captionMeta?.(null);
    this.overlay.caption(null);
  }

  onStatus(s: RunStatus | RunStatusEvent) {
    const wasPaused = this.paused;
    this.paused = s.state === "paused";
    if (wasPaused !== this.paused && this.current) {
      this.overlay.captionMeta?.({ index: this.current.ordinal, total: this.episodes.length, paused: this.paused });
    }

    const t = s.sim_time_ms;
    if (t == null) return;
    if (!this.started) {
      // Joining a run midway (an attached run, a resync): earlier episodes are history, show only the latest one.
      this.started = true;
      const past = this.episodes.filter((ep) => ep.time_ms < t);
      for (const ep of past.slice(0, -1)) this.shown.add(ep.index);
    }
    for (const ep of this.episodes) {
      if (ep.time_ms <= t && !this.shown.has(ep.index)) {
        this.shown.add(ep.index);
        this.pending.push(ep);
      }
    }
  }

  private duration(ep: Episode) {
    return baseReadMs(this.text(ep)) / Math.max(0.5, this.speed);
  }

  /** True when every due caption has been on screen long enough. */
  settled(now: number) {
    return !this.pending.length && (!this.current || now - this.current.since >= this.duration(this.current.ep));
  }

  /** Skip the wait for the current caption (the viewer pressed "Дальше"). */
  hurry(now: number) {
    if (this.current) this.current.since = now - this.duration(this.current.ep);
  }

  tick(now: number) {
    if (this.current && now - this.current.since < this.duration(this.current.ep)) return;
    const next = this.pending.shift();
    if (next) {
      const ordinal = this.episodes.indexOf(next) + 1 || this.shown.size;
      this.current = { ep: next, ordinal, since: now };
      this.overlay.captionMeta?.({ index: ordinal, total: this.episodes.length, paused: this.paused });
      this.overlay.caption(this.text(next));
    }
  }

  private text(ep: Episode) {
    return ep.caption[this.lang] || ep.caption.ru;
  }
}
