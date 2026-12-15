import { describe, expect, it } from "vitest";
import { clampWindowPosition, isDragHandleTarget, SNAP_GRID_PX, snapWindowPosition } from "./draggable";

interface MockNode {
  tag: string;
  handle?: boolean;
  parent?: MockNode;
  closest: (sel: string) => MockNode | null;
}

function mkNode(tag: string, parent?: MockNode, handle = false): MockNode {
  const node: MockNode = {
    tag: tag.toLowerCase(),
    handle,
    parent,
    closest(sel: string) {
      const tags = sel.split(",").map((s) => s.trim().toLowerCase());
      let cur: MockNode | undefined = node;
      while (cur) {
        if (sel === "[data-drag-handle]" && cur.handle) return cur;
        if (tags.includes(cur.tag)) return cur;
        cur = cur.parent;
      }
      return null;
    },
  };
  return node;
}

describe("draggable RPG windows", () => {
  it("snaps coordinates to the 24px grid while clamping safely inside the viewport", () => {
    expect(snapWindowPosition(103, 68, 360, 400, 1600, 900)).toEqual({
      left: 4 * SNAP_GRID_PX, // 96
      top: 3 * SNAP_GRID_PX, // 72
    });

    // Near right/bottom edges, viewport safety padding wins so close buttons/actions never clip off-screen
    const edge = snapWindowPosition(1500, 820, 360, 400, 1600, 900, 24, 10);
    expect(edge.left).toBe(1600 - 360 - 10);
    expect(edge.top).toBe(900 - 400 - 10);

    // Negative coordinates clamp to top-left pad
    expect(clampWindowPosition(-40, -15, 360, 400, 1600, 900, 10)).toEqual({ left: 10, top: 10 });
  });

  it("isolates drag handle strictly from buttons, selects, inputs, and body content", () => {
    const panelNodes = new Set<unknown>();
    const reg = <T extends MockNode>(n: T): T => (panelNodes.add(n), n);
    const panel = { contains: (el: unknown) => panelNodes.has(el) };

    const head = reg(mkNode("div"));
    const grab = reg(mkNode("div", head, true));
    const title = reg(mkNode("strong", grab));
    const closeBtn = reg(mkNode("button", head));
    const btnInsideHandle = reg(mkNode("button", grab)); // even if a button were inside handle, never drag!
    const body = reg(mkNode("div"));
    const select = reg(mkNode("select", body));
    const input = reg(mkNode("input", body));
    const payBtn = reg(mkNode("button", body));

    expect(isDragHandleTarget(null, panel)).toBe(false);
    expect(isDragHandleTarget(grab as unknown as EventTarget, panel)).toBe(true);
    expect(isDragHandleTarget(title as unknown as EventTarget, panel)).toBe(true);
    expect(isDragHandleTarget(closeBtn as unknown as EventTarget, panel)).toBe(false);
    expect(isDragHandleTarget(btnInsideHandle as unknown as EventTarget, panel)).toBe(false);
    expect(isDragHandleTarget(body as unknown as EventTarget, panel)).toBe(false);
    expect(isDragHandleTarget(select as unknown as EventTarget, panel)).toBe(false);
    expect(isDragHandleTarget(input as unknown as EventTarget, panel)).toBe(false);
    expect(isDragHandleTarget(payBtn as unknown as EventTarget, panel)).toBe(false);
  });
});
