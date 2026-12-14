// What villagers say in speech bubbles: contextual named lines during scenes (`phrase`) and situational idle chatter
// (`PhraseBank`), supporting live switching between `ru` and `en`.

export type Moment = "pay" | "thanks" | "relay" | "refused" | "clearing" | "arrive" | "frozen";
export type Lang = "ru" | "en";

export interface PhraseContext {
  from?: string;
  to?: string;
  amount?: string;
}

const DEFAULT_MOMENTS_RU: Record<Moment, string[]> = {
  pay: ["Запишите на меня!", "Беру в долг, отдам в пятницу", "Сочтёмся!", "Пойду куплю, раз доверяют"],
  thanks: ["Спасибо, записали!", "Заходите ещё!", "Доверие — дороже денег", "Записал в книжечку"],
  relay: ["Передаю дальше", "Я посредник, мне не жалко", "Пропущу через себя"],
  refused: ["Мне не доверяют…", "Пути доверия нет. Не прошло", "Эх, некому за меня поручиться"],
  clearing: ["Долги по кругу — в ноль!", "Никто никому ничего не должен!", "Вот это зачёт!"],
  arrive: ["Здравствуйте! Я тут новенький", "Привет, соседи!"],
  frozen: ["Я пока на паузе…", "Ушёл в отпуск от сети"],
};

let activeMoments: Record<Moment, string[]> = DEFAULT_MOMENTS_RU;

export function setMomentBank(moments?: Partial<Record<Moment, string[]>> | null) {
  if (!moments) {
    activeMoments = DEFAULT_MOMENTS_RU;
    return;
  }
  activeMoments = { ...DEFAULT_MOMENTS_RU, ...moments };
}

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}

/** Pick a deterministic scene line for `moment` + `seed`, interpolating `{from}`, `{to}`, `{amount}` when provided. */
export function phrase(moment: Moment, seed: string, ctx?: PhraseContext): string {
  const rawList = activeMoments[moment] ?? DEFAULT_MOMENTS_RU[moment];
  // Filter out templates requiring a placeholder that wasn't supplied
  const usable = rawList.filter((tpl) => {
    if (tpl.includes("{to}") && !ctx?.to) return false;
    if (tpl.includes("{from}") && !ctx?.from) return false;
    if (tpl.includes("{amount}") && !ctx?.amount) return false;
    return true;
  });
  const list = usable.length ? usable : DEFAULT_MOMENTS_RU[moment];
  const tpl = list[hash(`${moment}:${seed}`) % list.length];
  return tpl
    .replace(/\{to\}/g, ctx?.to ?? "")
    .replace(/\{from\}/g, ctx?.from ?? "")
    .replace(/\{amount\}/g, ctx?.amount ?? "");
}

// ---- Idle chatter: lines a villager says at a random moment, chosen by their situation ----

export type Role = "any" | "debtor" | "creditor" | "business" | "lonely";
export interface IdleLine {
  for: Role;
  text: string;
}

export interface PhraseFile {
  moments?: Partial<Record<Moment, string[]>>;
  phrases: IdleLine[];
}

export function rolesOf(n: { type?: string | null; net_balance?: string | null }, trustLines: number): Role[] {
  const roles: Role[] = [];
  const bal = Number(n.net_balance ?? 0);
  if (trustLines === 0) roles.push("lonely");
  if (bal < 0) roles.push("debtor");
  if (bal > 0) roles.push("creditor");
  if (n.type === "business") roles.push("business");
  return roles;
}

export class PhraseBank {
  private lines: readonly IdleLine[];
  private used = new Set<IdleLine>();
  private last: IdleLine | null = null;

  constructor(
    lines: readonly IdleLine[],
    private readonly rand: () => number = Math.random,
  ) {
    this.lines = lines;
  }

  setLines(lines: readonly IdleLine[]) {
    this.lines = lines;
    this.used.clear();
    this.last = null;
  }

  pick(roles: readonly Role[]): string | null {
    const fits = (l: IdleLine) => l.for !== "any" && roles.includes(l.for);
    const specific = this.lines.filter(fits);
    const general = this.lines.filter((l) => l.for === "any");
    const pool = specific.length && this.rand() < 0.6 ? specific : general.length ? general : specific;
    if (!pool.length) return null;
    let fresh = pool.filter((l) => !this.used.has(l) && l !== this.last);
    if (!fresh.length) {
      for (const l of pool) this.used.delete(l);
      fresh = pool.filter((l) => l !== this.last);
      if (!fresh.length) fresh = pool.slice();
    }
    const line = fresh[Math.floor(this.rand() * fresh.length)];
    this.used.add(line);
    this.last = line;
    return line.text;
  }
}
