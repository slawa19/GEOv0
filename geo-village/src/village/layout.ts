// Who lives where. The story scenario (`community-story-10`) has a hand-made map; newcomers take reserve plots;
// other scenarios (10, 50, 100+ participants) automatically lay out tidy village streets around the central square.

import type { GraphNode } from "../core/types";

// Default hand-made village core dimensions (tiles); expanded automatically when a larger scenario is loaded.
export const CORE_W = 38;
export const CORE_H = 24;

export interface Place {
  kit: string;
  x: number; // core tile coordinates of the house's top-left corner
  y: number;
  sprite: number; // villager archetype index (0..11 in villagers.png)
}

/** community-story-10, by template id, paired with tailored villager outfits. */
export const PLACES: Record<string, Place> = {
  cs_mill: { kit: "mill", x: 4, y: 4, sprite: 0 },
  cs_farm: { kit: "farm", x: 22, y: 4, sprite: 1 },
  cs_bakery: { kit: "bakery", x: 4, y: 12, sprite: 2 },
  cs_shop: { kit: "shop", x: 22, y: 12, sprite: 3 },
  cs_olena: { kit: "redWood", x: 2, y: 18, sprite: 4 },
  cs_petro: { kit: "blueStone", x: 9, y: 18, sprite: 5 },
  cs_nina: { kit: "redWide", x: 20, y: 18, sprite: 6 },
  cs_taras: { kit: "blueWood", x: 25, y: 18, sprite: 7 },
  cs_maria: { kit: "redStone", x: 30, y: 18, sprite: 8 },
  cs_ivan: { kit: "redStone", x: 30, y: 13, sprite: 9 },
};

/** Free plots for newcomers on the story map, in the order they are handed out. */
export const RESERVES: Place[] = [
  { kit: "blueWood", x: 14, y: 14, sprite: 10 },
  { kit: "redWood", x: 34, y: 10, sprite: 11 },
  { kit: "blueStone", x: 14, y: 4, sprite: 5 },
  { kit: "redStone", x: 34, y: 18, sprite: 6 },
];

const HOME_KITS = ["redWood", "blueStone", "blueWood", "redStone", "redWide"] as const;
const BIZ_KITS = ["bakery", "shop", "mill", "farm"] as const;

/**
 * Template ids by run node: a run's node ids are `<run_id>:p<N>`, where N is the participant's position in the
 * scenario's `participants[]` (1-based); injected newcomers get the next numbers.
 */
export function templateKey(nodeId: string, participantIds: readonly string[]): string | null {
  const m = /:p(\d+)$/.exec(nodeId);
  if (!m) return null;
  return participantIds[Number(m[1]) - 1] ?? null;
}

export interface Resident {
  id: string; // run node id
  key: string | null; // template id when known
  name: string;
  type: string;
  frozen: boolean;
  balance: string | null;
  place: Place;
}

/** Procedural street layout for arbitrary scenarios (businesses near the central plaza, cottages along avenues). */
function autoPlaces(nodes: readonly GraphNode[]): Place[] {
  const count = nodes.length;
  const cols = Math.max(4, Math.ceil(Math.sqrt(count * 1.35)));
  const spacingX = 7;
  const spacingY = 6;
  const marginX = 3;
  const marginY = 4;
  // Sort candidate grid slots from the village centre outwards so businesses get prime central plots
  const rows = Math.max(3, Math.ceil((count + 4) / cols) + 1);
  const midC = (cols - 1) / 2;
  const midR = (rows - 1) / 2;
  const slots: { c: number; r: number; dist: number }[] = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      // Leave a 2x2 central plaza opening for the village square
      if (Math.abs(c - midC) < 0.9 && Math.abs(r - midR) < 0.9 && count > 6) continue;
      slots.push({ c, r, dist: Math.hypot(c - midC, r - midR) });
    }
  }
  slots.sort((a, b) => a.dist - b.dist || a.r - b.r || a.c - b.c);

  // Assign businesses to inner slots first, keeping each node's output at its original index
  const order = nodes.map((n, i) => ({ n, i })).sort((a, b) => {
    const ab = a.n.type === "business" ? 0 : 1;
    const bb = b.n.type === "business" ? 0 : 1;
    return ab - bb || a.i - b.i;
  });

  const result = new Array<Place>(count);
  let bizIdx = 0;
  let homeIdx = 0;
  order.forEach(({ n, i }, slotIdx) => {
    const s = slots[slotIdx] ?? { c: slotIdx % cols, r: Math.floor(slotIdx / cols) };
    const isBiz = n.type === "business";
    const kit = isBiz ? BIZ_KITS[bizIdx++ % BIZ_KITS.length] : HOME_KITS[homeIdx++ % HOME_KITS.length];
    const sprite = isBiz ? (bizIdx - 1) % 4 : 4 + ((homeIdx - 1) % 8);
    result[i] = {
      kit,
      x: marginX + s.c * spacingX,
      y: marginY + s.r * spacingY,
      sprite,
    };
  });
  return result;
}

/** Give every node a place: hand-made story plots when applicable, else tidy procedural village streets. */
export function placeResidents(nodes: readonly GraphNode[], participantIds: readonly string[], frozen: ReadonlySet<string>): Resident[] {
  const hasStoryMatch = nodes.some((n) => {
    const k = templateKey(n.id, participantIds);
    return k != null && k in PLACES;
  });
  const fitsHandMade = hasStoryMatch && nodes.length <= Object.keys(PLACES).length + RESERVES.length;

  if (!fitsHandMade && nodes.length > 0) {
    const places = autoPlaces(nodes);
    return nodes.map((n, i) => ({
      id: n.id,
      key: templateKey(n.id, participantIds),
      name: n.name ?? n.id,
      type: n.type ?? "person",
      frozen: frozen.has(n.id) || n.status === "suspended" || n.status === "frozen",
      balance: n.net_balance ?? null,
      place: places[i],
    }));
  }

  let reserve = 0;
  const out: Resident[] = [];
  for (const n of nodes) {
    const key = templateKey(n.id, participantIds);
    let place = key ? PLACES[key] : undefined;
    if (!place) {
      place = RESERVES[reserve++];
      if (!place) continue;
    }
    out.push({
      id: n.id,
      key,
      name: n.name ?? n.id,
      type: n.type ?? "person",
      frozen: frozen.has(n.id) || n.status === "suspended" || n.status === "frozen",
      balance: n.net_balance ?? null,
      place,
    });
  }
  return out;
}
