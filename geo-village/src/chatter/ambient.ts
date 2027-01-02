// Village life between story steps: a free villager stays right by their own doorstep, shifts weight, looks around,
// or occasionally says a short line that fits their situation. Idle villagers NEVER wander along roads or the square,
// so when a payment or clearing scene starts, only the actual participants move on the streets.

import type { Stage } from "../director/director";
import type { Villager } from "../render/actors";
import { rolesOf, type PhraseBank } from "./phrases";

const MAX_TALKING = 1; // at most one idle speech bubble in the village at a time
const TALK_GAP_MS = 4200; // calm pause between two idle lines
const LINE_MS = 3200;
const OWN_PAUSE_MS = 9000; // a villager stays quiet this long after their last line (idle or scene)

export class Ambient {
  private next = new Map<string, number>();
  private talking = 0;
  private lastTalk = 0;

  constructor(
    private readonly stage: Stage,
    private readonly bank: PhraseBank,
    private readonly quiet: () => boolean,
    private readonly rand: () => number = Math.random,
  ) {}

  /** New village (snapshot): everyone gets a fresh, staggered schedule. */
  reset() {
    this.next.clear();
  }

  tick(now: number) {
    if (!this.quiet()) return;
    for (const v of this.stage.villagers.values()) {
      if (v.hidden || v.activity !== "home" || !v.atHome) continue;
      const at = this.next.get(v.id);
      if (at === undefined) {
        this.next.set(v.id, now + 2200 + this.rand() * 9500);
        continue;
      }
      if (now < at) continue;
      this.next.set(v.id, now + 7500 + this.rand() * 13000);
      const r = this.rand();
      if (r < 0.42) {
        if (!this.talk(v, now)) this.next.set(v.id, now + 2000 + this.rand() * 3000);
      } else if (r < 0.78) {
        void this.porchFidget(v);
      } else {
        v.turn();
        if (this.rand() < 0.35) v.hop(now, 420);
      }
    }
  }

  /** One idle line over a villager's head; false when the village is already chatty. */
  private talk(v: Villager, now: number): boolean {
    const { model, overlay } = this.stage;
    if (this.talking >= MAX_TALKING || now - this.lastTalk < TALK_GAP_MS) return false;
    if (!overlay.canSpeak(v.id, now, OWN_PAUSE_MS)) return false;
    const node = model.nodes.get(v.id);
    if (!node) return false;
    let lines = 0;
    for (const l of model.links.values()) if (l.source === v.id || l.target === v.id) lines++;
    const text = this.bank.pick(rolesOf(node, lines));
    if (!text) return false;
    this.talking++;
    this.lastTalk = now;
    void overlay.bubble(v.id, () => v, text, LINE_MS, now, 2.05, true).then(() => {
      this.talking = Math.max(0, this.talking - 1);
    });
    return true;
  }

  private sleep(ms: number) {
    return new Promise<void>((r) => setTimeout(r, ms));
  }

  /** Tiny doorstep shift (0.28 tile toward their own doorway) — keeps `v.atHome` true and roads 100% clear. */
  private async porchFidget(v: Villager) {
    const home = this.stage.world.homes.get(v.id);
    const dir = home && home.door.x !== v.home.x ? Math.sign(home.door.x - v.home.x) : this.rand() < 0.5 ? -1 : 1;
    const targetX = v.home.x + dir * 0.28;
    const targetY = v.home.y;
    await v.walk([{ x: targetX, y: targetY }], 0.35);
    if (v.activity !== "home") return;
    await this.sleep(900 + this.rand() * 1500);
    if (v.activity !== "home") return;
    await v.walk([v.home], 0.35);
  }
}
