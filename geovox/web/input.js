// The view's input: what the pointer, the wheel and the keys do.

import * as THREE from './vendor/three.module.js';

// the key held to move slices: ⌘ on a Mac, Ctrl elsewhere
const MAC = /mac|iphone|ipad/i.test(navigator.userAgentData?.platform ?? navigator.platform ?? '');
export const SLICE_KEY = MAC ? { key: 'Meta', label: '⌘', held: (ev) => ev.metaKey } : { key: 'Control', label: 'Ctrl', held: (ev) => ev.ctrlKey };

// Pointer, wheel and keys of the view:
//   left drag: rotate · right / middle drag, Space + left drag: pan · wheel: zoom
//   two fingers: pinch to zoom, move to pan
//   hold ⌘ (Mac) / Ctrl (or the drag mode of Settings): hovered slice is highlighted, left drag moves it
//   a click without moving: onSelect, with the modifiers held (Shift, Alt, ...)
//   r: reset camera and stretch · z/Z: stretch z
export function bindInput(viewer) {
  const c = viewer.canvas;
  let drag = null;
  let held = false;   // the slice key
  let space = false;  // Space held: a left drag pans
  let last = null;    // last pointer event, to re-pick when the slice key is pressed without moving
  const touches = new Map();  // pointerId -> {x, y} of the fingers down
  let pinch = null;           // two fingers: {dist, x, y}
  const dragActive = () => held || viewer.dragMode;
  const hover = () => {
    const hit = last && dragActive() && viewer.active ? viewer._pick(last) : null;
    viewer._setHighlight(hit ? hit.object.userData.slot : -1);
    c.style.cursor = drag?.mode === 'slice' ? 'grabbing' : drag?.mode === 'pan' ? 'grabbing'
      : space && viewer.active ? 'grab' : hit ? 'grab' : 'default';
  };
  const twoFingers = () => {
    const [p, q] = [...touches.values()];
    return { dist: Math.hypot(p.x - q.x, p.y - q.y), x: (p.x + q.x) / 2, y: (p.y + q.y) / 2 };
  };
  const finish = () => {
    if (drag?.mode === 'slice') viewer._scheduleSettle(drag.slot, 0, true);
    else if (drag) viewer.scheduleRefine();
    drag = null;
  };
  // not active yet (an embedded page): a touch is the page's, to scroll it, until a tap
  const touchAction = () => { c.style.touchAction = viewer.active ? 'none' : 'pan-x pan-y pinch-zoom'; };
  viewer._touchAction = touchAction;

  c.addEventListener('contextmenu', (e) => e.preventDefault());
  c.addEventListener('pointerdown', (ev) => {
    viewer.inputSource = 'pointer';
    if (!viewer.active && ev.pointerType === 'touch') return;  // a tap activates (pointerup)
    // the press that activates the page moves it as any other, but its click picks nothing
    const activating = !viewer.active;
    if (activating) viewer.setActive(true);
    if (ev.pointerType === 'touch') {
      touches.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (touches.size === 2) {
        // a second finger: the one-finger drag ends, a pinch starts
        finish();
        pinch = twoFingers();
        c.setPointerCapture(ev.pointerId);
        return;
      }
      if (touches.size > 2) return;
    }
    if (ev.button === 0) {
      const rect = c.getBoundingClientRect();
      if (viewer.axes.click(ev.clientX - rect.left, ev.clientY - rect.top)) return;
    }
    c.setPointerCapture(ev.pointerId);
    held = SLICE_KEY.held(ev);
    const start = { x: ev.clientX, y: ev.clientY, lx: ev.clientX, ly: ev.clientY, activating };
    if (ev.button === 2 || ev.button === 1 || (ev.button === 0 && space)) {
      drag = { mode: 'pan', ...start };
      hover();
    } else if (ev.button === 0) {
      const hit = dragActive() ? viewer._pick(ev) : null;
      if (hit) {
        const { axis, slot } = hit.object.userData;
        // screen-space direction of "+1 index along the slice normal"
        const local = viewer.group.worldToLocal(hit.point.clone());
        const p1 = viewer.group.localToWorld(local.add(new THREE.Vector3().setComponent(axis, 1)));
        const dir = viewer._toScreen(p1).sub(viewer._toScreen(hit.point));
        drag = { mode: 'slice', slot, dir, startIndex: viewer.slices[slot].index, ...start };
        c.style.cursor = 'grabbing';
      } else {
        drag = { mode: 'rotate', ...start };
      }
    }
  });
  c.addEventListener('pointermove', (ev) => {
    viewer.inputSource = 'pointer';
    last = ev;
    if (!viewer.active) {
      if (ev.pointerType !== 'touch') viewer.onActiveChange(false, true);  // say how to start
      return;
    }
    if (touches.has(ev.pointerId)) {
      touches.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (pinch && touches.size === 2) {
        const now = twoFingers();
        if (now.dist > 0 && pinch.dist > 0) viewer.controls.zoom(pinch.dist / now.dist);
        viewer.controls.pan(now.x - pinch.x, now.y - pinch.y);
        pinch = now;
        viewer.dirty = true;
        return;
      }
    }
    held = SLICE_KEY.held(ev);
    if (!drag) {
      hover();
      if (viewer.probeEnabled) {
        const hit = viewer._pick(ev);
        viewer.onProbe(hit ? viewer._probe(hit) : null);
      }
      return;
    }
    const dx = ev.clientX - drag.lx, dy = ev.clientY - drag.ly;
    drag.lx = ev.clientX;
    drag.ly = ev.clientY;
    if (drag.mode === 'rotate') viewer.controls.rotate(dx, dy);
    else if (drag.mode === 'pan') viewer.controls.pan(dx, dy);
    else if (drag.mode === 'slice') {
      const d2 = drag.dir.lengthSq();
      if (d2 > 1e-6) {
        const tot = new THREE.Vector2(ev.clientX - drag.x, ev.clientY - drag.y);
        viewer.setPos(drag.slot, drag.startIndex + tot.dot(drag.dir) / d2, 150, true, true);
      }
    }
    viewer.dirty = true;
  });
  const end = (ev) => {
    if (ev.pointerType === 'touch') {
      const tap = !viewer.active && ev.type === 'pointerup';
      touches.delete(ev.pointerId);
      if (tap) {
        viewer.setActive(true);
        return;
      }
      if (pinch) {
        // one finger left of two: the gesture ends; no rotation picks up where it was
        if (touches.size < 2) {
          pinch = null;
          viewer.scheduleRefine();
        }
        if (c.hasPointerCapture(ev.pointerId)) c.releasePointerCapture(ev.pointerId);
        drag = null;
        return;
      }
    }
    if (ev.type === 'pointerup' && ev.button === 0 && drag?.mode === 'rotate' && !drag.activating
        && Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) < 4) {
      const rect = c.getBoundingClientRect();
      viewer.onSelect?.((ev.clientX - rect.left) / rect.width, (ev.clientY - rect.top) / rect.height,
        { alt: ev.altKey, shift: ev.shiftKey, ctrl: ev.ctrlKey, meta: ev.metaKey });
    }
    finish();
    if (c.hasPointerCapture(ev.pointerId)) c.releasePointerCapture(ev.pointerId);
    hover();
  };
  c.addEventListener('pointerup', end);
  c.addEventListener('pointercancel', end);
  c.addEventListener('pointerleave', () => {
    if (!drag) viewer._setHighlight(-1);
    if (!viewer.active) viewer.onActiveChange(false, false);
  });
  c.addEventListener('wheel', (ev) => {
    if (!viewer.active) {
      // the page around scrolls (and a pinch zooms it); say how to start
      viewer.onActiveChange(false, true);
      return;
    }
    ev.preventDefault();  // also blocks Ctrl+wheel page zoom
    viewer.inputSource = 'pointer';
    viewer.controls.zoom(Math.exp(ev.deltaY * 0.001));
    viewer.dirty = true;
    viewer.scheduleRefine();
  }, { passive: false });

  window.addEventListener('blur', () => {
    // a key released in another window (⌘-Tab) is never seen here
    held = space = false;
    hover();
  });
  window.addEventListener('keyup', (ev) => {
    if (ev.key === SLICE_KEY.key) {
      held = false;
      if (drag?.mode !== 'slice') hover();
    } else if (ev.key === ' ') {
      space = false;
      hover();
    }
  });
  window.addEventListener('keydown', (ev) => {
    if (!viewer.keyboard || !viewer.active) return;
    if (ev.target.closest?.('input, select, textarea, button, [contenteditable]')) return;
    viewer.inputSource = 'keyboard';
    if (ev.key === SLICE_KEY.key) {
      held = true;
      hover();
      return;
    }
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;  // keep browser shortcuts
    if (ev.key === ' ') {
      ev.preventDefault();  // no page scroll
      if (!space) {
        space = true;
        hover();
      }
      return;
    }
    if (!viewer.displayKeys && (ev.key === 'z' || ev.key === 'Z')) return;
    if (ev.key === 'r') viewer.resetView();
    else if (ev.key === 'z' || ev.key === 'Z') {
      // stretch |z| by 0.2, keeping its sign (negative: the axis points the other way)
      const s = viewer.axisScales.slice();
      s[2] = Math.sign(s[2]) * Math.max(0.2, Math.abs(s[2]) + (ev.key === 'z' ? 0.2 : -0.2));
      viewer.setAxisScales(s);
    } else return;
    ev.preventDefault();
    viewer.dirty = true;
  });
}
