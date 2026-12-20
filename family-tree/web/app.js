/* Родинне дерево — пілот. Без зовнішніх бібліотек. */
"use strict";

const CARD_W = 172, CARD_H = 60, GAP = 26, SPOUSE_GAP = 14, ROW_H = 150;
const SVGNS = "http://www.w3.org/2000/svg";

let DATA = null;          // увесь family.json
let P = {};               // люди
let F = [];               // сім'ї
let IDX = {};             // індекси зв'язків
let POS = {};             // id -> {x, y}
let selected = null;
let view = { x: 0, y: 0, k: 1 };
let saveTimer = null;

const $ = (id) => document.getElementById(id);

/* ---------- утиліти ---------- */
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "style") e.setAttribute("style", v);
    else if (k === "value") e.value = v;
    else if (k in e && typeof v !== "string") e[k] = v;
    else e.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    e.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return e;
}
function sv(tag, attrs) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) e.setAttribute(k, v);
  return e;
}
function photoUrl(file) {
  return "/photos/" + file.split("/").map(encodeURIComponent).join("/");
}
function year(ev) {
  if (!ev || !ev.date) return "";
  const m = ev.date.match(/(\d{4})/);
  return m ? m[1] : "";
}
function fullName(p) {
  const n = [p.given, p.surname].filter(Boolean).join(" ").trim();
  return n || p.latin || "Без імені";
}
function years(p) {
  const b = year(p.birth), d = year(p.death);
  if (p.living) return b ? b + " –" : "";
  if (b || d) return (b || "?") + " – " + (d || "?");
  return "†";
}
function initials(p) {
  return ((p.given || "?")[0] + ((p.surname || "")[0] || "")).toUpperCase();
}
function mainPhoto(p) {
  const ph = p.dossier && p.dossier.photos;
  return ph && ph.length ? ph[0].file : null;
}
function isImage(file) { return /\.(jpe?g|png|gif|webp|bmp)$/i.test(file); }
function newId() { return "N" + Date.now().toString(36).toUpperCase() + Math.random().toString(36).slice(2, 5).toUpperCase(); }
function emptyPerson(sex) {
  return { id: newId(), given: "", surname: "", latin: "", sex: sex || "", living: true,
    birth: null, death: null, sources: {}, dossier: { notes: "", memories: [], photos: [], documents: [], sections: [] } };
}

/* ---------- індекси ---------- */
function buildIndex() {
  IDX = {};
  for (const id in P) IDX[id] = { asChild: [], asPartner: [] };
  F.forEach((f) => {
    f.partners.forEach((id) => IDX[id] && IDX[id].asPartner.push(f));
    f.children.forEach((id) => IDX[id] && IDX[id].asChild.push(f));
  });
}
function parentsOf(id) { return [...new Set(IDX[id].asChild.flatMap((f) => f.partners))]; }
function spousesOf(id) { return [...new Set(IDX[id].asPartner.flatMap((f) => f.partners.filter((x) => x !== id)))]; }
function childrenOf(id) { return [...new Set(IDX[id].asPartner.flatMap((f) => f.children))]; }
function siblingsOf(id) { return [...new Set(IDX[id].asChild.flatMap((f) => f.children.filter((x) => x !== id)))]; }

/* ---------- автоматичне розкладання ---------- */
function layout() {
  const ids = Object.keys(P);
  const gen = {};
  const order = [];
  const start = P[DATA.root] ? DATA.root : ids[0];
  const visit = (s) => {
    gen[s] = gen[s] ?? 0;
    const q = [s];
    while (q.length) {
      const id = q.shift();
      order.push(id);
      const g = gen[id];
      const push = (o, gg) => { if (gen[o] === undefined) { gen[o] = gg; q.push(o); } };
      IDX[id].asPartner.forEach((f) => { f.partners.forEach((o) => push(o, g)); f.children.forEach((o) => push(o, g + 1)); });
      IDX[id].asChild.forEach((f) => { f.partners.forEach((o) => push(o, g - 1)); f.children.forEach((o) => push(o, g)); });
    }
  };
  if (start) visit(start);
  // окремі «острівці» — нижче основного дерева
  for (const id of ids) if (gen[id] === undefined) {
    const maxG = Math.max(0, ...Object.values(gen));
    gen[id] = maxG + 2; visit(id);
  }

  // рядки та подружні кластери
  const rows = {};
  order.forEach((id) => (rows[gen[id]] = rows[gen[id]] || []).push(id));
  const parent = {};
  const find = (a) => (parent[a] === a ? a : (parent[a] = find(parent[a])));
  ids.forEach((id) => (parent[id] = id));
  F.forEach((f) => {
    const ps = f.partners.filter((x) => gen[x] !== undefined);
    for (let i = 1; i < ps.length; i++) if (gen[ps[i]] === gen[ps[0]]) parent[find(ps[i])] = find(ps[0]);
  });
  const gens = Object.keys(rows).map(Number).sort((a, b) => a - b);
  let clusters = {}; // gen -> [[ids]]
  gens.forEach((g) => {
    const m = new Map();
    rows[g].forEach((id) => { const r = find(id); if (!m.has(r)) m.set(r, []); m.get(r).push(id); });
    clusters[g] = [...m.values()].map(orderCouple);
  });

  // початкові координати
  const X = {};
  const width = (c) => c.length * CARD_W + (c.length - 1) * SPOUSE_GAP;
  const place = (g) => {
    let x = 0;
    clusters[g].forEach((c) => { c.forEach((id, i) => (X[id] = x + i * (CARD_W + SPOUSE_GAP))); x += width(c) + GAP; });
  };
  gens.forEach(place);
  const cx = (id) => X[id] + CARD_W / 2;
  const center = (c) => (X[c[0]] + X[c[c.length - 1]] + CARD_W) / 2;
  const nb = (c, dir) => { // сусіди кластера: dir=-1 батьки, +1 діти
    const out = [];
    c.forEach((id) => {
      if (dir < 0) parentsOf(id).forEach((p) => gen[p] === gen[id] - 1 && out.push(p));
      else childrenOf(id).forEach((ch) => gen[ch] === gen[id] + 1 && out.push(ch));
    });
    return out;
  };

  // впорядкування (баріцентри) + вирівнювання
  for (let it = 0; it < 14; it++) {
    const seq = it % 2 === 0 ? gens : [...gens].reverse();
    const dir = it % 2 === 0 ? -1 : 1;
    seq.forEach((g) => {
      const cs = clusters[g];
      const want = cs.map((c) => {
        const n = nb(c, dir).length ? nb(c, dir) : nb(c, -dir);
        return n.length ? n.reduce((s, id) => s + cx(id), 0) / n.length : center(c);
      });
      const idx = cs.map((_, i) => i).sort((a, b) => want[a] - want[b] || a - b);
      clusters[g] = idx.map((i) => cs[i]);
      const w = idx.map((i) => want[i]);
      // розміщуємо з мінімальними відступами: прохід уперед і назад, потім середнє
      const cl = clusters[g];
      const fw = [], bw = [];
      let edge = -Infinity;
      cl.forEach((c, i) => { const l = Math.max(w[i] - width(c) / 2, edge); fw.push(l); edge = l + width(c) + GAP; });
      edge = Infinity;
      for (let i = cl.length - 1; i >= 0; i--) { const l = Math.min(w[i] - width(cl[i]) / 2, edge - width(cl[i])); bw[i] = l; edge = l - GAP; }
      let prev = -Infinity;
      cl.forEach((c, i) => {
        let l = Math.max((fw[i] + bw[i]) / 2, prev);
        c.forEach((id, j) => (X[id] = l + j * (CARD_W + SPOUSE_GAP)));
        prev = l + width(c) + GAP;
      });
    });
  }
  const minX = Math.min(...Object.values(X));
  const minG = Math.min(...gens);
  POS = {};
  for (const id of ids) {
    const auto = { x: X[id] - minX, y: (gen[id] - minG) * ROW_H };
    POS[id] = P[id].pos ? { x: P[id].pos.x, y: P[id].pos.y } : auto;
  }
}
function orderCouple(c) {
  if (c.length < 2) return c;
  // ланцюжок: людина з кількома шлюбами — посередині
  const deg = (id) => spousesOf(id).filter((s) => c.includes(s)).length;
  const startId = c.find((id) => deg(id) === 1) || c[0];
  const out = [startId];
  while (out.length < c.length) {
    const last = out[out.length - 1];
    const nx = spousesOf(last).find((s) => c.includes(s) && !out.includes(s)) || c.find((s) => !out.includes(s));
    out.push(nx);
  }
  if (out.length === 2 && P[out[0]].sex === "F" && P[out[1]].sex === "M") out.reverse();
  return out;
}

/* ---------- малювання ---------- */
function render() {
  const nodes = $("nodes"), edges = $("edges");
  nodes.textContent = ""; edges.textContent = "";
  const hl = new Set();
  if (selected && P[selected]) [selected, ...parentsOf(selected), ...childrenOf(selected), ...spousesOf(selected)].forEach((x) => hl.add(x));

  const busCount = {};
  F.forEach((f) => {
    const ps = f.partners.filter((id) => POS[id]);
    const ch = f.children.filter((id) => POS[id]);
    const famHl = selected && (f.partners.includes(selected) || f.children.includes(selected));
    if (ps.length === 2) {
      const [a, b] = ps.map((id) => POS[id]).sort((p, q) => p.x - q.x);
      if (Math.abs(a.y - b.y) < 1) {
        edges.append(sv("path", { class: "edge marriage" + (famHl ? " hl" : ""),
          d: `M${a.x + CARD_W} ${a.y + CARD_H / 2} H${b.x}` }));
      }
    }
    if (!ch.length || !ps.length) return;
    let ax, ay;
    const pp = ps.map((id) => POS[id]);
    if (pp.length === 2 && Math.abs(pp[0].y - pp[1].y) < 1) {
      const [a, b] = pp.sort((p, q) => p.x - q.x);
      ax = (a.x + CARD_W + b.x) / 2; ay = a.y + CARD_H / 2;
    } else { ax = pp[0].x + CARD_W / 2; ay = pp[0].y + CARD_H; }
    const top = Math.min(...ch.map((id) => POS[id].y));
    const bottom = Math.max(...pp.map((p) => p.y)) + CARD_H;
    const slot = busCount[top] = (busCount[top] || 0) + 1; // різні сім'ї — на різній висоті
    const busY = (top > bottom ? bottom + (top - bottom) / 2 : top - 20) + ((slot % 5) - 2) * 9;
    const xs = ch.map((id) => POS[id].x + CARD_W / 2);
    let d = `M${ax} ${ay} V${busY} M${Math.min(ax, ...xs)} ${busY} H${Math.max(ax, ...xs)}`;
    ch.forEach((id) => (d += ` M${POS[id].x + CARD_W / 2} ${busY} V${POS[id].y}`));
    edges.append(sv("path", { class: "edge" + (famHl ? " hl" : ""), d }));
  });

  for (const id in P) {
    const p = P[id], pos = POS[id];
    if (!pos) continue;
    const g = sv("g", { class: `node ${p.sex || ""}${id === selected ? " sel" : ""}${id === DATA.root ? " root" : ""}${hl.has(id) && id !== selected ? " hl" : ""}`,
      transform: `translate(${pos.x},${pos.y})`, "data-id": id });
    g.append(sv("rect", { class: "card", width: CARD_W, height: CARD_H, rx: 10 }));
    g.append(sv("rect", { class: "bar", x: 0, y: 8, width: 3, height: CARD_H - 16, rx: 1.5 }));
    const photo = mainPhoto(p);
    const ph = sv("g", { transform: "translate(7,6)" });
    if (photo && isImage(photo)) {
      ph.append(sv("rect", { class: "avatar", width: 48, height: 48, rx: 8 }));
      ph.append(sv("image", { href: photoUrl(photo), width: 48, height: 48, preserveAspectRatio: "xMidYMin slice", "clip-path": "url(#clip-photo)" }));
    } else {
      ph.append(sv("rect", { class: "avatar", width: 48, height: 48, rx: 8 }));
      const t = sv("text", { class: "ini", x: 24, y: 30 }); t.textContent = initials(p); ph.append(t);
    }
    g.append(ph);
    const t1 = sv("text", { class: "name", x: 62, y: 21 }); t1.textContent = clip(p.given || (p.surname ? "" : "Без імені"), 15);
    const t2 = sv("text", { class: "surname", x: 62, y: 37 }); t2.textContent = clip(p.surname || "", 16);
    const t3 = sv("text", { class: "years", x: 62, y: 52 }); t3.textContent = years(p);
    g.append(t1, t2, t3);
    const mem = (p.dossier.memories || []).length;
    if (mem) g.append(sv("circle", { class: "badge", cx: CARD_W - 9, cy: 9, r: 4 }));
    nodes.append(g);
  }
  applyView();
}
function clip(s, n) { return s.length > n ? s.slice(0, n - 1) + "…" : s; }

/* ---------- полотно: рух і масштаб ---------- */
function applyView() {
  $("viewport").setAttribute("transform", `translate(${view.x},${view.y}) scale(${view.k})`);
}
function stageSize() {
  const r = $("canvas").getBoundingClientRect();
  const w = r.width - ($("dossier").hidden ? 0 : 440);
  return { w, h: r.height };
}
function centerOn(id, k) {
  const p = POS[id]; if (!p) return;
  const s = stageSize();
  if (k) view.k = k;
  view.x = s.w / 2 - (p.x + CARD_W / 2) * view.k;
  view.y = s.h / 2 - (p.y + CARD_H / 2) * view.k;
  applyView();
}
function fitAll() {
  const xs = Object.values(POS); if (!xs.length) return;
  const minX = Math.min(...xs.map((p) => p.x)), maxX = Math.max(...xs.map((p) => p.x)) + CARD_W;
  const minY = Math.min(...xs.map((p) => p.y)), maxY = Math.max(...xs.map((p) => p.y)) + CARD_H;
  const s = stageSize();
  view.k = Math.min(1.2, Math.max(0.08, Math.min((s.w - 40) / (maxX - minX), (s.h - 40) / (maxY - minY))));
  view.x = (s.w - (maxX - minX) * view.k) / 2 - minX * view.k;
  view.y = (s.h - (maxY - minY) * view.k) / 2 - minY * view.k;
  applyView();
}
function zoomAt(f, sx, sy) {
  const k = Math.min(3, Math.max(0.06, view.k * f));
  const r = $("canvas").getBoundingClientRect();
  if (sx === undefined) { sx = r.width / 2; sy = r.height / 2; }
  view.x = sx - (sx - view.x) * (k / view.k);
  view.y = sy - (sy - view.y) * (k / view.k);
  view.k = k; applyView();
}
function setupCanvas() {
  const c = $("canvas");
  let drag = null;
  c.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = c.getBoundingClientRect();
    zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  c.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const node = e.target.closest(".node");
    drag = { sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, id: node ? node.dataset.id : null, moved: false };
    if (drag.id) { drag.px = POS[drag.id].x; drag.py = POS[drag.id].y; }
    c.setPointerCapture(e.pointerId);
  });
  c.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    if (drag.id) {
      POS[drag.id] = { x: drag.px + dx / view.k, y: drag.py + dy / view.k };
      render();
    } else {
      c.classList.add("panning");
      view.x = drag.vx + dx; view.y = drag.vy + dy; applyView();
    }
  });
  c.addEventListener("pointerup", () => {
    if (!drag) return;
    c.classList.remove("panning");
    if (drag.id && drag.moved) {
      const p = POS[drag.id];
      P[drag.id].pos = { x: Math.round(p.x), y: Math.round(p.y) };
      markDirty();
    } else if (drag.id) {
      openDossier(drag.id);
    } else if (!drag.moved) {
      selected = null; render();
    }
    drag = null;
  });
}

/* ---------- збереження ---------- */
function setStatus(t, err) { const s = $("status"); s.textContent = t; s.classList.toggle("err", !!err); }
function markDirty() {
  setStatus("Є зміни…");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 1000);
}
async function save() {
  clearTimeout(saveTimer); saveTimer = null;
  setStatus("Зберігаю…");
  try {
    const r = await fetch("/api/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(DATA) });
    const j = await r.json();
    if (!j.ok) throw new Error(j.error || "помилка");
    setStatus("Збережено о " + j.saved);
  } catch (e) {
    setStatus("Не збережено: " + e.message + " (сервер запущено?)", true);
  }
}
window.addEventListener("beforeunload", (e) => { if (saveTimer) { save(); e.preventDefault(); } });

/* ---------- зміни структури ---------- */
function relink() { buildIndex(); layout(); render(); }
function addParent(id) {
  let f = IDX[id].asChild.find((f) => f.partners.length < 2);
  const has = f ? f.partners.map((x) => P[x].sex) : [];
  const np = emptyPerson(has.includes("M") ? "F" : has.includes("F") ? "M" : "M");
  np.living = false;
  np.surname = np.sex === "M" ? (P[id].surname || "") : "";
  P[np.id] = np;
  if (f) f.partners.push(np.id);
  else if (IDX[id].asChild.length) IDX[id].asChild[0].partners.push(np.id);
  else F.push({ id: "F" + newId(), partners: [np.id], children: [id] });
  afterAdd(np.id);
}
function addSpouse(id) {
  const me = P[id];
  const np = emptyPerson(me.sex === "M" ? "F" : me.sex === "F" ? "M" : "");
  P[np.id] = np;
  const lone = IDX[id].asPartner.find((f) => f.partners.length === 1);
  if (lone) lone.partners.push(np.id);
  else F.push({ id: "F" + newId(), partners: [id, np.id], children: [] });
  afterAdd(np.id);
}
function addChild(id, famId) {
  const np = emptyPerson("");
  P[np.id] = np;
  let f = famId ? F.find((x) => x.id === famId) : IDX[id].asPartner[0];
  if (f) { f.children.push(np.id); const dad = f.partners.find((x) => P[x].sex === "M"); if (dad) np.surname = P[dad].surname || ""; }
  else { F.push({ id: "F" + newId(), partners: [id], children: [np.id] }); if (P[id].sex === "M") np.surname = P[id].surname || ""; }
  afterAdd(np.id);
}
function afterAdd(nid) {
  relink(); markDirty(); openDossier(nid); centerOn(nid);
  setTimeout(() => { const i = document.querySelector("#d-body input[data-k='given']"); if (i) i.focus(); }, 50);
}
function deletePerson(id) {
  if (id === DATA.root) return;
  if (!confirm("Видалити «" + fullName(P[id]) + "» з дерева? Резервна копія збережеться в папці backups.")) return;
  F.forEach((f) => { f.partners = f.partners.filter((x) => x !== id); f.children = f.children.filter((x) => x !== id); });
  DATA.families = F = F.filter((f) => f.partners.length && f.partners.length + f.children.length >= 2);
  delete P[id];
  closeDossier(); relink(); markDirty();
}

/* ---------- досьє ---------- */
let lbList = [], lbIdx = 0;
function openDossier(id) {
  selected = id;
  const p = P[id];
  $("dossier").hidden = false;
  fillHead(p);
  const body = $("d-body"); body.textContent = "";
  body.append(secMain(p), secFamily(p), secPhotos(p), secMemories(p), secNotes(p), ...secCustom(p), secDocs(p), secAddSection(p), secSource(p));
  render();
}
function fillHead(p) {
  $("d-name").textContent = fullName(p);
  $("d-years").textContent = [years(p), p.latin].filter(Boolean).join(" · ");
  const por = $("d-portrait"), ph = mainPhoto(p);
  por.textContent = "";
  por.style.backgroundImage = ph && isImage(ph) ? `url("${photoUrl(ph)}")` : "";
  if (!(ph && isImage(ph))) por.textContent = initials(p);
  por.onclick = () => ph && openLightbox(p, 0);
}
function closeDossier() { $("dossier").hidden = true; selected = null; render(); }
function sec(title, count, open, ...content) {
  return el("details", { class: "sec", open }, el("summary", {}, title, count !== null && count !== undefined ? el("span", { class: "cnt", text: "(" + count + ")" }) : null), ...content);
}
function field(p, label, get, set, type) {
  const val = get() ?? "";
  const inp = type === "select"
    ? el("select", {}, ...[["", "—"], ["M", "Чоловіча"], ["F", "Жіноча"]].map(([v, t]) => el("option", { value: v, text: t, selected: v === val })))
    : el("input", { value: val, type: type || "text" });
  if (label === "Ім'я") inp.dataset.k = "given";
  inp.addEventListener(type === "select" ? "change" : "input", () => { set(inp.value.trim()); fillHead(p); markDirty(); render(); });
  return [el("label", { text: label }), inp];
}
function evField(p, key, part) {
  return () => (p[key] ? p[key][part] : "");
}
function evSet(p, key, part) {
  return (v) => { p[key] = p[key] || { date: "", place: "" }; p[key][part] = v; if (!p[key].date && !p[key].place) p[key] = null; };
}
function secMain(p) {
  const living = el("input", { type: "checkbox", checked: !!p.living, style: "width:auto" });
  living.addEventListener("change", () => { p.living = living.checked; fillHead(p); markDirty(); render(); });
  return sec("Основне", null, true, el("div", { class: "grid2" },
    ...field(p, "Ім'я", () => p.given, (v) => (p.given = v)),
    ...field(p, "Прізвище", () => p.surname, (v) => (p.surname = v)),
    ...field(p, "Латиницею", () => p.latin, (v) => (p.latin = v)),
    ...field(p, "Стать", () => p.sex, (v) => (p.sex = v), "select"),
    el("label", { text: "Живий(а)" }), el("div", {}, living),
    ...field(p, "Народження", evField(p, "birth", "date"), evSet(p, "birth", "date")),
    ...field(p, "Місце", evField(p, "birth", "place"), evSet(p, "birth", "place")),
    ...field(p, "Смерть", evField(p, "death", "date"), evSet(p, "death", "date")),
    ...field(p, "Місце", evField(p, "death", "place"), evSet(p, "death", "place")),
  ), el("div", { class: "muted", style: "font-size:12px", text: "Дати: ДД.ММ.РРРР, ММ.РРРР або РРРР" }));
}
function chips(ids) {
  return el("div", { class: "chips" }, ...ids.map((id) => el("span", { class: "chip " + (P[id].sex || ""), text: fullName(P[id]) + (years(P[id]) ? " · " + years(P[id]) : ""),
    onclick: () => { openDossier(id); centerOn(id); } })));
}
function secFamily(p) {
  const id = p.id;
  const parts = [];
  const add = (label, ids) => { if (ids.length) parts.push(el("div", { class: "rel-label", text: label }), chips(ids)); };
  add("Батьки", parentsOf(id));
  add("Чоловік / дружина", spousesOf(id));
  add("Діти", childrenOf(id));
  add("Брати й сестри", siblingsOf(id));
  const btns = el("div", { class: "add-rel" },
    el("button", { text: "+ Батько / мати", onclick: () => addParent(id) }),
    el("button", { text: "+ Чоловік / дружина", onclick: () => addSpouse(id) }),
    ...(IDX[id].asPartner.length > 1
      ? IDX[id].asPartner.map((f) => el("button", { text: "+ Дитина (з " + (f.partners.filter((x) => x !== id).map((x) => P[x].given || "?").join("") || "—") + ")", onclick: () => addChild(id, f.id) }))
      : [el("button", { text: "+ Дитина", onclick: () => addChild(id) })]),
    id !== DATA.root ? el("button", { class: "danger", text: "Видалити людину", onclick: () => deletePerson(id) }) : null,
  );
  return sec("Родина", null, true, ...parts, btns);
}
function secPhotos(p) {
  const photos = p.dossier.photos;
  const grid = el("div", { class: "photos" }, ...photos.map((ph, i) => {
    const d = el("div", { class: "ph", title: ph.file, style: isImage(ph.file) ? `background-image:url("${photoUrl(ph.file)}")` : "" });
    d.addEventListener("click", () => openLightbox(p, i));
    if (i === 0) d.append(el("span", { class: "main", text: "головне" }));
    else d.append(el("button", { class: "x", text: "★", title: "Зробити головним", onclick: (e) => { e.stopPropagation(); photos.unshift(...photos.splice(i, 1)); markDirty(); openDossier(p.id); } }));
    d.append(el("button", { class: "x", style: "right:3px;left:auto;top:auto;bottom:3px", text: "✕", title: "Прибрати з досьє (файл лишається на диску)",
      onclick: (e) => { e.stopPropagation(); photos.splice(i, 1); markDirty(); openDossier(p.id); } }));
    return d;
  }));
  return sec("Фото", photos.length, photos.length > 0, grid, el("button", { text: "+ Додати фото чи документ", onclick: () => pickFiles(p) }));
}
function secMemories(p) {
  const mems = p.dossier.memories;
  const list = mems.map((m, i) => el("div", { class: "memory" },
    el("div", { class: "meta" }, el("span", { text: m.author || "Без автора" }), el("span", { text: m.date || "" }),
      el("button", { text: "✕", title: "Видалити спогад", onclick: () => { if (confirm("Видалити цей спогад?")) { mems.splice(i, 1); markDirty(); openDossier(p.id); } } })),
    el("div", { class: "text", text: m.text })));
  const author = el("input", { placeholder: "Хто згадує (напр. Володимир)", value: localStorage.getItem("ft_author") || "" });
  const text = el("textarea", { placeholder: "Що пам'ятаєш про цю людину…" });
  const addBtn = el("button", { class: "primary", text: "Додати спогад", onclick: () => {
    if (!text.value.trim()) return text.focus();
    localStorage.setItem("ft_author", author.value.trim());
    mems.push({ author: author.value.trim(), date: new Date().toLocaleDateString("uk-UA"), text: text.value.trim() });
    markDirty(); openDossier(p.id);
  } });
  return sec("Спогади", mems.length, true, ...list, el("div", { style: "display:grid;gap:6px;margin-top:8px" }, author, text, el("div", {}, addBtn)));
}
function secNotes(p) {
  const t = el("textarea", { value: p.dossier.notes || "", placeholder: "Нотатки дослідника: що перевірити, де шукати…" });
  t.addEventListener("input", () => { p.dossier.notes = t.value; markDirty(); });
  return sec("Нотатки", null, !!p.dossier.notes, t);
}
function secCustom(p) {
  const ss = p.dossier.sections = p.dossier.sections || [];
  return ss.map((s, i) => {
    const title = el("input", { value: s.title, style: "font-weight:600" });
    title.addEventListener("input", () => { s.title = title.value; markDirty(); });
    const t = el("textarea", { value: s.text || "" });
    t.addEventListener("input", () => { s.text = t.value; markDirty(); });
    const d = sec(s.title || "Розділ", null, true, el("div", { style: "display:grid;gap:6px;margin-top:6px" }, title, t));
    d.querySelector("summary").append(el("button", { class: "del-sec", text: "Видалити", onclick: (e) => { e.preventDefault(); if (confirm("Видалити розділ «" + s.title + "»?")) { ss.splice(i, 1); markDirty(); openDossier(p.id); } } }));
    return d;
  });
}
function secAddSection(p) {
  return el("div", { style: "margin:12px 0" }, el("button", { text: "+ Новий розділ досьє (служба, переселення, легенди…)", onclick: () => {
    p.dossier.sections.push({ title: "Новий розділ", text: "" }); markDirty(); openDossier(p.id);
    const all = $("d-body").querySelectorAll("details input"); const last = [...all].pop(); if (last) { last.focus(); last.select(); }
  } }));
}
function secDocs(p) {
  const docs = p.dossier.documents || [];
  return sec("Документи", docs.length, docs.length > 0,
    el("div", { class: "docs" }, ...docs.map((d) => el("a", { href: photoUrl(d.file), target: "_blank", text: d.file.split("/").pop() }))));
}
function secSource(p) {
  const fs = p.sources && p.sources.familysearch;
  return el("div", { class: "muted", style: "font-size:12px;margin-top:14px" },
    "ID: " + p.id, fs ? el("span", {}, " · ", el("a", { href: "https://www.familysearch.org/tree/person/details/" + fs, target: "_blank", style: "color:#8fd0a8", text: "FamilySearch" })) : null);
}

/* ---------- файли ---------- */
let pickFor = null;
function pickFiles(p) { pickFor = p; $("file-input").value = ""; $("file-input").click(); }
async function uploadFiles(files) {
  const p = pickFor; if (!p) return;
  for (const f of files) {
    setStatus("Завантажую " + f.name + "…");
    try {
      const r = await fetch("/api/upload", { method: "POST", headers: { "X-File-Name": encodeURIComponent(f.name) }, body: f });
      const j = await r.json();
      if (!j.ok) throw new Error(j.error);
      (isImage(j.file) ? p.dossier.photos : (p.dossier.documents = p.dossier.documents || [])).push({ file: j.file, source: "upload" });
    } catch (e) { setStatus("Не вдалося додати " + f.name, true); }
  }
  markDirty(); openDossier(p.id);
}

/* ---------- перегляд фото ---------- */
function openLightbox(p, i) {
  lbList = p.dossier.photos.filter((x) => isImage(x.file)); lbIdx = Math.max(0, Math.min(i, lbList.length - 1));
  if (!lbList.length) return;
  $("lightbox").hidden = false; showLb();
}
function showLb() {
  const ph = lbList[lbIdx];
  $("lb-img").src = photoUrl(ph.file);
  $("lb-cap").textContent = (lbIdx + 1) + " / " + lbList.length + " · " + ph.file;
}

/* ---------- пошук ---------- */
function setupSearch() {
  const inp = $("search"), res = $("results");
  let items = [], act = 0;
  const show = () => {
    const q = inp.value.trim().toLowerCase();
    res.textContent = "";
    if (!q) { res.hidden = true; return; }
    items = Object.values(P).filter((p) => [p.given, p.surname, p.latin, p.birth && p.birth.place].join(" ").toLowerCase().includes(q)).slice(0, 30);
    act = 0;
    items.forEach((p, i) => res.append(el("div", { class: i === act ? "active" : "", text: fullName(p) + "  " + years(p), onmousedown: (e) => { e.preventDefault(); go(p.id); } })));
    if (!items.length) res.append(el("div", { class: "muted", text: "Нікого не знайдено" }));
    res.hidden = false;
  };
  const go = (id) => { res.hidden = true; inp.blur(); openDossier(id); centerOn(id, Math.max(view.k, 0.9)); };
  inp.addEventListener("input", show);
  inp.addEventListener("blur", () => setTimeout(() => (res.hidden = true), 100));
  inp.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      act = (act + (e.key === "ArrowDown" ? 1 : -1) + items.length) % Math.max(1, items.length);
      [...res.children].forEach((c, i) => c.classList.toggle("active", i === act)); e.preventDefault();
    } else if (e.key === "Enter" && items[act]) go(items[act].id);
    else if (e.key === "Escape") { inp.value = ""; show(); inp.blur(); }
  });
}

/* ---------- старт ---------- */
function setupUi() {
  $("btn-home").onclick = () => { centerOn(DATA.root, 1); };
  $("btn-fit").onclick = fitAll;
  $("btn-zoom-in").onclick = () => zoomAt(1.25);
  $("btn-zoom-out").onclick = () => zoomAt(0.8);
  $("btn-layout").onclick = () => {
    if (!confirm("Скинути всі ручні переміщення карток і розкласти дерево автоматично?")) return;
    for (const id in P) delete P[id].pos;
    layout(); render(); markDirty();
  };
  $("d-close").onclick = closeDossier;
  $("file-input").addEventListener("change", (e) => uploadFiles([...e.target.files]));
  $("lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox" || e.target.id === "lb-img") $("lightbox").hidden = true; });
  $("lb-prev").onclick = (e) => { e.stopPropagation(); lbIdx = (lbIdx - 1 + lbList.length) % lbList.length; showLb(); };
  $("lb-next").onclick = (e) => { e.stopPropagation(); lbIdx = (lbIdx + 1) % lbList.length; showLb(); };
  document.addEventListener("keydown", (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    if (e.key === "Escape") { if (!$("lightbox").hidden) $("lightbox").hidden = true; else if (!typing) closeDossier(); }
    if (!$("lightbox").hidden && (e.key === "ArrowLeft" || e.key === "ArrowRight")) (e.key === "ArrowLeft" ? $("lb-prev") : $("lb-next")).click();
    if (typing) return;
    if (e.key === "+" || e.key === "=") zoomAt(1.25);
    if (e.key === "-") zoomAt(0.8);
    if (e.key === "f" || e.key === "F" || e.key === "а" || e.key === "А") fitAll();
    if (e.key === "Home") centerOn(DATA.root, 1);
    if ((e.ctrlKey || e.metaKey) && (e.key === "f" || e.key === "а")) { e.preventDefault(); $("search").focus(); }
  });
  setupCanvas(); setupSearch();
}
async function start() {
  setupUi();
  try {
    const r = await fetch("/api/data");
    const j = await r.json();
    DATA = j.data; P = DATA.people; F = DATA.families;
    F.forEach((f, i) => (f.id = f.id || "F" + i));
    for (const id in P) { const d = P[id].dossier = P[id].dossier || {}; d.photos = d.photos || []; d.memories = d.memories || []; d.documents = d.documents || []; d.sections = d.sections || []; }
    buildIndex(); layout(); render();
    centerOn(DATA.root, 0.85);
    setStatus(Object.keys(P).length + " людей · дані: " + j.data_dir);
  } catch (e) {
    setStatus("Не вдалося завантажити дані: " + e.message, true);
  }
}
start();
