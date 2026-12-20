// Virtual list with keyed row reuse: only the rows in view (plus a little overscan) exist as DOM nodes. Scrolling
// moves the same nodes (transform) and rewrites only the rows that are new to the window - never innerHTML for all rows.
// Rows use a CSS height by default. Rows that wrap can use that height as an estimate and measure their actual size.
import { px } from "./ui.js";

/** The rows [first, end) to have as nodes for a scroll position. Pure - tested in node. */
export function visibleRange(scrollTop, viewH, rowH, count, overscan = 6) {
  if (!(count > 0) || !(rowH > 0) || !(viewH > 0)) return [0, 0];
  const first = Math.min(count, Math.max(0, Math.floor(scrollTop / rowH) - overscan));
  const end = Math.min(count, Math.ceil((scrollTop + viewH) / rowH) + overscan);
  return [first, Math.max(first, end)];
}

// Find the first row whose bottom is below y (or at y when finding the end of the viewport).
function rowAt(offsets, y, atEnd = false) {
  let low = 0, high = offsets.length - 1;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (atEnd ? offsets[mid] < y : offsets[mid + 1] <= y) low = mid + 1;
    else high = mid;
  }
  return low;
}

/**
 * createVList(container, {rowVar | rowHeight, measureRows, rows, key(row, i), create(), render(node, row, i), overscan, rowClass})
 *   render(node, row, i) must set the row's text / attributes from `row` and be safe to call again on the same node.
 *   key  gives a stable id per row (default: its index); a row that keeps its key keeps its node while you scroll.
 * Returns {setRows(rows, {keepScroll}), refresh(), scrollToIndex(i), measure(), destroy(), rows, liveCount, rowHeight}.
 */
export function createVList(container, opts) {
  const { render, key = (_row, i) => i, overscan = 6, rowClass = "row", measureRows = false } = opts;
  const create = opts.create || (() => { const d = document.createElement("div"); d.className = rowClass; return d; });
  let rows = opts.rows || [];
  let rowH = opts.rowHeight || px(opts.rowVar || "--row-h");
  const live = new Map();       // key -> node (rows in the window)
  const pool = [];              // hidden nodes waiting to be reused
  let raf = 0, a = -1, b = -1, dead = false;
  const heights = new Map();
  let offsets = [0], width = container.clientWidth;

  container.classList.add("vlist");
  const spacer = document.createElement("div");
  spacer.className = "vl-spacer";
  container.append(spacer);

  function updateOffsets() {
    if (measureRows) {
      offsets = [0];
      rows.forEach((row, i) => offsets.push(offsets[i] + (heights.get(key(row, i)) || rowH)));
    }
    spacer.style.height = (measureRows ? offsets.at(-1) : rows.length * rowH) + "px";
  }

  function place(node, i) {
    const y = measureRows ? offsets[i] : i * rowH;
    node._i = i;
    if (node._y !== y) {
      node._y = y;
      node.style.transform = `translateY(${y}px)`;
    }
  }

  function measure() {
    let changed = false;
    for (const [k, node] of live) {
      const height = node.getBoundingClientRect().height;
      if (height && height !== (heights.get(k) || rowH)) {
        heights.set(k, height);
        changed = true;
      }
    }
    if (!changed) return;
    const scrollTop = container.scrollTop, anchor = rowAt(offsets, scrollTop);
    const before = offsets[anchor];
    updateOffsets();
    container.scrollTop = scrollTop + offsets[anchor] - before;
    for (const node of live.values()) place(node, node._i);
    schedule();
  }

  function sync(force) {
    raf = 0;
    if (dead) return;
    const { scrollTop, clientHeight } = container;
    const [first, end] = measureRows && clientHeight > 0
      ? [Math.max(0, rowAt(offsets, scrollTop) - overscan),
        Math.min(rows.length, rowAt(offsets, scrollTop + clientHeight, true) + overscan)]
      : visibleRange(scrollTop, clientHeight, rowH, rows.length, overscan);
    if (!force && first === a && end === b) return;
    a = first; b = end;
    const wanted = new Map();
    for (let i = first; i < end; i++) wanted.set(key(rows[i], i), i);
    for (const [k, node] of live) {
      if (!wanted.has(k)) {
        live.delete(k);
        rowObserver?.unobserve(node);
        node.hidden = true;
        pool.push(node);
      }
    }
    for (const [k, i] of wanted) {
      let node = live.get(k);
      if (!node) {
        node = pool.pop();
        if (node) node.hidden = false;
        else {
          node = create();
          node.classList.add("vl-row");
          if (!measureRows) node.style.height = rowH + "px";
          container.append(node);
        }
        live.set(k, node);
        node._y = undefined;
        render(node, rows[i], i);
        rowObserver?.observe(node);
      } else if (force) {
        render(node, rows[i], i);
      }
      place(node, i);
    }
    if (measureRows) measure();
  }

  function schedule() {
    if (!raf && !dead) raf = requestAnimationFrame(() => sync(false));
  }

  function relayout() {
    if (measureRows) heights.clear();
    else for (const node of [...live.values(), ...pool]) node.style.height = rowH + "px";
    updateOffsets();
    sync(true);
  }

  const onScroll = () => schedule();
  container.addEventListener("scroll", onScroll, { passive: true });
  const rowObserver = measureRows && typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    if (dead) return;
    const nextWidth = container.clientWidth;
    if (measureRows && nextWidth && nextWidth !== width) {
      width = nextWidth;
      relayout();
    } else sync(false);
  }) : null;
  if (ro) ro.observe(container);
  const onScale = () => { rowH = opts.rowHeight || px(opts.rowVar || "--row-h"); relayout(); };
  window.addEventListener("ld:scale", onScale);

  const api = {
    get rows() { return rows; },
    get liveCount() { return live.size; },
    get rowHeight() { return rowH; },
    /** Replace the data. Rows keeping their key keep their node (and are rendered again with the new data). */
    setRows(next, { keepScroll = false } = {}) {
      rows = next;
      if (measureRows) {
        const keys = new Set(rows.map(key));
        for (const k of heights.keys()) if (!keys.has(k)) heights.delete(k);
      }
      if (!keepScroll) container.scrollTop = 0;
      a = b = -1;
      updateOffsets();
      sync(true);
    },
    /** Render the rows in view again (their data changed in place). */
    refresh() { sync(true); },
    scrollToIndex(i) {
      const index = Math.max(0, Math.min(rows.length - 1, i));
      container.scrollTop = measureRows ? offsets[index] : index * rowH;
      schedule();
    },
    /** Measure the row height again (after the interface size changed). */
    measure: onScale,
    destroy() {
      dead = true;
      container.removeEventListener("scroll", onScroll);
      window.removeEventListener("ld:scale", onScale);
      if (ro) ro.disconnect();
      rowObserver?.disconnect();
      for (const node of [...live.values(), ...pool]) node.remove();
      live.clear(); pool.length = 0;
      spacer.remove();
    },
  };
  updateOffsets();
  sync(true);
  return api;
}
