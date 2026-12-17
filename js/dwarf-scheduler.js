// js/dwarf-scheduler.js

// -- DWARF NATIVE SCHEDULER (DEF-XXX) --------------------------------------------
// "Program this session to the Dwarf" - packages the current Best-of-Tonight
// plan cards into the shape described by DwarfLab's "Embedded scheduled
// shooting" spec (module 13, CMD_SYNC_SHOOTING_SCHEDULE = 16100, protocol
// >=1.9). We build the JSON/JS-object shape 1:1 from that doc's field names
// (ShootingScheduleMsg / ShootingTaskMsg -5.3) so a small local bridge script
// (dwarf_schedule_bridge.py, see chat) can serialize it to protobuf and push
// it to the Dwarf over its websocket. We do NOT talk protobuf/websocket
// directly from the browser - no compiled .proto classes are shipped to the
// page, and the Dwarf's control socket isn't reachable as plain JSON.
//
// ASSUMPTIONS (flagged - verify against the real device before relying on
// this for an unattended night):
//   - ra is exported in HOURS (0-24), matching this catalog's internal
//     convention (see _mosaicTarget's raH) - the spec doesn't state a unit.
//   - startTime/endTime are epoch MILLISECONDS (JS Date.getTime()).
//   - focusMode: 0 (autofocus) is used for every task; there's no per-target
//     autofocus toggle in the UI yet.
//   - filterModeIndex/filterModeName are taken from the existing
//     filterRec.filterId - the numeric *index* the device expects for a given
//     filter name is a firmware table we don't have locally, so filterMode is
//     left null and filterModeName carries the human name; the bridge script
//     is the place to map name ? index once you have that table.

var DWARF_SCHEDULE_BRIDGE_KEY = 'dso_dwarf_bridge_url';
// "Keep these targets in the catalog" box - the user's choice, remembered
// (off by default: nothing is kept unless asked).
var DWARF_KEEP_IN_CATALOG_KEY = 'dso_dwarf_keep_in_catalog';

function _dwarfKeepInCatalog() {
  try { return localStorage.getItem(DWARF_KEEP_IN_CATALOG_KEY) === '1'; }
  catch (e) { return false; }
}

function _dwarfSetKeepInCatalog(on) {
  try { localStorage.setItem(DWARF_KEEP_IN_CATALOG_KEY, on ? '1' : '0'); } catch (e) {}
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  })[c]);
}

function _dwarfDefaultBridgeUrl() {
  // If this page is being served BY astro_dwarf_session itself (see
  // components/api_routes.py's /catalog route - user-requested Sep 2026
  // specifically to fix mobile geolocation hanging on file:///content://,
  // which also solves this) - location.origin IS already the right
  // host:port, no IP to hand-type on a phone. Falls back to the old
  // localhost guess only for file:///content:// (location.origin is
  // "null" or the literal string "file://" there, never a real http(s)
  // origin an API call could use).
  if (/^https?:$/.test(location.protocol)) return location.origin + '/api/schedule';
  return 'http://127.0.0.1:8765/api/schedule';
}

function _dwarfBridgeUrl() {
  try { return localStorage.getItem(DWARF_SCHEDULE_BRIDGE_KEY) || _dwarfDefaultBridgeUrl(); }
  catch (e) { return _dwarfDefaultBridgeUrl(); }
}

function _dwarfSetBridgeUrl(url) {
  try { localStorage.setItem(DWARF_SCHEDULE_BRIDGE_KEY, url); } catch (e) {}
}

function _dwarfToast(msg) {
  // BUG FIX (Sep 2026): routed through the in-modal #dwarf-send-status
  // line first when the "Program session to the Dwarf" modal is open -
  // see that element's own comment for why the original bottom-of-
  // screen toast alone was invisible in that case (hidden behind the
  // modal's own much higher z-index). Still ALSO fires the original
  // toast underneath - harmless, and covers the (rarer) case where
  // this is called with the modal already closed.
  var inModal = document.getElementById('dwarf-send-status');
  if (inModal) {
    var isError = /fail|error|refused|unreachable|stale/i.test(msg);
    inModal.textContent = msg;
    inModal.style.color = isError ? 'var(--red,#e05a5a)' : 'var(--teal,#4fd8c8)';
  }
  var t = document.getElementById('mosaic-toast');
  if (t) { 
    t.textContent = msg; 
    t.classList.add('show'); 
    setTimeout(function () { t.classList.remove('show'); }, 2200); 
  } else { 
    console.log('[Dwarf] ' + msg); 
  }
}

function _dwarfUuid() {
  // "UUID" + millisecond timestamp, per §3.2.3 iOS/Android rule - reused
  // verbatim here so schedules created by this page sort/compare the same
  // way as ones created by the official app.
  var uuid = 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
    var r = Math.random() * 16 | 0, v = c === 'x' ? r : (r & 0x3 | 0x8);
    return v.toString(16);
  });
  return uuid + Date.now();
}

const _DWARF_FILTER_DEVICE_NAME = {
  // Maps FILTER_CATALOG ids (this catalog's own vocabulary) to the
  // Dwarf's own filter names (AllowedIRFilter/AllowedIRFilterMini in
  // dwarf_python_api's data_utils.py - index 1/2 share these exact
  // names on both D3 and Mini; only index 0's name differs by model,
  // and neither dwarf-astro nor dwarf-duo maps to index 0).
  'dwarf-astro': 'Astro Filter',
  'dwarf-duo': 'Duo-Band Filter',
  'dwarf-vis': 'VIS Filter',   // D3-only per FILTER_CATALOG's rigAvailability
};

function _dwarfTaskFromPlan(p, ctx) {
  // ctx: the Dwarf and spot chosen in the panel (see _dwarfWindowFor) -
  // null keeps the plan's own window.
  const tuple = (p.id && typeof _findAtlasTupleById === 'function') ? _findAtlasTupleById(p.id) : null;
  const ra  = tuple ? tuple[2] : (p.ra != null ? p.ra : null);
  const dec = tuple ? tuple[3] : (p.dec != null ? p.dec : null);
  const fr = p.filterRec || {};
  const win = _dwarfWindowFor(p, ra, dec, ctx);

  return {
    name: p.name || 'Target Unknown',
    // The plan this task comes from: the panel's checkbox rows are matched
    // back to their plan by it. Carried on the task itself because the
    // tasks are re-sorted (_dwarfSequenceTasks) and those without RA / Dec
    // dropped - matching them by position ticked the wrong targets.
    planId: p.id,
    ra: ra,
    dec: dec,
    // startTime/endTime are NOT set here anymore - see _dwarfSequenceTasks
    // in buildDwarfShootingSchedule. p.usableStart/usableEnd is each
    // target's own VISIBILITY window (when it's above the horizon), not a
    // TIME SLOT - every plan card shares most of the same night, so using
    // usableStart/usableEnd directly gave every task nearly identical,
    // heavily overlapping start/end times. Field-confirmed (Sep 2026): a
    // schedule with several tasks sharing the same start/end was rejected
    // with CODE_SHOOTING_SCHEDULE_TIME_CONFLICT (-16302) - the Dwarf has
    // one camera, it can't image N targets in the same slot.
    //
    // With a Dwarf's spot chosen (ctx), the window is recomputed from that
    // Dwarf's site with the spot's horizon (_dwarfWindowFor).
    _usableStart: win.start,
    _usableEnd:   win.end,
    _never: win.never,
    startTime: null,
    endTime: null,
    // shutterIndex/gainIndex/filterModeIndex are resolved server-side
    // (dwarf_utils.py's perform_sync_shooting_schedule, via the real
    // AllowedExposures*/get_ir_filter_index_by_name lookup tables) - see
    // that function's own comment. Field-confirmed (Sep 2026): sending
    // these as null made the device accept the sync (code 0) but then
    // fail every task instantly (SHOOTING_TASK_STATUS_FAILED, code -1)
    // without ever attempting to point - it needs the real numeric
    // index, a human-readable name alone isn't enough.
    shutterIndex: null,
    shutterName: fr.subSec != null ? String(fr.subSec) : (p.exp ? String(p.exp) : null),
    gainIndex: null,
    gainName: fr.gain != null ? String(fr.gain) : (p.gain ? String(p.gain) : null),
    // count: 0, NOT null - field-confirmed (Sep 2026): the official
    // app's own successful schedules (a real device dump via CMD_GET_
    // ALL_SHOOTING_SCHEDULE) always send count:0, never null/omitted -
    // 0 apparently means "shoot until the task's own end_time", the
    // catalog page's actual intent here (it never computes a target
    // shot count). Sending null instead triggered CODE_SHOOTING_
    // SCHEDULE_INVALID_SHOOTING_DURATION (-16301) on a real device,
    // even with an otherwise perfectly reasonable window/exposure.
    count: 0,
    stacked: 0,
    filterModeIndex: null,
    // Was fr.filterId directly (this catalog's own id, e.g. "dwarf-
    // astro") - the Dwarf's own lookup table has never heard of that
    // string. Mapped to the device's real filter name so dwarf_utils.py
    // can resolve an index from it.
    filterModeName: _DWARF_FILTER_DEVICE_NAME[fr.filterId || p.filterId] || fr.filterId || p.filterId || null,
    schedule_task_id: _dwarfUuid(),
    createFrom: 2,
    // What the atlas knows about the target, for astro_dwarf_session's
    // catalog_add_on.json (components/catalog_add_on.py) - removed there
    // before the schedule is stored or sent to the device.
    catalogMeta: _dwarfCatalogMeta(p, tuple),
  };
}

function _dwarfCatalogMeta(p, tuple) {
  // Atlas tuple: id, type, raHours, decDeg, mag, sizeArcmin, constellation,
  // commonName, messierXref (see _parseAtlasCompact in catalog.html).
  if (!tuple) return null;
  return {
    id: tuple[0],
    type: tuple[1] || p.type || null,
    mag: tuple[4],
    size: tuple[5],
    con: tuple[6] || null,
    commonName: tuple[7] || null,
    messier: tuple[8] || null,
  };
}

const _DWARF_TASK_GAP_MS = 5 * 60 * 1000;
const _DWARF_START_LEAD_MS = 5 * 60 * 1000;
const _DWARF_STEP_MS = 5 * 60 * 1000;
// Lowest altitude a target is shot at - the catalog's own usable hours
// (_planComputeUsableHours) use 20 deg; a spot's horizon raises it
// wherever it is higher.
const _DWARF_MIN_ALT = 20;

/* ---------- The sky from a Dwarf's spot (user-requested Dec 2026) ----------
   One Dwarf = one spot. ctx (built by the panel) holds where that Dwarf is
   set up in astro_dwarf_session (lat, lon - GET /api/spots) and the chosen
   spot's horizon: 360 altitudes, one per degree of azimuth (0=N, 90=E, as
   spots.json and catalog.html's azimuthAt). Uses catalog.html's own
   altitudeAt / azimuthAt / dateToJD / gmstHoursFromJD / astroNightWindow. */

function _dwarfHorizonAt(horizon, az) {
  const base = Math.floor(az), f = az - base;
  const at = i => horizon[((i % 360) + 360) % 360];
  return at(base) * (1 - f) + at(base + 1) * f;
}

function _dwarfIsUp(raH, dec, ctx, ms) {
  const lst = ((gmstHoursFromJD(dateToJD(new Date(ms))) + ctx.lon / 15) % 24 + 24) % 24;
  const alt = altitudeAt(raH, dec, ctx.lat, lst);
  if (alt < _DWARF_MIN_ALT) return false;
  return !ctx.horizon || alt >= _dwarfHorizonAt(ctx.horizon, azimuthAt(raH, dec, ctx.lat, lst));
}

function _dwarfNightOf(p, ctx) {
  // The night the plan was made for (Best of Tonight can plan the dark
  // week of another month): the evening before its usable window,
  // anchored at local noon as the catalog's own plans anchor it.
  const ref = (p.usableStart instanceof Date) ? p.usableStart.getTime() : (p.usableStart || Date.now());
  const d = new Date(ref);
  if (d.getHours() < 12) d.setDate(d.getDate() - 1);
  const anchor = new Date(d.getFullYear(), d.getMonth(), d.getDate(), 12, 0, 0);
  return (typeof astroNightWindow === 'function') ? astroNightWindow(anchor, ctx.lat, ctx.lon) : null;
}

function _dwarfUsableWindow(raH, dec, ctx, win) {
  // Longest stretch of the night the target is above both 20 deg and the
  // spot's horizon.
  let best = null, runStart = null;
  for (let t = win.startUTC.getTime(); t <= win.endUTC.getTime(); t += _DWARF_STEP_MS) {
    if (_dwarfIsUp(raH, dec, ctx, t)) {
      if (runStart === null) runStart = t;
      if (!best || t - runStart > best.end - best.start) best = { start: runStart, end: t };
    } else {
      runStart = null;
    }
  }
  return best && best.end > best.start ? best : null;
}

function _dwarfWindowFor(p, ra, dec, ctx) {
  // {start, end, never}: the target's usable window from the Dwarf's spot.
  // never: not up once from there - it keeps the whole night, so it still
  // gets a slot if the person ticks it, shown as hidden.
  if (ctx && ctx.lat != null && ra != null && dec != null) {
    const win = _dwarfNightOf(p, ctx);
    if (win && win.startUTC) {
      const w = _dwarfUsableWindow(ra, dec, ctx, win);
      if (w) return { start: w.start, end: w.end, never: false };
      return { start: win.startUTC.getTime(), end: win.endUTC.getTime(), never: true };
    }
  }
  // No site known: the plan's own window, computed by the catalog for its
  // active site without any horizon.
  return {
    start: (p.usableStart instanceof Date) ? p.usableStart.getTime() : (p.usableStart || Date.now()),
    end:   (p.usableEnd   instanceof Date) ? p.usableEnd.getTime()   : (p.usableEnd || (Date.now() + 4 * 3600 * 1000)),
    never: false,
  };
}

function _dwarfSlotVisibility(raH, dec, ctx, start, end) {
  // How much of a slot the target spends above 20 deg and the horizon,
  // sampled every 5 min (both ends included).
  const times = [];
  for (let t = start; t < end; t += _DWARF_STEP_MS) times.push(t);
  times.push(end);
  const up = times.filter(t => _dwarfIsUp(raH, dec, ctx, t)).length;
  return { pct: Math.round(100 * up / times.length),
           status: up === times.length ? 'visible' : (up === 0 ? 'hidden' : 'partial') };
}

function _dwarfFreeSegments(from, to, busy) {
  // [from, to] minus the time already taken on the Dwarf, each taken task
  // widened by the gap the device needs before / after it.
  let segs = [[from, to]];
  (busy || []).forEach(b => {
    const s = b.start - _DWARF_TASK_GAP_MS, e = b.end + _DWARF_TASK_GAP_MS;
    segs = segs.flatMap(([a, z]) => (e <= a || s >= z) ? [[a, z]]
      : [[a, Math.min(z, s)], [Math.max(a, e), z]].filter(([x, y]) => y - x >= 60 * 1000));
  });
  return segs;
}

// Shortest slot worth sending: a target with less usable time than this
// left in its window (from this spot, around the time already taken) is
// not sent.
const _DWARF_MIN_SLOT_MS = 10 * 60 * 1000;

function _dwarfPlaceInOrder(order, segs, t0) {
  // Places the tasks one after the other in this order, each slot inside
  // its own usable window (_usableStart/_usableEnd) and inside the free
  // time (segs). Each takes a fair share of the time left up to the
  // latest end of the tasks still to place; the free time left around
  // the slots is then given to them, still within their windows.
  const slots = [], unplaced = [];
  let cursor = t0;
  order.forEach((t, k) => {
    const rest = order.slice(k);
    const latest = Math.max.apply(null, rest.map(r => r._usableEnd));
    const from = Math.max(cursor, t._usableStart, t0);
    let slot = null;
    for (const [a, z] of segs) {
      if (a >= t._usableEnd) break;
      const s = Math.max(a, from);
      const limit = Math.min(z, t._usableEnd);
      if (limit - s < _DWARF_MIN_SLOT_MS) continue;
      const share = (latest - s - _DWARF_TASK_GAP_MS * (rest.length - 1)) / rest.length;
      slot = { t: t, start: s, end: Math.min(limit, s + Math.max(share, _DWARF_MIN_SLOT_MS)), segStart: a, segEnd: z };
      break;
    }
    if (slot) { slots.push(slot); cursor = slot.end + _DWARF_TASK_GAP_MS; }
    else unplaced.push(t);
  });
  slots.forEach((sl, i) => {
    const next = slots[i + 1];
    sl.end = Math.max(sl.end, Math.min(sl.t._usableEnd, sl.segEnd, next ? next.start - _DWARF_TASK_GAP_MS : Infinity));
  });
  slots.forEach((sl, i) => {
    const prev = slots[i - 1];
    sl.start = Math.min(sl.start, Math.max(sl.t._usableStart, sl.segStart, t0, prev ? prev.end + _DWARF_TASK_GAP_MS : -Infinity));
  });
  return { slots: slots, unplaced: unplaced };
}

function _dwarfPlacementScore(r) {
  // As many targets as possible first, then balanced slots: the sum of
  // the log of each slot's minutes favours sharing over one long slot.
  return r.slots.length * 1e6 + r.slots.reduce((sum, s) => sum + Math.log((s.end - s.start) / 60000), 0);
}

function _dwarfOrders(tasks) {
  // The orders tried: every one up to 7 targets (5040), else a few
  // natural ones. Setting-first comes first, so it wins a tie.
  const byEnd = tasks.slice().sort((a, b) => a._usableEnd - b._usableEnd || a._usableStart - b._usableStart);
  if (byEnd.length > 7) {
    const by = f => tasks.slice().sort((a, b) => f(a) - f(b));
    return [byEnd, by(t => t._usableStart), by(t => (t._usableStart + t._usableEnd) / 2),
            by(t => t._usableEnd - t._usableStart)];
  }
  const out = [];
  const permute = (head, left) => {
    if (!left.length) { out.push(head); return; }
    left.forEach((t, i) => permute(head.concat([t]), left.slice(0, i).concat(left.slice(i + 1))));
  };
  permute([], byEnd);
  return out;
}

function _dwarfSequenceTasks(tasks, busy) {
  // Give each task a NON-OVERLAPPING slot (overlapping slots are what
  // triggered CODE_SHOOTING_SCHEDULE_TIME_CONFLICT, Sep 2026) INSIDE ITS
  // OWN USABLE WINDOW (user-asked Dec 2026): the window computed from the
  // Dwarf's spot (above 20 deg and its horizon), so a target is shot
  // only while it is really visible from there.
  //
  // The orders the targets can follow are tried (_dwarfOrders) and the
  // best placement kept (_dwarfPlacementScore): most targets placed, then
  // the most balanced slots. A target whose window has no free time left
  // (_DWARF_MIN_SLOT_MS at least) is returned in `unplaced`.
  //
  // Slots never start in the past, are separated by _DWARF_TASK_GAP_MS
  // (the official app never schedules back-to-back tasks: 8-32 min gaps
  // in a real device dump, Oct 2026 - the device needs that time to
  // slew/calibrate), and never overlap `busy`: the tasks already on that
  // Dwarf or waiting for it ("pas de chevauchement", Dec 2026).
  // dwarf_python_api then snaps every start/end to whole minutes (the
  // device rejects any other duration with -16301).
  const strip = ({ _usableStart, _usableEnd, _never, ...clean }) => clean;
  const withWindow = tasks.filter(t => t._usableStart != null && t._usableEnd != null);
  if (!withWindow.length) return { placed: [], unplaced: [] };
  const t0 = Date.now() + _DWARF_START_LEAD_MS;
  const latest = Math.max.apply(null, withWindow.map(t => t._usableEnd));
  const segs = latest > t0 ? _dwarfFreeSegments(t0, latest, busy) : [];

  let best = null;
  _dwarfOrders(withWindow).forEach(order => {
    const r = _dwarfPlaceInOrder(order, segs, t0);
    r.score = _dwarfPlacementScore(r);
    if (!best || r.score > best.score + 1e-9) best = r;
  });
  const placed = best.slots.slice().sort((a, b) => a.start - b.start)
    .map(s => ({ ...strip(s.t), startTime: Math.round(s.start), endTime: Math.round(s.end) }));
  return { placed: placed, unplaced: best.unplaced.map(strip), score: best.score };
}

/* ---------- Sharing the targets between the Dwarfs (user-requested Dec 2026) ----------
   members: [{uid, ctx, model}] - each Dwarf with its spot (ctx as the
   panel builds it, busy included). Each target goes to one Dwarf: the
   one from which it can be placed (visible from its spot, free time in
   its window), so that the most targets are shot, then with the most
   balanced slots (the sum of every Dwarf's _dwarfPlacementScore). */

function _dwarfExposureOk(exposures, task) {
  // The Dwarf has this exposure (GET /api/dwarfs "exposures"): dwarf_python_api
  // refuses the whole schedule otherwise (a Dwarf 2 stops at 15 s, a target
  // planned at 60 s for a Dwarf 3 cannot go to it). Unknown list: allowed.
  return !exposures || !task.shutterName || exposures.indexOf(String(task.shutterName)) >= 0;
}

function _dwarfCanTake(member, task) {
  // The VIS filter is on the Dwarf 3 only (FILTER_CATALOG's rigAvailability)
  if (task.filterModeName === 'VIS Filter' && !/3/.test(member.model || '')) return false;
  if (!_dwarfExposureOk(member.exposures, task)) return false;
  return task.ra != null && task.dec != null && !task._never;
}

function _dwarfShare(plans, members) {
  const tasks = {};   // uid -> planId -> task computed from that Dwarf's spot
  members.forEach(m => {
    tasks[m.uid] = {};
    plans.forEach(p => { tasks[m.uid][p.id] = _dwarfTaskFromPlan(p, m.ctx); });
  });
  const eligible = {};
  plans.forEach(p => { eligible[p.id] = members.filter(m => _dwarfCanTake(m, tasks[m.uid][p.id])); });

  const memo = new Map();
  const evalSet = (m, ids) => {
    const key = m.uid + '|' + ids.slice().sort().join(',');
    if (!memo.has(key)) {
      memo.set(key, ids.length ? _dwarfSequenceTasks(ids.map(id => tasks[m.uid][id]), m.ctx.busy)
                               : { placed: [], unplaced: [], score: 0 });
    }
    return memo.get(key);
  };
  const owner = {};   // planId -> uid (or absent)
  const setOf = uid => plans.filter(p => owner[p.id] === uid).map(p => p.id);
  const total = () => members.reduce((sum, m) => sum + evalSet(m, setOf(m.uid)).score, 0);

  // Greedy: the targets with the fewest Dwarfs able to take them, then
  // the shortest windows, first; each to the Dwarf where it adds most.
  const order = plans.filter(p => eligible[p.id].length).sort((a, b) =>
    eligible[a.id].length - eligible[b.id].length ||
    Math.min.apply(null, eligible[a.id].map(m => tasks[m.uid][a.id]._usableEnd - tasks[m.uid][a.id]._usableStart)) -
    Math.min.apply(null, eligible[b.id].map(m => tasks[m.uid][b.id]._usableEnd - tasks[m.uid][b.id]._usableStart)));
  order.forEach(p => {
    let best = null;
    eligible[p.id].forEach(m => {
      const ids = setOf(m.uid);
      const gain = evalSet(m, ids.concat([p.id])).score - evalSet(m, ids).score;
      if (!best || gain > best.gain + 1e-9) best = { uid: m.uid, gain: gain };
    });
    if (best) owner[p.id] = best.uid;
  });
  // Then move one target at a time to another Dwarf while it improves,
  for (let pass = 0; pass < 4; pass++) {
    let improved = false;
    order.forEach(p => {
      const from = owner[p.id];
      let bestScore = total(), bestUid = from;
      eligible[p.id].forEach(m => {
        if (m.uid === from) return;
        owner[p.id] = m.uid;
        const sc = total();
        if (sc > bestScore + 1e-6) { bestScore = sc; bestUid = m.uid; }
      });
      owner[p.id] = bestUid;
      if (bestUid !== from) improved = true;
    });
    // and swap two targets between two Dwarfs while it improves (one move
    // alone can miss it: each Dwarf's other target then fills its gap)
    order.forEach((p, i) => order.slice(i + 1).forEach(q => {
      const a = owner[p.id], b = owner[q.id];
      if (!a || !b || a === b) return;
      if (!eligible[p.id].some(m => m.uid === b) || !eligible[q.id].some(m => m.uid === a)) return;
      const before = total();
      owner[p.id] = b; owner[q.id] = a;
      if (total() > before + 1e-6) improved = true;
      else { owner[p.id] = a; owner[q.id] = b; }
    }));
    if (!improved) break;
  }

  const byUid = {};
  const placedIds = new Set();
  members.forEach(m => {
    const ids = setOf(m.uid);
    const r = evalSet(m, ids);
    const placed = new Set(r.placed.map(t => t.planId));
    byUid[m.uid] = plans.filter(p => placed.has(p.id));
    placed.forEach(id => placedIds.add(id));
  });
  return {
    byUid: byUid,   // uid -> the plans that Dwarf shoots
    unassigned: plans.filter(p => !placedIds.has(p.id)).map(p => ({
      plan: p,
      // why: masked from every spot (or VIS on no Dwarf 3), else no free time
      never: !eligible[p.id].length,
      // no Dwarf taking part has its exposure
      exposure: members.length > 0 && members.every(m => !_dwarfExposureOk(m.exposures, tasks[m.uid][p.id])),
    })),
  };
}

function _dwarfBuild(plans, meta, ctx) {
  const site = (typeof getActiveLocation === 'function') ? getActiveLocation() : null;
  const known = ctx && ctx.lat != null;
  const rawTasks = (plans || []).map(p => _dwarfTaskFromPlan(p, ctx)).filter(t => t.ra != null && t.dec != null);
  const { placed: tasks, unplaced } = _dwarfSequenceTasks(rawTasks, ctx && ctx.busy);
  const starts = tasks.map(t => t.startTime).filter(x => x != null);
  const ends   = tasks.map(t => t.endTime).filter(x => x != null);

  // The catalog's Best of Tonight passes no title: its own site's name
  // was used instead, doubling the Dwarf's site (user-reported Dec 2026:
  // "L - La Paquelais / Piscine", "L" being the catalog's site).
  const title = meta.title || 'Best of Tonight';
  const siteName = (known && ctx.siteName) || (site && site.name) || 'site';

  const sched = {
    scheduleId: _dwarfUuid(),
    scheduleName: title + ' - ' + siteName + (ctx && ctx.spotName ? ' / ' + ctx.spotName : '') +
      ' - ' + new Date().toLocaleDateString('en-CA'),
    startTime: starts.length ? Math.min.apply(null, starts) : null,
    endTime:   ends.length   ? Math.max.apply(null, ends)   : null,
    lock: 0,
    password: '',
    paramsMode: 0,
    params: {
      longitude: known ? ctx.lon : (site ? site.lon : null),
      latitude:  known ? ctx.lat : (site ? site.lat : null),
      cityName: siteName === 'site' ? '' : siteName,
      focusMode: 0,
    },
    shooting_tasks: tasks,
  };
  return { sched, unplaced };
}

export function buildDwarfShootingSchedule(plans, meta = {}, ctx = null) {
  return _dwarfBuild(plans, meta, ctx).sched;
}

function _dwarfStalenessWarning(sched) {
  // Field-confirmed (Sep 2026): the Dwarf rejects a schedule whose
  // start_time is too far from "now" with CODE_SHOOTING_SCHEDULE_
  // START_TIME_TOO_FAR (-16308, PDF §6.1, "exceeds 12 hours"). The most
  // common way to hit this isn't a real scheduling mistake - it's simply
  // that the catalog page computes "tonight"'s sunset/sunrise window
  // ONCE at page load, using the date at that moment; leaving the tab
  // open across a day boundary (or just walking away for a while) means
  // every plan card keeps showing yesterday's night, silently, with no
  // visual cue that anything is stale. Checked client-side here so the
  // person gets a clear "reload the page" message instead of a bare
  // error code after a failed device round-trip.
  const now = Date.now();
  const TWELVE_H = 12 * 60 * 60 * 1000;
  if (sched.endTime && sched.endTime < now) {
    return "⚠ This plan's whole window has already ended — the page was likely left open since an earlier day. Reload the page (not just \"roll again\": that only reshuffles targets, it doesn't recompute tonight's date) before sending.";
  }
  // Starting MORE than 12h from now is fine: the bridge keeps it pending
  // and syncs it automatically once within 12h (device-confirmed limit,
  // Oct 2026). Only a start long PAST means yesterday's stale plan.
  if (sched.startTime && now - sched.startTime > TWELVE_H) {
    return "⚠ This plan's start time is more than 12h in the past — reload the page to recompute tonight's window before sending.";
  }
  return null;
}

/* ---------- Dwarf, spot and targets already given (user-requested Dec 2026) ----------
   The targets may be shared between several Dwarfs, one spot each: pick a
   Dwarf then its spot, see for each target whether it is visible from
   there on its slot, tick and send; then the next Dwarf, the targets
   already sent staying flagged. */

const DWARF_SPOT_KEY = 'dso_dwarf_spot';          // {dwarfUid: "site/spot" or "" for none}
const DWARF_LAST_UID_KEY = 'dso_dwarf_last_uid';

function _dwarfSpotChoices() {
  try { return JSON.parse(localStorage.getItem(DWARF_SPOT_KEY) || '{}') || {}; } catch (e) { return {}; }
}
function _dwarfSetSpotChoice(uid, key) {
  try { const v = _dwarfSpotChoices(); v[uid] = key; localStorage.setItem(DWARF_SPOT_KEY, JSON.stringify(v)); } catch (e) {}
}
function _dwarfSpotKey(s) { return s.site + '/' + s.name; }

function _dwarfSpotOf(uid, info) {
  // The spot remembered for this Dwarf, else the first of its site ("" = none)
  const keys = ((info && info.spots) || []).map(_dwarfSpotKey).concat(['']);
  const saved = _dwarfSpotChoices()[uid];
  return (saved != null && keys.indexOf(saved) >= 0) ? saved : keys[0];
}

// "All Dwarfs - share the targets automatically" in the Dwarf list, and
// the Dwarfs left out of the sharing (unticked there, remembered).
const _DWARF_SHARE = '__share__';
const DWARF_SHARE_OFF_KEY = 'dso_dwarf_share_off';

function _dwarfShareOff() {
  try { const v = JSON.parse(localStorage.getItem(DWARF_SHARE_OFF_KEY) || '[]'); return Array.isArray(v) ? v : []; } catch (e) { return []; }
}
function _dwarfSetShareOff(uids) {
  try { localStorage.setItem(DWARF_SHARE_OFF_KEY, JSON.stringify(uids)); } catch (e) {}
}

function _dwarfKm(lat1, lon1, lat2, lon2) {
  const north = (lat1 - lat2) * 111.2;
  const east = (lon1 - lon2) * 111.2 * Math.cos(lat1 * Math.PI / 180);
  return Math.hypot(north, east);
}

function _dwarfSameTarget(task, t) {
  // A task already on a Dwarf points at this target: RA/Dec within 0.25
  // deg (names may differ), or the same name when it has no coordinates.
  const ra = parseFloat(task.ra), dec = parseFloat(task.dec);
  if (isFinite(ra) && isFinite(dec) && t.ra != null && t.dec != null) {
    const r = Math.PI / 180;
    const c = Math.sin(dec * r) * Math.sin(t.dec * r) +
              Math.cos(dec * r) * Math.cos(t.dec * r) * Math.cos((ra - t.ra) * 15 * r);
    return Math.acos(Math.max(-1, Math.min(1, c))) / r < 0.25;
  }
  const n = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  return !!n(task.name) && n(task.name) === n(t.name);
}

// A window ending before the first slot could start: nothing left of it.
function _dwarfWindowOver(t) {
  return t._usableEnd != null && t._usableEnd < Date.now() + _DWARF_START_LEAD_MS + _DWARF_MIN_SLOT_MS;
}

const _dwarfHhmm = ms => ms ? new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '—';

function _dwarfVisibilityCell(t, ctx, on) {
  if (!ctx || ctx.lat == null) return '—';
  if (on && t.startTime) {
    const v = _dwarfSlotVisibility(t.ra, t.dec, ctx, t.startTime, t.endTime);
    if (v.status === 'visible') return '<span style="color:var(--teal,#4fd8c8)">✅ visible</span>';
    if (v.status === 'hidden') return '<span style="color:var(--red,#e05a5a)">✕ masked</span>';
    return '<span style="color:#e0a050">◐ ' + (100 - v.pct) + '% masked</span>';
  }
  if (t._never) return '<span style="color:var(--red,#e05a5a)">✕ masked all night</span>';
  return 'up ' + _dwarfHhmm(t._usableStart) + '–' + _dwarfHhmm(t._usableEnd);
}

function _dwarfSummaryHtml(rows, ctx) {
  // rows: [{t (task), on (ticked), placed (has a slot), tags (html),
  // dwarf? (shared: who shoots it), ctx? (that Dwarf's), vis? (html)}] -
  // the scheduled ones, then the ticked ones left without free time, then
  // the unticked ones greyed (no slot) so they can be ticked again.
  const withDwarf = rows.some(r => r.dwarf !== undefined);
  const row = r => {
    const t = r.t;
    const when = r.placed ? _dwarfHhmm(t.startTime) + '–' + _dwarfHhmm(t.endTime)
      : (r.on ? '<span style="color:var(--red,#e05a5a)">' + (r.why || 'no free time') + '</span>' : 'left out');
    return '<tr' + (r.placed ? '' : ' style="opacity:' + (r.on ? '.8' : '.45') + '"') + '><td><input type="checkbox" class="dwarf-task-checkbox" data-plan-id="' +
      escapeHtml(t.planId) + '"' + (r.on ? ' checked' : '') + '></td>' +
      '<td>' + escapeHtml(t.name) + r.tags + '</td>' +
      (withDwarf ? '<td>' + escapeHtml(r.dwarf || '—') + '</td>' : '') +
      '<td>' + when + '</td>' +
      '<td>' + (r.vis !== undefined ? r.vis : _dwarfVisibilityCell(t, r.ctx || ctx, r.placed)) + '</td>' +
      '<td>' + (_dwarfExposureOk((r.ctx || ctx || {}).exposures, t) ? escapeHtml(t.shutterName || '—') + 's'
                : '<span style="color:var(--red,#e05a5a)" title="This Dwarf has no such exposure">' + escapeHtml(t.shutterName) + 's ✕</span>') +
        ' @ ' + escapeHtml(t.gainName || '—') + '</td>' +
      '<td>' + escapeHtml(t.filterModeName || '—') + '</td></tr>';
  };
  return '<table class="dwarf-sched-table"><thead><tr><th></th><th>Target</th>' + (withDwarf ? '<th>Dwarf</th>' : '') + '<th>Window</th><th>From the spot</th><th>Exp/Gain</th><th>Filter</th></tr></thead>' +
         '<tbody>' + rows.map(row).join('') + '</tbody></table>';
}

export function openDwarfProgramPanel(plans, meta) {
// Accepte plans s'il s'agit d'un tableau unique ou d'un seul objet cible
  const planList = Array.isArray(plans) ? plans : [plans];
  const valid = planList.filter(p => p && (p.id || p.name));
  meta = meta || {};

  if (!valid.length) {
    _dwarfToast('No plans to program.');
    return;
  }

  // Every plan starts checked; unchecking one re-flows the remaining
  // targets' time slots (see _dwarfSequenceTasks) rather than leaving a
  // gap where the deselected target used to sit. The panel itself
  // unticks a target masked all night from the chosen spot, or already
  // given to a Dwarf (autoOff) - until the person ticks / unticks it by
  // hand (touched), after which it is left as they set it.
  const selectedIds = new Set(valid.map(p => p.id));
  const autoOff = new Set();
  const touched = new Set();
  const sentTo = {};      // planId -> "Dwarf A / Terrasse", sent from this panel
  const sentTasks = {};   // dwarfUid -> tasks sent from this panel (until /api/assigned shows them)
  const baseTasks = {};   // planId -> task without spot, for its RA / Dec
  valid.forEach(p => { baseTasks[p.id] = _dwarfTaskFromPlan(p, null); });
  let devices = [];
  let assigned = {};      // dwarfUid -> {name, tasks} (GET /api/assigned)
  const spotsByUid = {};  // dwarfUid -> GET /api/spots answer
  let ctx = null;
  let sched = null;   // (re)built by rebuild(), read by the button handlers via closure
  let json = '';

  let ov = document.getElementById('dwarf-sched-overlay');
  if (!ov) {
    ov = document.createElement('div');
    ov.id = 'dwarf-sched-overlay';
    ov.style.cssText = 'position:fixed;inset:0;background:rgba(4,8,16,.82);z-index:9500;display:flex;align-items:center;justify-content:center;padding:16px';
    document.body.appendChild(ov);
  }
  const selectCss = 'width:100%;box-sizing:border-box;margin:4px 0 10px;padding:6px 8px;background:var(--bg3,#0d1526);border:1px solid var(--border,#1c2c48);border-radius:6px;color:inherit;font-size:12px';
  ov.innerHTML =
    '<div style="background:var(--panel,#0a1020);border:1px solid var(--border2,#243550);border-radius:10px;max-width:720px;width:100%;max-height:86vh;overflow:auto;padding:18px;font-family:var(--body,sans-serif);color:var(--text,#c8d8f0)">' +
      '<div style="font-family:var(--head,sans-serif);font-size:20px;margin-bottom:8px">Program session to the Dwarf</div>' +
      '<div style="font-size:11px;color:var(--text3,#4a6a95)">Target Dwarf:</div>' +
      '<select id="dwarf-target-select" style="' + selectCss + '">' +
        '<option value="">Loading devices…</option>' +
      '</select>' +
      '<div id="dwarf-spot-row" style="display:none">' +
        '<div style="font-size:11px;color:var(--text3,#4a6a95)">Its spot (horizon):</div>' +
        '<select id="dwarf-spot-select" style="' + selectCss + '"></select>' +
      '</div>' +
      '<div id="dwarf-share-row" style="display:none;margin:0 0 10px"></div>' +
      '<div id="dwarf-dynamic-region"></div>' +
      '<div style="margin-top:14px;font-size:11px;color:var(--text3,#4a6a95)">astro_dwarf_session URL (run it with a fixed --port):</div>' +
      '<input id="dwarf-bridge-url" type="text" value="' + escapeHtml(_dwarfBridgeUrl()) +
        '" style="width:100%;box-sizing:border-box;margin:4px 0 8px;padding:6px 8px;background:var(--bg3,#0d1526);border:1px solid var(--border,#1c2c48);border-radius:6px;color:inherit;font-family:var(--mono,monospace);font-size:12px">' +
      '<label style="display:flex;gap:8px;align-items:flex-start;margin:0 0 12px;font-size:12px;color:var(--text2,#7a9bc5);cursor:pointer">' +
        '<input type="checkbox" id="dwarf-keep-in-catalog"' + (_dwarfKeepInCatalog() ? ' checked' : '') + ' style="margin-top:2px">' +
        '<span>Keep these targets in astro_dwarf_session\'s catalog (catalog_add_on.json, shared with Dwarfium Scope Archive) ' +
        '— objects already in the catalog are not added twice.</span>' +
      '</label>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
        '<button type="button" id="dwarf-btn-send" class="btn-plan-mosaic">⇪ Send to bridge</button>' +
        '<button type="button" id="dwarf-btn-copy" class="btn-plan-mosaic">⧉ Copy JSON</button>' +
        '<button type="button" id="dwarf-btn-dl" class="btn-plan-mosaic">⬇ Download .json</button>' +
        '<button type="button" id="dwarf-btn-close" class="btn-plan-mosaic" style="margin-left:auto">Close</button>' +
      '</div>' +
      // BUG FIX (Sep 2026, user-reported: "pas de retour visuel en cas de
      // success ou d'erreur"): _dwarfToast()'s bottom-of-screen toast has
      // z-index:2400, but THIS modal (#dwarf-sched-overlay) has z-index:
      // 9500 and stays open while sending - every toast triggered from a
      // button in here (Send, Copy, Download) was rendering completely
      // hidden behind the modal itself, invisible until the person closed
      // it. This status line sits INSIDE the modal instead, impossible to
      // hide behind it - see _dwarfToast's own updated comment for how
      // messages get routed here now.
      '<div id="dwarf-send-status" style="margin-top:10px;font-size:12px;min-height:1.4em"></div>' +
    '</div>';

  const dynamicRegion = document.getElementById('dwarf-dynamic-region');
  const select = document.getElementById('dwarf-target-select');
  const spotRow = document.getElementById('dwarf-spot-row');
  const spotSelect = document.getElementById('dwarf-spot-select');
  const shareRow = document.getElementById('dwarf-share-row');
  let stalenessWarning = null;
  let shared = null;      // share mode: [{uid, ctx, sched, label}] built by rebuildShare()

  const isShare = () => select.value === _DWARF_SHARE;

  function currentCtx() {
    return ctxFor(select.value, spotSelect.value);
  }

  function ctxFor(uid, spotKey) {
    // Where this Dwarf is set up, its spot and the time already taken on
    // it. Falls back to the catalog's active site when the Dwarf has no
    // location (or is a virtual "auto" entry, resolved only at send time).
    const dev = devices.find(d => d.dwarfUid === uid) || null;
    const site = (typeof getActiveLocation === 'function') ? getActiveLocation() : null;
    const c = {
      uid: uid, deviceName: dev ? dev.name : '', virtual: !!(dev && dev.virtual),
      lat: site && typeof site.lat === 'number' ? site.lat : null, lon: site ? (site.lon || 0) : null,
      siteName: site ? (site.name || '') : '', catalogSite: site, fromDwarf: false,
      horizon: null, spotName: '', busy: [],
    };
    if (!dev || dev.virtual) return c;
    const info = spotsByUid[uid];
    if (info && info.latitude != null && info.longitude != null) {
      c.lat = info.latitude; c.lon = info.longitude; c.fromDwarf = true;
      c.siteName = info.site || c.deviceName;
    }
    const spot = ((info && info.spots) || []).find(s => _dwarfSpotKey(s) === spotKey);
    if (spot) { c.horizon = spot.horizon; c.spotName = spot.name; }
    c.busy = ((assigned[uid] && assigned[uid].tasks) || []).concat(sentTasks[uid] || []);
    c.exposures = dev.exposures || null;
    return c;
  }

  function givenTo(p) {
    // Where this target is already planned: [{name (Dwarf), start, end, source}]
    const t = baseTasks[p.id], out = [];
    Object.keys(assigned).forEach(uid => (assigned[uid].tasks || []).forEach(task => {
      if (_dwarfSameTarget(task, t)) out.push({ name: assigned[uid].name, start: task.start, end: task.end, source: task.source });
    }));
    return out;
  }

  function tagsFor(planId) {
    const p = valid.find(x => x.id === planId);
    if (!p) return '';
    if (sentTo[planId]) return '<div style="font-size:11px;color:var(--teal,#4fd8c8)">→ sent to ' + escapeHtml(sentTo[planId]) + '</div>';
    return givenTo(p).map(g => '<div style="font-size:11px;color:#e0a050">already on ' + escapeHtml(g.name) + ' ' +
      _dwarfHhmm(g.start) + '–' + _dwarfHhmm(g.end) + (g.source === 'pending' ? ' (waiting to sync)' : '') + '</div>').join('');
  }

  function shareMembers() {
    // The Dwarfs taking part, each with its spot: ticked in the list,
    // with a location (needed to know what they see).
    const off = _dwarfShareOff();
    return devices.filter(d => !d.virtual && off.indexOf(d.dwarfUid) < 0)
      .filter(d => spotsByUid[d.dwarfUid] && spotsByUid[d.dwarfUid].latitude != null)
      .map(d => ({ uid: d.dwarfUid, model: d.model, exposures: d.exposures, ctx: ctxFor(d.dwarfUid, _dwarfSpotOf(d.dwarfUid, spotsByUid[d.dwarfUid])) }));
  }

  function rebuildShare() {
    // Share mode: the ticked targets go each to one Dwarf (_dwarfShare),
    // one schedule per Dwarf.
    const members = shareMembers();
    ctx = members.length ? members[0].ctx : currentCtx();
    const neverAll = p => !members.length || members.every(m => !_dwarfCanTake(m, _dwarfTaskFromPlan(p, m.ctx)));
    valid.forEach(p => {
      if (touched.has(p.id)) return;
      const off = !!sentTo[p.id] || givenTo(p).length > 0 || neverAll(p);
      if (off && selectedIds.has(p.id)) { selectedIds.delete(p.id); autoOff.add(p.id); }
      else if (!off && autoOff.has(p.id)) { selectedIds.add(p.id); autoOff.delete(p.id); }
    });
    const chosen = valid.filter(p => selectedIds.has(p.id));
    const result = _dwarfShare(chosen, members);
    const label = m => (devices.find(d => d.dwarfUid === m.uid) || {}).name + (m.ctx.spotName ? ' / ' + m.ctx.spotName : '');
    shared = members.map(m => ({ uid: m.uid, ctx: m.ctx, label: label(m),
                                 sched: _dwarfBuild(result.byUid[m.uid] || [], meta, m.ctx).sched }))
      .filter(x => x.sched.shooting_tasks.length);
    json = JSON.stringify(shared.map(x => ({ dwarfUid: x.uid, schedule: x.sched })), null, 2);
    // sched: the first one, for the buttons' "nothing selected" checks
    sched = shared.length ? shared[0].sched : _dwarfBuild([], meta, ctx).sched;
    stalenessWarning = null;
    shared.forEach(x => { stalenessWarning = stalenessWarning || _dwarfStalenessWarning(x.sched); });

    const rows = [];
    shared.forEach(x => x.sched.shooting_tasks.forEach(t => rows.push({ t: t, on: true, placed: true, tags: tagsFor(t.planId), dwarf: x.label, ctx: x.ctx })));
    rows.sort((a, b) => a.t.startTime - b.t.startTime);
    result.unassigned.forEach(u => {
      const t = _dwarfTaskFromPlan(u.plan, ctx);
      rows.push({ t: t, on: true, placed: false, tags: tagsFor(t.planId), dwarf: null, vis: '—',
                  why: u.exposure ? 'no Dwarf has its ' + escapeHtml(String(t.shutterName)) + 's exposure'
                     : u.never ? 'masked from every spot' : (_dwarfWindowOver(t) ? 'window already over' : 'no free time on any Dwarf') });
    });
    valid.filter(p => !selectedIds.has(p.id)).forEach(p => {
      const t = _dwarfTaskFromPlan(p, ctx);
      if (t.ra != null && t.dec != null) rows.push({ t: t, on: false, placed: false, tags: tagsFor(t.planId), dwarf: null, vis: '—' });
    });

    const n = shared.reduce((sum, x) => sum + x.sched.shooting_tasks.length, 0);
    const note = (text, color) => '<div style="font-size:12px;color:' + (color || 'var(--text2,#7a9bc5)') + ';margin-bottom:8px">' + text + '</div>';
    let info = '';
    if (!members.length) {
      info += note('⚠ No Dwarf to share with: tick at least one Dwarf above (a Dwarf needs a location in astro_dwarf_session\'s settings).', '#ffb08a');
    } else {
      info += note('Each target goes to the Dwarf that sees it from its spot, in its visibility window, around the tasks already on each Dwarf — so that the most targets are shot. ' +
        shared.map(x => escapeHtml(x.label) + ': ' + x.sched.shooting_tasks.length + ' target(s), ' +
          _dwarfHhmm(x.sched.startTime) + '–' + _dwarfHhmm(x.sched.endTime)).join(' · '));
    }
    if (result.unassigned.length) {
      info += note('⚠ ' + result.unassigned.length + ' ticked target(s) cannot be placed on any Dwarf — they are not sent.', '#ffb08a');
    }
    dynamicRegion.innerHTML =
      '<div style="font-size:12px;color:var(--text2,#7a9bc5);margin-bottom:10px">' +
        (n || 'No') + ' target(s) shared between ' + shared.length + ' Dwarf(s). Untick a target to leave it out, ' +
        'untick a Dwarf above to keep it out of the sharing; "Send" sends one schedule to each Dwarf.</div>' +
      info +
      (stalenessWarning ? '<div style="background:rgba(180,60,30,.18);border:1px solid rgba(220,100,60,.5);border-radius:6px;padding:8px 10px;margin-bottom:12px;font-size:12px;color:#ffb08a">' + escapeHtml(stalenessWarning) + '</div>' : '') +
      (rows.length ? _dwarfSummaryHtml(rows, ctx) : '');
  }

  function rebuild() {
    if (isShare()) { rebuildShare(); return; }
    shared = null;
    ctx = currentCtx();
    const tasksNow = {};
    valid.forEach(p => { tasksNow[p.id] = _dwarfTaskFromPlan(p, ctx); });

    // Auto ticks: masked all night from this spot, or already given.
    valid.forEach(p => {
      if (touched.has(p.id)) return;
      const off = !!sentTo[p.id] || givenTo(p).length > 0 || tasksNow[p.id]._never ||
        !_dwarfExposureOk(ctx.exposures, tasksNow[p.id]);
      if (off && selectedIds.has(p.id)) { selectedIds.delete(p.id); autoOff.add(p.id); }
      else if (!off && autoOff.has(p.id)) { selectedIds.add(p.id); autoOff.delete(p.id); }
    });

    const chosen = valid.filter(p => selectedIds.has(p.id));
    const built = _dwarfBuild(chosen, meta, ctx);   // each task carries its planId
    sched = built.sched;
    json = JSON.stringify(sched, null, 2);
    stalenessWarning = sched.shooting_tasks.length ? _dwarfStalenessWarning(sched) : null;

    const tags = tagsFor;
    const rows = sched.shooting_tasks.map(t => ({ t: { ...t, _never: tasksNow[t.planId] && tasksNow[t.planId]._never }, on: true, placed: true, tags: tags(t.planId) }))
      .concat(built.unplaced.map(t => ({ t: tasksNow[t.planId] || t, on: true, placed: false, tags: tags(t.planId),
                                         why: _dwarfWindowOver(tasksNow[t.planId] || t) ? 'window already over' : 'no free time' })))
      .concat(valid.filter(p => !selectedIds.has(p.id)).map(p => tasksNow[p.id])
        .filter(t => t.ra != null && t.dec != null)
        .map(t => ({ t: t, on: false, placed: false, tags: tags(t.planId) })));

    const n = sched.shooting_tasks.length;
    const note = (text, color) => '<div style="font-size:12px;color:' + (color || 'var(--text2,#7a9bc5)') + ';margin-bottom:8px">' + text + '</div>';
    let info = '';
    if (ctx.virtual) {
      info += note('The Dwarf is chosen when sending: no spot, and the time already taken on it is not known here.');
    } else if (ctx.uid && ctx.fromDwarf) {
      info += note('Computed for ' + escapeHtml(ctx.deviceName) + ' at ' + escapeHtml(ctx.siteName) +
        (ctx.spotName ? ', spot ' + escapeHtml(ctx.spotName) + ' (its horizon and 20° minimum).' : ' (20° minimum, no horizon).'));
      const cs = ctx.catalogSite;
      if (cs && typeof cs.lat === 'number') {
        const km = _dwarfKm(ctx.lat, ctx.lon, cs.lat, cs.lon || 0);
        if (km > 2) info += note('⚠ The catalog\'s active site (' + escapeHtml(cs.name || '?') + ') is ' + Math.round(km) +
          ' km from this Dwarf: the times below are for the Dwarf\'s site.', '#ffb08a');
      }
    } else if (ctx.uid) {
      info += note('⚠ ' + escapeHtml(ctx.deviceName) + ' has no location in astro_dwarf_session\'s settings: computed for the catalog\'s site, no spot.', '#ffb08a');
    }
    const upcoming = ctx.busy.filter(b => b.end > Date.now()).sort((a, b) => a.start - b.start);
    if (upcoming.length) {
      info += note('Already on this Dwarf: ' + upcoming.slice(0, 6).map(b => escapeHtml(b.name) + ' ' + _dwarfHhmm(b.start) + '–' + _dwarfHhmm(b.end)).join(', ') +
        (upcoming.length > 6 ? '…' : '') + ' — the new slots go around them, without overlap.');
    }
    const noExposure = valid.filter(p => !_dwarfExposureOk(ctx.exposures, tasksNow[p.id]));
    if (noExposure.length) {
      info += note('⚠ This Dwarf has no ' + noExposure.map(p => escapeHtml(String(tasksNow[p.id].shutterName)) + 's').filter((v, i, a) => a.indexOf(v) === i).join(' / ') +
        ' exposure: ' + noExposure.map(p => escapeHtml(tasksNow[p.id].name)).join(', ') + ' left out (the Dwarf would refuse the whole schedule).', '#ffb08a');
    }
    if (built.unplaced.length) {
      info += note('⚠ ' + built.unplaced.length + ' ticked target(s) find no free time in their visibility window on this Dwarf — they are not sent.', '#ffb08a');
    }
    dynamicRegion.innerHTML =
      '<div style="font-size:12px;color:var(--text2,#7a9bc5);margin-bottom:10px">' +
        (n || 'No') + ' target(s) selected, ' + escapeHtml(sched.scheduleName) + '. This builds a native ' +
        'shooting-schedule payload (CMD_SYNC_SHOOTING_SCHEDULE) — see the caveats in the console/source ' +
        'before trusting it unattended. Untick any target below to leave it out — the rest re-flow to fill its slot; tick it again to put it back. ' +
        'After sending, pick the next Dwarf for the remaining targets.</div>' +
      info +
      (stalenessWarning ? '<div style="background:rgba(180,60,30,.18);border:1px solid rgba(220,100,60,.5);border-radius:6px;padding:8px 10px;margin-bottom:12px;font-size:12px;color:#ffb08a">' + escapeHtml(stalenessWarning) + '</div>' : '') +
      (n ? '' : '<div style="font-size:12px;color:var(--text3,#4a6a95);padding:8px 0">Nothing to send — tick at least one target below.</div>') +
      (rows.length ? _dwarfSummaryHtml(rows, ctx) : '');
  }

  // Event delegation on the dynamic region: rows are replaced wholesale on
  // every rebuild(), so a single listener here survives that instead of
  // needing to be re-attached per checkbox each time.
  dynamicRegion.addEventListener('change', e => {
    if (!e.target.matches('.dwarf-task-checkbox')) return;
    const id = e.target.getAttribute('data-plan-id');
    touched.add(id); autoOff.delete(id);
    if (e.target.checked) selectedIds.add(id); else selectedIds.delete(id);
    rebuild();
  });

  rebuild();
  document.getElementById('dwarf-btn-close').addEventListener('click', () => ov.remove());
  ov.addEventListener('click', e => { if (e.target === ov) ov.remove(); });
  document.getElementById('dwarf-btn-copy').addEventListener('click', () => {
    if (!sched.shooting_tasks.length) { _dwarfToast('Nothing selected — tick at least one target.'); return; }
    navigator.clipboard.writeText(json).then(() => _dwarfToast('Schedule JSON copied.'),
      () => _dwarfToast('Copy failed — select the text manually.'));
  });
  document.getElementById('dwarf-btn-dl').addEventListener('click', () => {
    if (!sched.shooting_tasks.length) { _dwarfToast('Nothing selected — tick at least one target.'); return; }
    const blob = new Blob([json], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'dwarf-schedule-' + new Date().toISOString().slice(0, 10) + '.json';
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  });

  // Devices, their spots and what they already have to do, from
  // astro_dwarf_session's own REST API (components/api_routes.py: GET
  // /api/dwarfs, /api/spots, /api/assigned). Run astro_dwarf_session
  // with a fixed --port so this URL stays stable across restarts; the
  // default NiceGUI port is otherwise randomized.
  const keepBox = document.getElementById('dwarf-keep-in-catalog');
  keepBox.addEventListener('change', () => _dwarfSetKeepInCatalog(keepBox.checked));
  const apiBase = () => document.getElementById('dwarf-bridge-url').value.trim().replace(/\/api\/schedule\/?$/, '');

  const fillSpots = () => {
    const uid = select.value;
    const dev = devices.find(d => d.dwarfUid === uid);
    const info = spotsByUid[uid];
    if (!dev || dev.virtual || !info || info.latitude == null) { spotRow.style.display = 'none'; spotSelect.innerHTML = ''; return; }
    // (the share mode has no single Dwarf: dev is undefined there)
    const spots = info.spots || [];
    const several = new Set(spots.map(s => s.site)).size > 1;
    spotSelect.innerHTML = spots.map(s => '<option value="' + escapeHtml(_dwarfSpotKey(s)) + '">' +
        escapeHtml(several ? s.site + ' - ' + s.name : s.name) + '</option>').join('') +
      '<option value="">' + (spots.length ? 'No horizon (20° minimum)' : 'No spot on this Dwarf\'s site (Sites page) — 20° minimum') + '</option>';
    spotSelect.value = _dwarfSpotOf(uid, info);
    spotRow.style.display = '';
  };

  const fillShare = () => {
    // Share mode: every Dwarf, ticked when it takes part, with its spot.
    if (!isShare()) { shareRow.style.display = 'none'; shareRow.innerHTML = ''; return; }
    const off = _dwarfShareOff();
    shareRow.innerHTML = '<div style="font-size:11px;color:var(--text3,#4a6a95);margin-bottom:4px">Dwarfs taking part, each with its spot:</div>' +
      devices.filter(d => !d.virtual).map(d => {
        const info = spotsByUid[d.dwarfUid];
        const located = info && info.latitude != null;
        const spots = (located && info.spots) || [];
        const chosen = located ? _dwarfSpotOf(d.dwarfUid, info) : '';
        const options = spots.map(sp => '<option value="' + escapeHtml(_dwarfSpotKey(sp)) + '"' + (_dwarfSpotKey(sp) === chosen ? ' selected' : '') + '>' +
            escapeHtml(sp.site + ' - ' + sp.name) + '</option>').join('') +
          '<option value=""' + (chosen === '' ? ' selected' : '') + '>No horizon (20° minimum)</option>';
        return '<div style="display:flex;gap:8px;align-items:center;margin:3px 0;font-size:12px">' +
          '<label style="flex:0 0 44%;display:flex;gap:6px;align-items:center;cursor:pointer">' +
            '<input type="checkbox" class="dwarf-share-on" data-uid="' + escapeHtml(d.dwarfUid) + '"' +
              (located && off.indexOf(d.dwarfUid) < 0 ? ' checked' : '') + (located ? '' : ' disabled') + '>' +
            escapeHtml(d.name) + ' <span style="color:var(--text3,#4a6a95)">' + escapeHtml(d.model || '') + '</span></label>' +
          (located
            ? '<select class="dwarf-share-spot" data-uid="' + escapeHtml(d.dwarfUid) + '" style="' + selectCss.replace('margin:4px 0 10px', 'margin:0') + '">' + options + '</select>'
            : '<span style="color:#ffb08a">no location in its settings — left out</span>') +
        '</div>';
      }).join('');
    shareRow.style.display = '';
  };
  shareRow.addEventListener('change', e => {
    const uid = e.target.getAttribute('data-uid');
    if (!uid) return;
    if (e.target.matches('.dwarf-share-on')) {
      const off = _dwarfShareOff().filter(u => u !== uid);
      if (!e.target.checked) off.push(uid);
      _dwarfSetShareOff(off);
    } else if (e.target.matches('.dwarf-share-spot')) {
      _dwarfSetSpotChoice(uid, e.target.value);
    }
    rebuild();
  });

  const loadSpots = uid => spotsByUid[uid] ? Promise.resolve() :
    fetch(apiBase() + '/api/spots?dwarfUid=' + encodeURIComponent(uid))
      .then(res => res.ok ? res.json() : null)
      .then(data => { spotsByUid[uid] = data || { latitude: null, spots: [] }; })
      .catch(() => { spotsByUid[uid] = { latitude: null, spots: [] }; });

  const onDeviceChange = () => {
    const uid = select.value;
    try { if (uid) localStorage.setItem(DWARF_LAST_UID_KEY, uid); } catch (e) {}
    // Another Dwarf: the targets not given yet are ticked again for it
    // (those unticked by hand were left out of the previous Dwarf's
    // batch); rebuild() unticks the ones given or masked from its spot.
    touched.clear();
    autoOff.clear();
    valid.forEach(p => selectedIds.add(p.id));
    if (uid === _DWARF_SHARE) {
      fillSpots(); fillShare(); rebuild();
      Promise.all(devices.filter(d => !d.virtual).map(d => loadSpots(d.dwarfUid)))
        .then(() => { if (isShare()) { fillShare(); rebuild(); } });
      return;
    }
    fillShare();
    const dev = devices.find(d => d.dwarfUid === uid);
    if (!dev || dev.virtual || spotsByUid[uid]) { fillSpots(); rebuild(); return; }
    loadSpots(uid).then(() => { if (select.value === uid) { fillSpots(); rebuild(); } });
  };

  const loadAssigned = () => fetch(apiBase() + '/api/assigned')
    .then(res => res.ok ? res.json() : null)
    .then(data => {
      assigned = {};
      ((data && data.devices) || []).forEach(d => { assigned[d.dwarfUid] = { name: d.name, tasks: d.tasks || [] }; });
      // what the Dwarfs now report replaces this panel's own record
      Object.keys(sentTasks).forEach(uid => {
        const known = (assigned[uid] && assigned[uid].tasks) || [];
        sentTasks[uid] = sentTasks[uid].filter(s => !known.some(k => k.start === s.start && k.end === s.end));
      });
      rebuild();
    })
    .catch(() => {});

  const loadDevices = () => {
    fetch(apiBase() + '/api/dwarfs')
      .then(res => res.json())
      .then(data => {
        devices = (data && data.devices) || [];
        if (!devices.length) {
          select.innerHTML = '<option value="">No known Dwarf (check devices.json on the bridge)</option>';
          rebuild();
          return;
        }
        select.innerHTML = devices.map(d =>
          '<option value="' + escapeHtml(d.dwarfUid) + '">' + escapeHtml(d.name) +
          (d.connected ? (d.busy ? ' — connected (busy)' : ' — connected') : ' — offline') +
          (d.hasPending ? ' (pending schedule queued)' : '') + '</option>'
        ).join('') +
          (devices.filter(d => !d.virtual).length >= 2
            ? '<option value="' + _DWARF_SHARE + '">⚙ All Dwarfs — share the targets automatically</option>' : '');
        let last = null;
        try { last = localStorage.getItem(DWARF_LAST_UID_KEY); } catch (e) {}
        if (last && (devices.some(d => d.dwarfUid === last) ||
                     (last === _DWARF_SHARE && select.querySelector('option[value="' + _DWARF_SHARE + '"]')))) select.value = last;
        onDeviceChange();
        loadAssigned();
      })
      .catch(() => {
        select.innerHTML = '<option value="">Bridge unreachable — devices unknown</option>';
      });
  };
  loadDevices();
  select.addEventListener('change', onDeviceChange);
  spotSelect.addEventListener('change', () => { _dwarfSetSpotChoice(select.value, spotSelect.value); rebuild(); });
  document.getElementById('dwarf-bridge-url').addEventListener('change', loadDevices);

  function postSchedule(url, dwarfUid, schedule) {
    // POST one schedule; resolves with the bridge's answer, rejects with
    // DEVICE_SYNC_FAILED:<reason>, OVERLAP:<reason> or a network error.
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dwarfUid: dwarfUid, schedule: schedule, saveToCatalog: keepBox.checked }),
    })
      .then(res => {
        // BUG FIX (Sep 2026, user-reported: "bizarre le Dwarf est bien
        // connecté"): status 502 specifically is api_routes.py's OWN
        // deliberate choice for "the bridge WAS reached fine, but the
        // device itself rejected perform_sync_shooting_schedule" - not
        // a real connectivity failure. A genuine network failure never
        // reaches this .then() at all (it throws before res exists,
        // landing straight in .catch() with a different err.message
        // like "Failed to fetch"), so 502 here is unambiguous - read
        // its JSON body (now includes the real DwarfErrorCode name,
        // e.g. "CODE_SHOOTING_SCHEDULE_TIME_CONFLICT", per user request
        // Sep 2026: "ce message m'intéresse plus que... check the log")
        // rather than just tagging it generically.
        if (res.status === 502) {
          return res.json().catch(() => ({})).then(body => { throw new Error('DEVICE_SYNC_FAILED:' + (body.reason || '')); });
        }
        // 409: a slot overlaps a task already on the device (its schedule
        // changed since this panel read it) - read it again.
        if (res.status === 409) {
          return res.json().catch(() => ({})).then(body => { throw new Error('OVERLAP:' + (body.reason || '')); });
        }
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json().catch(() => ({}));
      });
  }

  function sentMessage(label, sent, data) {
    const added = (data && Array.isArray(data.catalogAdded)) ? data.catalogAdded : [];
    const addedNote = added.length ? ' Added to the catalog: ' + added.join(', ') + '.' : '';
    const mergedNote = (data && data.merged) ? ' Added to the schedule already waiting for it.' : '';
    if (data && data.mode === 'deferred') {
      const at = data.syncAt ? new Date(data.syncAt).toLocaleString() : '?';
      return 'Saved for ' + label + ' — the Dwarf only accepts a schedule within 12h of its start, so it will be synced automatically from ' + at + ' (app running, Dwarf connected).' + mergedNote + addedNote;
    }
    if (data && data.mode === 'pending') return label + ' is offline — schedule queued, will be offered on next connect.' + mergedNote + addedNote;
    if (data && data.mode === 'busy_pending') return label + ' is busy (manual/scheduled session running) — schedule queued, offered once it frees up.' + mergedNote + addedNote;
    return 'Sent “' + sent.scheduleName + '” (' + sent.shooting_tasks.length + ' target(s)) to ' + label + '.' + addedNote;
  }

  function errorMessage(err, label) {
    const who = label ? label + ': ' : '';
    if (err.message.startsWith('DEVICE_SYNC_FAILED')) {
      const reason = err.message.split(':')[1];
      return who + (reason
        ? 'Device rejected the schedule: ' + reason
        : 'Sent to the bridge, but the device rejected the schedule — check the astro_dwarf_session log for the error code.');
    }
    if (err.message.startsWith('OVERLAP')) {
      return who + 'Refused: ' + (err.message.slice(8) || 'overlaps a task already on the Dwarf') + ' — slots recomputed, check them and send again.';
    }
    return who + 'Bridge unreachable (' + err.message + ') — is astro_dwarf_session running?';
  }

  function markSent(uid, sent, who) {
    // These targets are now given: flagged, unticked, and their slots
    // taken on that Dwarf for the next batch.
    sentTasks[uid] = (sentTasks[uid] || []).concat(sent.shooting_tasks.map(t =>
      ({ name: t.name, ra: t.ra, dec: t.dec, start: t.startTime, end: t.endTime, source: 'sent' })));
    sent.shooting_tasks.forEach(t => { sentTo[t.planId] = who; touched.delete(t.planId); });
  }

  document.getElementById('dwarf-btn-send').addEventListener('click', () => {
    // BUG FIX (Sep 2026, field-confirmed): this used to send whatever
    // `sched` last happened to be (built by rebuild(), only re-run on a
    // checkbox toggle) - clicking Send twice without touching a
    // checkbox in between resent the exact SAME scheduleId/task ids
    // both times. A real device test showed the SECOND identical send
    // (right after the schedule had already been synced once, then
    // deleted via astro_dwarf_session's own UI) came back WS_PARSE_
    // PROTOBUF_ERROR (-1) - a random UUID landing on the exact same
    // value twice by chance is essentially impossible, so this was the
    // cause, not a coincidence. rebuild() here guarantees a fresh id
    // on every actual send, independent of whether a checkbox changed.
    rebuild();
    if (!sched.shooting_tasks.length) { _dwarfToast('Nothing selected — tick at least one target.'); return; }
    if (stalenessWarning) {
      _dwarfToast('Refused to send a stale schedule — reload the page first (see the warning above).');
      return;
    }
    const url = document.getElementById('dwarf-bridge-url').value.trim();
    _dwarfSetBridgeUrl(url);

    if (shared) {
      // Share mode: one schedule per Dwarf, one after the other.
      const batches = shared.slice(), lines = [];
      batches.reduce((chain, x) => chain.then(() => postSchedule(url, x.uid, x.sched)
        .then(data => { lines.push(sentMessage(x.label, x.sched, data)); markSent((data && data.dwarfUid) || x.uid, x.sched, x.label); })
        .catch(err => { lines.push(errorMessage(err, x.label)); })), Promise.resolve())
        .then(() => { _dwarfToast(lines.join(' ')); rebuild(); loadAssigned(); });
      return;
    }

    const dwarfUid = select.value;
    const sent = sched, sentCtx = ctx;
    postSchedule(url, dwarfUid, sent)
      .then(data => {
        const label = dwarfUid && select.selectedOptions[0] ? select.selectedOptions[0].textContent : url;
        _dwarfToast(sentMessage(label, sent, data));
        markSent((data && data.dwarfUid) || dwarfUid, sent,
                 (sentCtx.deviceName || label) + (sentCtx.spotName ? ' / ' + sentCtx.spotName : ''));
        rebuild();
        loadAssigned();
      })
      .catch(err => {
        _dwarfToast(errorMessage(err, ''));
        if (err.message.startsWith('OVERLAP')) loadAssigned();
      });
  });
}
