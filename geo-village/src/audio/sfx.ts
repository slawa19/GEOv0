// Subtle procedural retro RPG sound effects via Web Audio API (zero external audio files).
// Muted by default so the page never plays unexpected audio; viewer toggles `🔇 / 🔊` in the HUD.

export class SoundEffects {
  enabled = false;
  private ctx: AudioContext | null = null;

  toggle(): boolean {
    this.enabled = !this.enabled;
    if (this.enabled) {
      this.ensure();
      this.tone(523.25, 0.07, "triangle", 0.045, 0);
      this.tone(659.25, 0.09, "triangle", 0.045, 0.06);
    }
    return this.enabled;
  }

  private ensure(): AudioContext | null {
    if (!this.enabled || typeof window === "undefined") return null;
    const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!this.ctx) this.ctx = new Ctor();
    if (this.ctx.state === "suspended") void this.ctx.resume().catch(() => undefined);
    return this.ctx;
  }

  private tone(freq: number, durSec: number, type: OscillatorType, gainVal: number, delaySec = 0) {
    const ctx = this.ensure();
    if (!ctx) return;
    const t0 = ctx.currentTime + delaySec;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t0);
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.linearRampToValueAtTime(gainVal, t0 + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + durSec);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t0);
    osc.stop(t0 + durSec + 0.015);
  }

  /** Payer picks up a coin to start walking. */
  coin() {
    this.tone(987.77, 0.06, "triangle", 0.05, 0);
    this.tone(1318.51, 0.11, "triangle", 0.05, 0.055);
  }

  /** Intermediary passes a payment along. */
  relay() {
    this.tone(783.99, 0.07, "sine", 0.045, 0);
  }

  /** Payment lands at the destination. */
  paid() {
    this.tone(587.33, 0.08, "triangle", 0.05, 0);
    this.tone(880.0, 0.14, "triangle", 0.055, 0.065);
  }

  /** Payment refused (no trust route). */
  refused() {
    this.tone(329.63, 0.1, "sawtooth", 0.03, 0);
    this.tone(246.94, 0.18, "sawtooth", 0.03, 0.09);
  }

  /** Mutual debt cycle cleared! */
  clearing() {
    const notes = [523.25, 659.25, 783.99, 1046.5];
    notes.forEach((n, i) => this.tone(n, 0.16, "triangle", 0.055, i * 0.07));
  }

  /** New villager & house arrive. */
  arrive() {
    this.tone(440, 0.08, "triangle", 0.045, 0);
    this.tone(554.37, 0.08, "triangle", 0.045, 0.07);
    this.tone(659.25, 0.14, "triangle", 0.05, 0.14);
  }
}
