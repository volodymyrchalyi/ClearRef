/* Родинне дерево — пілот. Без зовнішніх бібліотек. */
"use strict";

const CARD_W = 144, CARD_H = 196, GAP = 22, SPOUSE_GAP = 12, ROW_H = 300, PH_W = 108, PH_H = 108;
const SVGNS = "http://www.w3.org/2000/svg";

let DATA = null;          // увесь family.json
let P = {};               // люди
let F = [];               // сім'ї
let IDX = {};             // індекси зв'язків
let POS = {};             // id -> {x, y}
let selected = null;
let view = { x: 0, y: 0, k: 1 };
let saveTimer = null;
const DEFAULTS = { orient: "up", bg: "#1d1d1d", grid: "dots", gridStep: 16, gridColor: "#525252",
  lineStyle: "curve", lineWidth: 2.2, father: "#4da3ff", mother: "#ff6fae", unknown: "#c8c8c8", spouse: "#d8c27a" };
let S = { ...DEFAULTS };
let tool = "select", drawColor = "#ff5252", drawWidth = 3;

let mode = "all", focusId = null, expanded = new Set(), VIS = null; // основне дерево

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
const STATIC = !!window.FT_STATIC; // знімок лише для перегляду (без сервера)
function photoUrl(file) {
  if (STATIC) return "t/" + ((DATA.thumbs || {})[file] || "none.jpg");
  return "/photos/" + file.split("/").map(encodeURIComponent).join("/");
}
function year(ev) {
  if (!ev || !ev.date) return "";
  const m = ev.date.match(/(\d{4})/);
  return m ? m[1] : "";
}
function maidenOf(p) { const m = (p.maiden || "").trim(); return m && m !== (p.surname || "").trim() ? m : ""; }
function fullName(p) {
  const n = [p.surname, maidenOf(p) && `(${maidenOf(p)})`, p.given, p.patronymic].filter(Boolean).join(" ").trim();
  return n || p.latin || "Без імені";
}
function years(p) {
  const b = year(p.birth), d = year(p.death);
  if (p.living) return b || "";
  if (b || d) return (b || "?") + " – " + (d || "?");
  return "†";
}
function cardDate(ev) { // повна дата, якщо відомі день і місяць, інакше лише рік
  if (!ev || !ev.date) return "";
  return /^\d{2}\.\d{2}\.\d{4}$/.test(ev.date) ? ev.date : year(ev);
}
function cardYears(p) {
  const b = cardDate(p.birth), d = cardDate(p.death);
  if (p.living) return b || "";
  if (b || d) return (b || "?") + " – " + (d || "?");
  return "†";
}
function initials(p) {
  return (((p.surname || "")[0] || "") + ((p.given || "?")[0])).toUpperCase();
}
function mainPhoto(p) {
  const ph = p.dossier && p.dossier.photos;
  return ph && ph.length ? ph[0].file : null;
}
function isImage(file) { return /\.(jpe?g|png|gif|webp|bmp)$/i.test(file); }
function newId() { return "N" + Date.now().toString(36).toUpperCase() + Math.random().toString(36).slice(2, 5).toUpperCase(); }
function emptyPerson(sex) {
  return { id: newId(), given: "", surname: "", latin: "", sex: sex || "", living: true, ...(STATIC ? { unverified: true } : {}),
    birth: null, death: null, sources: {}, dossier: { notes: "", memories: [], photos: [], documents: [], sections: [] } };
}

/* ---------- по батькові ---------- */
const PATR_EXC = { "Яків": ["Якович", "Яківна"], "Кузьма": ["Кузьмич", "Кузьмівна"], "Ілля": ["Ілліч", "Іллівна"], "Лука": ["Лукич", "Луківна"] };
const PATR_STEM = { "Григорій": "Григор", "Євгеній": "Євген", "Федір": "Федор", "Микола": "Миколай", "Тіхон": "Тихон", "Данііл": "Даниїл" };
function patronymicFrom(father, sex) {
  const n = (father || "").trim();
  if (!n || n === "-") return "";
  if (PATR_EXC[n]) return PATR_EXC[n][sex === "F" ? 1 : 0];
  let st = PATR_STEM[n] || n;
  if (/[оа]$/.test(st)) st = st.slice(0, -1);
  if (sex === "F") {
    if (st.endsWith("ій")) return st.slice(0, -1) + "ївна";
    if (st.endsWith("й")) return st.slice(0, -1) + "ївна";
    if (st.endsWith("ь")) return st.slice(0, -1) + "івна";
    return st + "івна";
  }
  return st + "ович";
}
function fatherOf(id) {
  for (const f of IDX[id].asChild) { const d = f.partners.find((x) => P[x] && P[x].sex === "M"); if (d) return P[d]; }
  return null;
}
function fillPatronymics() { // один раз: для тих, у кого поля ще немає
  let n = 0;
  for (const id in P) {
    if (P[id].patronymic !== undefined) continue;
    const f = fatherOf(id);
    P[id].patronymic = f ? patronymicFrom(f.given, P[id].sex) : "";
    n++;
  }
  return n;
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

/* ---------- основне дерево ---------- */
function posKey() { return VIS ? S.orient + "/main" : S.orient; }
function computeVisible() {
  if (mode !== "main" || !P[focusId]) { VIS = null; return; }
  const V = new Set();
  const addWithSpouses = (id) => { V.add(id); spousesOf(id).forEach((s) => V.add(s)); };
  const up = (id) => parentsOf(id).forEach((p) => { if (!V.has(p)) { V.add(p); up(p); } });
  V.add(focusId); up(focusId);
  const down = (id) => { addWithSpouses(id); childrenOf(id).forEach(down); };
  down(focusId);
  expanded.forEach((id) => {
    if (!V.has(id)) return;
    siblingsOf(id).forEach(addWithSpouses);
    childrenOf(id).forEach(addWithSpouses);
  });
  // розгорнуті, що стали видимими пізніше (брат розгорнутого)
  let grew = true;
  while (grew) { grew = false; expanded.forEach((id) => { if (V.has(id)) [...siblingsOf(id), ...childrenOf(id)].forEach((x) => { if (!V.has(x)) { addWithSpouses(x); grew = true; } }); }); }
  VIS = V;
}
function hiddenCount(id) {
  return new Set([...siblingsOf(id), ...childrenOf(id)].filter((x) => !VIS.has(x))).size;
}
function setMode(m, focus) {
  mode = m;
  if (focus) focusId = focus;
  if (!focusId) focusId = DATA.root;
  if (m === "main" && focus) expanded.clear();
  $("btn-mode").textContent = mode === "main" ? "Показати всіх" : "Основне дерево";
  $("btn-mode").classList.toggle("primary", mode === "main");
  layout(); render();
  centerOn(focusId);
}

/* ---------- автоматичне розкладання ---------- */
function layout() {
  computeVisible();
  const ids = Object.keys(P).filter((id) => !VIS || VIS.has(id));
  const gen = {};
  const order = [];
  const start = VIS && focusId ? focusId : P[DATA.root] ? DATA.root : ids[0];
  const visit = (s) => {
    gen[s] = gen[s] ?? 0;
    const q = [s];
    while (q.length) {
      const id = q.shift();
      order.push(id);
      const g = gen[id];
      const push = (o, gg) => { if (gen[o] === undefined && (!VIS || VIS.has(o))) { gen[o] = gg; q.push(o); } };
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

  // ---- родинні блоки: кожна пара — вузол, діти групою під батьками (за роком народження) ----
  const X = {};
  const width = (c) => c.length * CARD_W + (c.length - 1) * SPOUSE_GAP;
  const byYear = (id) => { const y = parseInt(((P[id].birth && P[id].birth.date) || "").slice(-4), 10); return isNaN(y) ? 9999 : y; };
  const all = gens.flatMap((g) => clusters[g]);
  const clOf = {}; all.forEach((c, i) => c.forEach((id) => (clOf[id] = i)));
  const parentsIn = (id) => parentsOf(id).filter((p) => gen[p] === gen[id] - 1 && clOf[p] !== undefined);
  // «домашня» сім'я пари: батьки кровного члена (чоловіка, якщо в обох є батьки)
  const home = all.map((c) => {
    const withPar = c.filter((id) => parentsIn(id).length);
    if (!withPar.length) return -1;
    const m = withPar.find((id) => P[id].sex === "M") || withPar[0];
    return clOf[parentsIn(m)[0]];
  });
  const kids = all.map(() => []);
  all.forEach((c, i) => { if (home[i] >= 0) kids[home[i]].push(i); });
  const blood = (i) => all[i].find((id) => parentsIn(id).length && clOf[parentsIn(id)[0]] === home[i]) || all[i][0];
  kids.forEach((k) => k.sort((a, b) => byYear(blood(a)) - byYear(blood(b))));
  const W = [];
  const subW = (i) => {
    if (W[i] !== undefined) return W[i];
    W[i] = width(all[i]); // захист від циклів
    const kw = kids[i].reduce((s, k) => s + subW(k), 0) + Math.max(0, kids[i].length - 1) * GAP;
    return (W[i] = Math.max(width(all[i]), kw));
  };
  const put = (i, left) => {
    const w = subW(i), k = kids[i];
    const kw = k.reduce((s, j) => s + subW(j), 0) + Math.max(0, k.length - 1) * GAP;
    let x = left + (w - kw) / 2;
    const centers = [];
    k.forEach((j) => { put(j, x); centers.push((X[all[j][0]] + X[all[j][all[j].length - 1]] + CARD_W) / 2); x += subW(j) + GAP; });
    const mid = centers.length ? (centers[0] + centers[centers.length - 1]) / 2 : left + w / 2;
    let l = mid - width(all[i]) / 2;
    l = Math.max(left, Math.min(l, left + w - width(all[i])));
    all[i].forEach((id, j) => (X[id] = l + j * (CARD_W + SPOUSE_GAP)));
  };
  // корені (пари без батьків у дереві); пов'язані шлюбами гілки ставимо поруч
  const rootOf = all.map((_, i) => { let r = i, n = 0; while (home[r] >= 0 && n++ < 500) r = home[r]; return r; });
  const roots = [...new Set(rootOf)];
  const link = new Map(roots.map((r) => [r, new Set()]));
  all.forEach((c, i) => c.forEach((id) => parentsIn(id).forEach((p) => {
    const a = rootOf[i], b = rootOf[clOf[p]];
    if (a !== b) { link.get(a).add(b); link.get(b).add(a); }
  })));
  const startRoot = clOf[start] !== undefined ? rootOf[clOf[start]] : roots[0];
  const seq = [], seen = new Set();
  const walk = (r) => { if (seen.has(r)) return; seen.add(r); seq.push(r); [...link.get(r)].sort((a, b) => subW(b) - subW(a)).forEach(walk); };
  walk(startRoot); roots.forEach(walk);
  // кожну гілку кладемо якомога ближче до родичів, з якими вона пов'язана шлюбом, без накладань (по рядках)
  const members = new Map(roots.map((r) => [r, []]));
  all.forEach((c, i) => members.get(rootOf[i]).push(i));
  const occ = {}; // gen -> [[l, r]]
  const placed = new Set();
  const rowsOf = (r) => { // інтервали гілки по рядках
    const m = {};
    members.get(r).forEach((i) => { const g = gen[all[i][0]]; (m[g] = m[g] || []).push([X[all[i][0]], X[all[i][all[i].length - 1]] + CARD_W]); });
    return m;
  };
  const ok = (rr, sh) => {
    for (const g in rr) for (const [a, b] of rr[g]) for (const [c, d] of occ[g] || []) if (a + sh < d + GAP && b + sh > c - GAP) return false;
    return true;
  };
  for (const r of seq) {
    put(r, 0);
    const rr = rowsOf(r);
    let want = 0, n = 0; // бажаний зсув: батьки над дитиною, що вже стоїть
    members.get(r).forEach((i) => all[i].forEach((id) => {
      childrenOf(id).forEach((ch) => { if (placed.has(clOf[ch]) && gen[ch] === gen[id] + 1) { want += X[ch] - X[id]; n++; } });
      parentsIn(id).forEach((p) => { if (placed.has(clOf[p])) { want += X[p] - X[id]; n++; } });
    }));
    const rightmost = Object.values(occ).flat().reduce((m, [, b]) => Math.max(m, b), -Infinity);
    want = n ? want / n : isFinite(rightmost) ? rightmost + GAP * 3 : 0;
    let best = null;
    const cands = [want];
    for (const g in rr) for (const [a, b] of rr[g]) for (const [c, d] of occ[g] || []) cands.push(d + GAP - a, c - GAP - b);
    for (const sh of cands) if ((best === null || Math.abs(sh - want) < Math.abs(best - want)) && ok(rr, sh)) best = sh;
    members.get(r).forEach((i) => all[i].forEach((id) => (X[id] += best)));
    for (const g in rr) (occ[g] = occ[g] || []).push(...rr[g].map(([a, b]) => [a + best, b + best]));
    members.get(r).forEach((i) => placed.add(i));
  }
  const gens2 = gens;
  const minX = Math.min(...Object.values(X));
  const minG = Math.min(...gens);
  POS = {};
  for (const id of ids) {
    const maxG = Math.max(...gens);
    const row = S.orient === "up" ? maxG - gen[id] : gen[id] - minG; // "up": наймолодші зверху
    const auto = { x: X[id] - minX, y: row * ROW_H };
    const mp = P[id].pos;
    POS[id] = mp && (mp.o || "down") === posKey() ? { x: mp.x, y: mp.y } : auto;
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
  const sib = new Set(selected && P[selected] ? siblingsOf(selected) : []); // брати й сестри — окремим кольором

  drawEdges(edges);

  for (const id in P) {
    const p = P[id], pos = POS[id];
    if (!pos) continue;
    const g = sv("g", { class: `node ${p.sex || ""}${id === selected ? " sel" : ""}${id === DATA.root ? " root" : ""}${p.unverified ? " unv" : ""}${hl.has(id) && id !== selected ? " hl" : ""}${sib.has(id) && !hl.has(id) ? " sib" : ""}`,
      transform: `translate(${pos.x},${pos.y})`, "data-id": id });
    g.append(sv("rect", { class: "card", width: CARD_W, height: CARD_H, rx: 10 }));
    g.append(sv("rect", { class: "bar", x: 8, y: CARD_H - 4, width: CARD_W - 16, height: 3, rx: 1.5 }));
    const photo = mainPhoto(p);
    const ph = sv("g", { transform: `translate(${(CARD_W - PH_W) / 2},6)` });
    ph.append(sv("rect", { class: "avatar", width: PH_W, height: PH_H, rx: 8 }));
    if (photo && isImage(photo)) {
      const cr = p.dossier.photos[0].crop;
      if (cr) { // обрізаний кадр: показуємо лише вибрану область оригіналу
        const box = sv("svg", { width: PH_W, height: PH_H, viewBox: `${cr.x} ${cr.y} ${cr.w} ${cr.h}`, preserveAspectRatio: "xMidYMid slice" });
        box.append(sv("image", { href: photoUrl(photo), width: cr.iw, height: cr.ih }));
        const wrap = sv("g", { "clip-path": "url(#clip-photo)" }); wrap.append(box); ph.append(wrap);
      } else ph.append(sv("image", { href: photoUrl(photo), width: PH_W, height: PH_H, preserveAspectRatio: "xMidYMin slice", "clip-path": "url(#clip-photo)" }));
    } else {
      const t = sv("text", { class: "ini", x: PH_W / 2, y: PH_H / 2 + 9 }); t.textContent = initials(p); ph.append(t);
    }
    g.append(ph);
    const line = (cls, y, txt, n) => { const t = sv("text", { class: cls, x: CARD_W / 2, y }); t.textContent = clip(txt, n); g.append(t); };
    const md = maidenOf(p), dy = md ? 13 : 0;
    line("name", 131, p.surname || p.given || "Без імені", 17);
    if (md) line("maiden", 144, `(${md})`, 21);
    line("surname", 145 + dy, p.surname ? p.given || "" : "", 18);
    line("patr", 159 + dy, p.patronymic || "", 19);
    line("years", 173 + dy, cardYears(p), 26);
    if (VIS) {
      const hid = hiddenCount(id);
      if (hid || expanded.has(id)) {
        const b = sv("g", { class: "exp", transform: `translate(${CARD_W - 40},${PH_H - 12})`, "data-id": id });
        b.append(sv("rect", { width: 36, height: 18, rx: 9 }));
        const t = sv("text", { x: 18, y: 13 }); t.textContent = expanded.has(id) ? "−" : "+" + hid; b.append(t);
        const ttl = sv("title"); ttl.textContent = expanded.has(id) ? "Згорнути родичів" : "Показати братів, сестер і дітей"; b.append(ttl);
        g.append(b);
      }
    }
    if (p.mark) g.append(sv("path", { d: `M${CARD_W - 26} 0 H${CARD_W - 10} V22 L${CARD_W - 18} 16 L${CARD_W - 26} 22 Z`, fill: p.mark, stroke: "#0008" }));
    const mem = (p.dossier.memories || []).length;
    if (mem) g.append(sv("circle", { class: "badge", cx: 14, cy: 14, r: 4.5, stroke: "#000a" }));
    nodes.append(g);
  }
  applyView();
}
function sexColor(id) { const x = P[id] && P[id].sex; return x === "M" ? S.father : x === "F" ? S.mother : S.unknown; }
function mixColor(a, b) {
  const h = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
  const A = h(a), B = h(b);
  return "#" + A.map((v, i) => Math.round((v + B[i]) / 2).toString(16).padStart(2, "0")).join("");
}
let gradN = 0;
function gradient(defs, x1, y1, x2, y2, c1, c2) {
  const id = "g" + gradN++;
  const g = sv("linearGradient", { id, gradientUnits: "userSpaceOnUse", x1, y1, x2, y2 });
  g.append(sv("stop", { offset: "0", "stop-color": c1 }), sv("stop", { offset: "1", "stop-color": c2 }));
  defs.append(g);
  return "url(#" + id + ")";
}
function drawEdges(edges) {
  gradN = 0;
  const defs = sv("defs"); edges.append(defs);
  const up = S.orient === "up";
  const w = S.lineWidth;
  const dim = selected ? 0.22 : 1;
  const busCount = {};
  const curve = S.lineStyle === "curve";
  F.forEach((f) => {
    const ps = f.partners.filter((id) => POS[id]);
    const ch = f.children.filter((id) => POS[id]);
    const on = !selected || f.partners.includes(selected) || f.children.includes(selected);
    const op = on ? 1 : dim, ww = on && selected ? w * 1.6 : w;
    if (ps.length === 2) {
      const [a, b] = ps.map((id) => POS[id]).sort((p, q) => p.x - q.x);
      if (Math.abs(a.y - b.y) < 1) edges.append(sv("path", { class: "edge", stroke: S.spouse, "stroke-width": ww * 0.8, opacity: op,
        "stroke-dasharray": "5 4", d: `M${a.x + CARD_W} ${a.y + CARD_H / 2} H${b.x}` }));
    }
    if (!ch.length || !ps.length) return;
    // точки виходу з батьків і входу в дітей (залежно від орієнтації)
    const pa = ps.map((id) => ({ id, x: POS[id].x + CARD_W / 2, y: POS[id].y + (up ? 0 : CARD_H) }));
    const ca = ch.map((id) => ({ id, x: POS[id].x + CARD_W / 2, y: POS[id].y + (up ? CARD_H : 0) }));
    const pEdge = up ? Math.min(...pa.map((a) => a.y)) : Math.max(...pa.map((a) => a.y));
    const cEdge = up ? Math.max(...ca.map((a) => a.y)) : Math.min(...ca.map((a) => a.y));
    const slot = busCount[Math.round(cEdge)] = (busCount[Math.round(cEdge)] || 0) + 1;
    const jx = pa.reduce((s, a) => s + a.x, 0) / pa.length;
    const jy = pEdge + (cEdge - pEdge) * 0.42 + ((slot % 5) - 2) * 7 * (up ? -1 : 1);
    const mix = pa.length === 2 ? mixColor(sexColor(pa[0].id), sexColor(pa[1].id)) : sexColor(pa[0].id);
    const path = (x1, y1, x2, y2) => curve
      ? `M${x1} ${y1} C${x1} ${(y1 + y2) / 2} ${x2} ${(y1 + y2) / 2} ${x2} ${y2}`
      : `M${x1} ${y1} V${y2 === jy ? y2 : (y1 + y2) / 2} H${x2} V${y2}`;
    pa.forEach((a) => edges.append(sv("path", { class: "edge", stroke: sexColor(a.id), "stroke-width": ww, opacity: op,
      d: curve ? path(a.x, a.y, jx, jy) : `M${a.x} ${a.y} V${jy} H${jx}` })));
    ca.forEach((c) => {
      const d = curve ? path(jx, jy, c.x, c.y) : `M${jx} ${jy} H${c.x} V${c.y}`;
      const stroke = Math.abs(c.x - jx) < 1 && curve ? sexColor(c.id) : gradient(defs, jx, jy, c.x, c.y, mix, sexColor(c.id));
      edges.append(sv("path", { class: "edge", stroke, "stroke-width": ww, opacity: op, d }));
    });
    edges.append(sv("circle", { cx: jx, cy: jy, r: ww * 1.6, fill: mix, opacity: op }));
  });
}
function clip(s, n) { return s.length > n ? s.slice(0, n - 1) + "…" : s; }

/* ---------- полотно: рух і масштаб ---------- */
// на телефоні не даємо дереву «відлетіти»: хоч край його завжди лишається на екрані
function keepInView() {
  const xs = Object.values(POS); if (!xs.length) return;
  const r = $("canvas").getBoundingClientRect(), m = 60, k = view.k;
  let best = null, bestD = Infinity;
  for (const p of xs) { // наскільки треба зсунути, щоб ця картка стала видимою
    const x = p.x * k + view.x, y = p.y * k + view.y, w = CARD_W * k, h = CARD_H * k;
    const mx = Math.min(m, w), my = Math.min(m, h);
    const dx = x + w < mx ? mx - x - w : x > r.width - mx ? r.width - mx - x : 0;
    const dy = y + h < my ? my - y - h : y > r.height - my ? r.height - my - y : 0;
    const d = Math.abs(dx) + Math.abs(dy);
    if (!d) return;
    if (d < bestD) { bestD = d; best = [dx, dy]; }
  }
  view.x += best[0]; view.y += best[1];
}
function applyView() {
  if (STATIC) keepInView();
  $("viewport").setAttribute("transform", `translate(${view.x},${view.y}) scale(${view.k})`);
  const st = $("stage"), step = S.gridStep * view.k;
  st.style.backgroundColor = S.bg;
  if (S.grid === "none" || step < 4) st.style.backgroundImage = "none";
  else if (S.grid === "lines") st.style.backgroundImage =
    `linear-gradient(to right, ${S.gridColor} 1px, transparent 1px), linear-gradient(to bottom, ${S.gridColor} 1px, transparent 1px)`;
  else st.style.backgroundImage = `radial-gradient(${S.gridColor} ${Math.max(0.8, Math.min(1.6, view.k))}px, transparent ${Math.max(0.8, Math.min(1.6, view.k))}px)`;
  st.style.backgroundSize = `${step}px ${step}px`;
  st.style.backgroundPosition = `${view.x}px ${view.y}px`;
}

function stageSize() {
  const r = $("canvas").getBoundingClientRect();
  // на вузькому екрані досьє закриває все дерево, тому його ширину не віднімаємо
  const w = r.width - ($("dossier").hidden || window.innerWidth <= 700 ? 0 : 440);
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
  const k = Math.min(6, Math.max(0.06, view.k * f));
  const r = $("canvas").getBoundingClientRect();
  if (sx === undefined) { sx = r.width / 2; sy = r.height / 2; }
  view.x = sx - (sx - view.x) * (k / view.k);
  view.y = sy - (sy - view.y) * (k / view.k);
  view.k = k; applyView();
}

const DRAW_TOOLS = ["pen", "rect", "ellipse", "arrow"];
function toWorld(e) {
  const r = $("canvas").getBoundingClientRect();
  return { x: (e.clientX - r.left - view.x) / view.k, y: (e.clientY - r.top - view.y) / view.k };
}
function setupCanvas() {
  const c = $("canvas");
  let drag = null;
  c.addEventListener("contextmenu", (e) => e.preventDefault());
  c.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = c.getBoundingClientRect();
    zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  const touches = new Map(); let pinch = null;
  const pinchDist = () => { const [a, b] = [...touches.values()]; return { d: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; };
  c.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "touch") return;
    if (e.isPrimary) { touches.clear(); pinch = null; } // перший палець: забуваємо «загублені» дотики
    touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (touches.size === 2) { drag = null; pinch = pinchDist(); c.classList.remove("panning"); }
  }, true);
  c.addEventListener("pointermove", (e) => {
    if (!touches.has(e.pointerId)) return;
    touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (!pinch || touches.size < 2) return;
    const q = pinchDist(), r = c.getBoundingClientRect();
    const k = Math.min(6, Math.max(0.06, view.k * (pinch.d > 10 && q.d > 10 ? q.d / pinch.d : 1))), f = k / view.k;
    // точка дерева, що була між пальцями, лишається між пальцями
    view.x = q.x - r.left - (pinch.x - r.left - view.x) * f;
    view.y = q.y - r.top - (pinch.y - r.top - view.y) * f;
    view.k = k; applyView(); pinch = q; e.stopImmediatePropagation();
  }, true);
  const endTouch = (e) => {
    if (!touches.delete(e.pointerId) || !pinch) return;
    if (touches.size >= 2) { pinch = pinchDist(); return; }
    pinch = null;
    const rest = [...touches][0]; // один палець лишився: далі він просто тягне дерево
    if (rest) drag = { pid: rest[0], sx: rest[1].x, sy: rest[1].y, vx: view.x, vy: view.y, id: null, moved: true };
  };
  window.addEventListener("pointerup", endTouch, true); window.addEventListener("pointercancel", endTouch, true);
  c.addEventListener("pointercancel", (e) => { if (drag && drag.pid === e.pointerId) { drag = null; c.classList.remove("panning"); } });
  if (STATIC) for (const ev of ["gesturestart", "gesturechange"]) document.addEventListener(ev, (e) => e.preventDefault(), { passive: false }); // iPhone: не масштабувати саму сторінку
  c.addEventListener("pointerdown", (e) => {
    if (pinch) return;
    const pan = e.button === 1 || e.button === 2;
    if (e.button !== 0 && !pan) return;
    const node = e.target.closest(".node");
    const w = toWorld(e);
    const exp = !pan && e.target.closest(".exp");
    if (exp) {
      const id = exp.dataset.id;
      expanded.has(id) ? expanded.delete(id) : expanded.add(id);
      const before = POS[id] && { ...POS[id] };
      layout(); render();
      if (before && POS[id]) { view.x += (before.x - POS[id].x) * view.k; view.y += (before.y - POS[id].y) * view.k; applyView(); }
      return;
    }
    if (!pan && tool === "erase") {
      const d = e.target.closest("#drawings > *");
      if (d) { const i = +d.dataset.i; DATA.drawings.splice(i, 1); renderDrawings(); markDirty(); }
      return;
    }
    if (!pan && tool === "mark") {
      if (node) { const p = P[node.dataset.id]; p.mark = p.mark === drawColor ? undefined : drawColor; if (!p.mark) delete p.mark; render(); markDirty(); }
      return;
    }
    if (!pan && tool === "text") { e.preventDefault(); askText(e.clientX, e.clientY, w); return; }
    if (!pan && DRAW_TOOLS.includes(tool)) {
      drag = { pid: e.pointerId, draw: { type: tool, color: drawColor, width: drawWidth, pts: [[w.x, w.y]] } };
      c.setPointerCapture(e.pointerId);
      return;
    }
    drag = { pid: e.pointerId, sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, id: !pan && node ? node.dataset.id : null, moved: false };
    if (drag.id) { drag.px = POS[drag.id].x; drag.py = POS[drag.id].y; }
    c.setPointerCapture(e.pointerId);
  });
  c.addEventListener("pointermove", (e) => {
    if (!drag || drag.pid !== e.pointerId) return;
    if (drag.draw) {
      const w = toWorld(e), pts = drag.draw.pts;
      if (drag.draw.type === "pen") pts.push([w.x, w.y]); else pts[1] = [w.x, w.y];
      if (e.shiftKey && drag.draw.type !== "pen" && drag.draw.type !== "arrow") { // квадрат / коло
        const [a, b] = pts; const s = Math.max(Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1]));
        pts[1] = [a[0] + Math.sign(b[0] - a[0] || 1) * s, a[1] + Math.sign(b[1] - a[1] || 1) * s];
      }
      const dr = $("draft"); dr.textContent = ""; dr.append(drawingEl(drag.draw));
      return;
    }
    const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
    if (!drag.moved && Math.hypot(dx, dy) < (e.pointerType === "touch" ? 12 : 4)) return; // палець під час тапу трохи «їде»
    drag.moved = true;
    if (drag.id && !STATIC) {
      POS[drag.id] = { x: drag.px + dx / view.k, y: drag.py + dy / view.k };
      render();
    } else {
      c.classList.add("panning");
      view.x = drag.vx + dx; view.y = drag.vy + dy; applyView();
    }
  });
  c.addEventListener("pointerup", (e) => {
    if (!drag || drag.pid !== e.pointerId) return;
    c.classList.remove("panning");
    if (drag.draw) {
      $("draft").textContent = "";
      const d = drag.draw;
      if (d.pts.length > 1) {
        d.pts = d.pts.map(([x, y]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10]);
        DATA.drawings.push(d); renderDrawings(); markDirty();
      }
    } else if (drag.id && drag.moved && !STATIC) {
      const p = POS[drag.id];
      P[drag.id].pos = { x: Math.round(p.x), y: Math.round(p.y), o: posKey() };
      markDirty();
    } else if (drag.id && !drag.moved) {
      openDossier(drag.id);
    } else if (!drag.moved) {
      selected = null; render();
    }
    drag = null;
  });
}

/* ---------- малювання на полотні ---------- */
function drawingEl(d) {
  const st = { stroke: d.color, "stroke-width": d.width, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round" };
  const [a, b] = [d.pts[0], d.pts[d.pts.length - 1]];
  if (d.type === "pen") return sv("path", { ...st, d: "M" + d.pts.map((p) => p.join(" ")).join(" L") });
  if (d.type === "rect") return sv("rect", { ...st, x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), width: Math.abs(b[0] - a[0]), height: Math.abs(b[1] - a[1]), rx: 6 });
  if (d.type === "ellipse") return sv("ellipse", { ...st, cx: (a[0] + b[0]) / 2, cy: (a[1] + b[1]) / 2, rx: Math.abs(b[0] - a[0]) / 2, ry: Math.abs(b[1] - a[1]) / 2 });
  if (d.type === "arrow") {
    const ang = Math.atan2(b[1] - a[1], b[0] - a[0]), L = 10 + d.width * 3;
    const h1 = [b[0] - L * Math.cos(ang - 0.45), b[1] - L * Math.sin(ang - 0.45)], h2 = [b[0] - L * Math.cos(ang + 0.45), b[1] - L * Math.sin(ang + 0.45)];
    return sv("path", { ...st, d: `M${a.join(" ")} L${b.join(" ")} M${h1.join(" ")} L${b.join(" ")} L${h2.join(" ")}` });
  }
  if (d.type === "text") {
    const t = sv("text", { x: a[0], y: a[1], fill: d.color, "font-size": d.size || 18, "font-weight": 600, "paint-order": "stroke", stroke: "#000a", "stroke-width": 3 });
    t.textContent = d.text; return t;
  }
  return sv("g");
}
function renderDrawings() {
  const g = $("drawings"); g.textContent = "";
  DATA.drawings.forEach((d, i) => { const e = drawingEl(d); e.dataset.i = i; g.append(e); });
}
function askText(cx, cy, w) {
  const inp = el("input", { class: "text-input", placeholder: "Текст і Enter", style: `left:${cx}px;top:${cy - 16}px` });
  document.body.append(inp); inp.focus();
  let closed = false;
  const done = (ok) => {
    if (closed) return; closed = true;
    if (ok && inp.value.trim()) {
      const d = { type: "text", color: drawColor, width: drawWidth, size: 12 + drawWidth * 3, text: inp.value.trim(), pts: [[Math.round(w.x), Math.round(w.y)]] };
      DATA.drawings.push(d); renderDrawings(); markDirty();
    }
    inp.remove();
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); e.stopPropagation(); });
  inp.addEventListener("blur", () => done(true));
}
const SWATCHES = ["#ff5252", "#ffd740", "#69f0ae", "#40c4ff", "#ea80fc", "#ffffff"];
const WIDTHS = [2, 3, 5, 8];
function setTool(t) {
  tool = t;
  document.querySelectorAll("#toolbox [data-tool]").forEach((b) => b.classList.toggle("on", b.dataset.tool === t));
  const c = $("canvas");
  c.classList.toggle("drawmode", DRAW_TOOLS.includes(t) || t === "text");
  c.classList.toggle("markmode", t === "mark");
  $("drawings").classList.toggle("erasing", t === "erase");
}
function setupToolbox() {
  document.querySelectorAll("#toolbox [data-tool]").forEach((b) => (b.onclick = () => setTool(b.dataset.tool)));
  const sw = $("swatches");
  SWATCHES.forEach((col) => {
    const d = el("div", { class: "sw" + (col === drawColor ? " on" : ""), style: `background:${col}`, title: col });
    d.onclick = () => { drawColor = col; sw.querySelectorAll(".sw").forEach((x) => x.classList.toggle("on", x === d)); if (tool === "select") setTool("pen"); };
    sw.append(d);
  });
  $("btn-width").onclick = () => { drawWidth = WIDTHS[(WIDTHS.indexOf(drawWidth) + 1) % WIDTHS.length]; $("btn-width").textContent = drawWidth + "px"; };
  $("btn-undo").onclick = undo;
  $("btn-redo").onclick = redo;
  $("btn-settings").onclick = () => ($("settings").hidden = !$("settings").hidden);
  $("btn-close-settings").onclick = () => ($("settings").hidden = true);
  $("btn-reset-settings").onclick = () => { S = { ...DEFAULTS }; DATA.settings = { ...S }; applySettingsUi(); relayoutKeep(); markDirty(); };
  document.querySelectorAll("#settings [data-s]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const k = inp.dataset.s;
      S[k] = inp.type === "range" ? +inp.value : inp.value;
      DATA.settings = { ...S };
      if (k === "orient") { relayoutKeep(); centerOn(selected || DATA.root); } else { render(); }
      markDirty();
    });
  });
  setTool("select");
}
function applySettingsUi() {
  document.querySelectorAll("#settings [data-s]").forEach((inp) => (inp.value = S[inp.dataset.s]));
  applyView();
}
function relayoutKeep() { layout(); render(); }

/* ---------- збереження ---------- */
function setStatus(t, err) { const s = $("status"); s.textContent = t; s.classList.toggle("err", !!err); }
let undoStack = [], redoStack = [], lastSnap = null, snapTimer = null;
function snapshot() { // фіксує поточний стан як крок історії
  clearTimeout(snapTimer); snapTimer = null;
  const cur = JSON.stringify(DATA);
  if (lastSnap !== null && cur !== lastSnap) { undoStack.push(lastSnap); if (undoStack.length > 200) undoStack.shift(); redoStack = []; }
  lastSnap = cur;
}
function restore(json) {
  DATA = JSON.parse(json); P = DATA.people; F = DATA.families; DATA.drawings = DATA.drawings || [];
  S = { ...DEFAULTS, ...(DATA.settings || {}) };
  lastSnap = json;
  buildIndex(); applySettingsUi(); layout(); render(); renderDrawings();
  if (selected && P[selected]) openDossier(selected); else if (!$("dossier").hidden) closeDossier();
  clearTimeout(saveTimer); saveTimer = setTimeout(save, 600); setStatus("Є зміни…");
}
function undo() {
  snapshot();
  if (!undoStack.length) return setStatus("Нема що скасовувати");
  redoStack.push(lastSnap); restore(undoStack.pop());
}
function redo() {
  snapshot();
  if (!redoStack.length) return setStatus("Нема що повертати");
  undoStack.push(lastSnap); restore(redoStack.pop());
}
function markDirty() {
  if (STATIC) { cloudQueue(); return; }
  clearTimeout(snapTimer); snapTimer = setTimeout(snapshot, 700);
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
  if (STATIC) body.querySelectorAll("button").forEach((b) => { // на телефоні: лише текстові правки й нові родичі
    if (!b.closest(".add-rel") && b.textContent !== "Додати спогад") b.hidden = true;
  });
  render();
}
function fillHead(p) {
  $("d-name").textContent = fullName(p);
  $("d-years").textContent = [years(p), p.latin].filter(Boolean).join(" · ");
  const por = $("d-portrait"), ph = mainPhoto(p);
  por.textContent = "";
  por.style.backgroundImage = ph && isImage(ph) ? `url("${photoUrl(ph)}")` : "";
  const cr = ph && p.dossier.photos[0].crop;
  if (cr) { const k = 96 / cr.w; por.style.backgroundSize = `${cr.iw * k}px ${cr.ih * k}px`; por.style.backgroundPosition = `${-cr.x * k}px ${-cr.y * k}px`; }
  else { por.style.backgroundSize = ""; por.style.backgroundPosition = ""; }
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
  const unv = el("input", { type: "checkbox", checked: !p.unverified, style: "width:auto" });
  unv.addEventListener("change", () => { if (unv.checked) delete p.unverified; else p.unverified = true; markDirty(); openDossier(p.id); });
  return sec("Основне", null, true, el("div", { class: "grid2" },
    ...field(p, "Прізвище", () => p.surname, (v) => (p.surname = v)),
    ...(p.sex === "F" ? field(p, "Дівоче прізвище", () => p.maiden, (v) => (p.maiden = v)) : []),
    ...field(p, "Ім'я", () => p.given, (v) => (p.given = v)),
    ...field(p, "По батькові", () => p.patronymic, (v) => (p.patronymic = v)),
    ...field(p, "Латиницею", () => p.latin, (v) => (p.latin = v)),
    ...field(p, "Стать", () => p.sex, (v) => (p.sex = v), "select"),
    el("label", { text: "Живий(а)" }), el("div", {}, living),
    el("label", { text: "Перевірено" }), el("div", {}, unv, el("span", { class: "muted", style: "font-size:12px;margin-left:6px",
      text: p.unverified ? "ні — дані ще треба звірити" : "так" })),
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
    el("button", { text: "🌳 Основне дерево від цієї людини", onclick: () => setMode("main", id) }),
    id !== DATA.root ? el("button", { class: "danger", text: "Видалити людину", onclick: () => deletePerson(id) }) : null,
  );
  return sec("Родина", null, true, ...parts, btns);
}
let photoClip = JSON.parse(localStorage.getItem("ft_photo_clip") || "null"); // скопійоване фото
function copyPhoto(ph, fromId) {
  photoClip = { file: ph.file, source: ph.source || "", from: fromId };
  localStorage.setItem("ft_photo_clip", JSON.stringify(photoClip));
  setStatus("Фото скопійовано: відкрий іншу людину й натисни «Вставити фото» або Ctrl+V");
}
function pastePhoto(p) {
  if (!photoClip) return;
  const photos = p.dossier.photos;
  if (photos.some((x) => x.file === photoClip.file)) { setStatus("Це фото вже є в досьє"); return; }
  photos.push({ file: photoClip.file, source: photoClip.source }); // кадр обрізки свій для кожної людини
  markDirty(); render(); openDossier(p.id);
  setStatus("Фото вставлено. Обріж кадр під цю людину кнопкою ✂");
}
function secPhotos(p) {
  const photos = p.dossier.photos;
  const grid = el("div", { class: "photos" }, ...photos.map((ph, i) => {
    const d = el("div", { class: "ph", title: ph.file, style: isImage(ph.file) ? `background-image:url("${photoUrl(ph.file)}")` : "" });
    d.addEventListener("click", () => openLightbox(p, i));
    const stop = (fn) => (e) => { e.stopPropagation(); fn(); };
    if (isImage(ph.file)) d.append(el("button", { class: "star" + (i === 0 ? " on" : ""), text: i === 0 ? "★" : "☆",
      title: i === 0 ? "Головне фото (на картці)" : "Зробити головним (показувати на картці)",
      onclick: stop(() => { if (i > 0) { photos.unshift(...photos.splice(i, 1)); markDirty(); render(); openDossier(p.id); } }) }));
    d.append(el("div", { class: "tb" },
      isImage(ph.file) ? el("button", { text: "✂", title: "Обрізати кадр для картки (оригінал не змінюється)", onclick: stop(() => openCrop(p, i)) }) : null,
      el("button", { text: "⧉", title: "Копіювати, щоб вставити іншій людині (Ctrl+C)", onclick: stop(() => copyPhoto(ph, p.id)) }),
      el("button", { text: "✕", title: "Прибрати з досьє (файл лишається на диску)", onclick: stop(() => { photos.splice(i, 1); markDirty(); render(); openDossier(p.id); }) }),
    ));
    return d;
  }));
  const canPaste = photoClip && photoClip.from !== p.id && !photos.some((x) => x.file === photoClip.file);
  return sec("Фото", photos.length, photos.length > 0 || canPaste, grid, el("div", { class: "row", style: "flex-wrap:wrap" },
    el("button", { text: "+ Додати фото чи документ", title: "Або просто перетягни файли сюди чи на картку людини", onclick: () => pickFiles(p) }),
    canPaste ? el("button", { class: "primary", text: "📋 Вставити фото", title: photoClip.file, onclick: () => pastePhoto(p) }) : null,
    photos.length && isImage(photos[0].file) ? el("button", { text: "✂ Кадр для картки", onclick: () => openCrop(p, 0) }) : null));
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
    el("div", { class: "docs" }, ...docs.map((d) => isImage(d.file)
      ? el("a", { href: photoUrl(d.file), target: "_blank", class: "doc-img", title: d.title || d.file.split("/").pop() },
          el("img", { src: photoUrl(d.file), loading: "lazy" }), el("span", { text: d.title || d.file.split("/").pop() }))
      : el("a", { href: photoUrl(d.file), target: "_blank", text: d.title || d.file.split("/").pop() }))));
}
function secSource(p) {
  const fs = p.sources && p.sources.familysearch;
  return el("div", { class: "muted", style: "font-size:12px;margin-top:14px" },
    "ID: " + p.id, fs ? el("span", {}, " · ", el("a", { href: "https://www.familysearch.org/tree/person/details/" + fs, target: "_blank", style: "color:#8fd0a8", text: "FamilySearch" })) : null);
}

/* ---------- файли ---------- */
let pickFor = null;
function pickFiles(p) { pickFor = p; $("file-input").value = ""; $("file-input").click(); }
async function uploadFiles(files, target) {
  const p = target || pickFor; if (!p) return;
  files = files.filter((f) => /^image\//.test(f.type) || /\.(pdf|jpe?g|png|gif|webp|bmp|tiff?|heic)$/i.test(f.name));
  if (!files.length) { setStatus("Можна перетягувати тільки фото чи PDF", true); return; }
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

/* ---------- перетягування файлів ---------- */
function hasFiles(e) { return [...(e.dataTransfer?.types || [])].includes("Files"); }
function setupFileDrop() {
  const dos = $("dossier"), svg = $("stage");
  let overCard = null;
  const clearCard = () => { if (overCard) overCard.classList.remove("drop"); overCard = null; };
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => { if (hasFiles(e)) e.preventDefault(); });
  dos.addEventListener("dragover", (e) => {
    if (!hasFiles(e) || !selected) return;
    e.preventDefault(); e.dataTransfer.dropEffect = "copy"; dos.classList.add("drop");
  });
  dos.addEventListener("dragleave", (e) => { if (!dos.contains(e.relatedTarget)) dos.classList.remove("drop"); });
  dos.addEventListener("drop", (e) => {
    if (!hasFiles(e) || !selected) return;
    e.preventDefault(); e.stopPropagation(); dos.classList.remove("drop");
    uploadFiles([...e.dataTransfer.files], P[selected]);
  });
  svg.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    const node = e.target.closest && e.target.closest(".node");
    if (node !== overCard) { clearCard(); if (node) { overCard = node; node.classList.add("drop"); } }
    if (node) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; }
  });
  svg.addEventListener("dragleave", (e) => { if (!svg.contains(e.relatedTarget)) clearCard(); });
  svg.addEventListener("drop", (e) => {
    const node = e.target.closest && e.target.closest(".node");
    clearCard();
    if (!hasFiles(e) || !node) return;
    e.preventDefault(); e.stopPropagation();
    const id = node.dataset.id;
    openDossier(id);
    uploadFiles([...e.dataTransfer.files], P[id]);
  });
}

/* ---------- обрізка прев'ю ---------- */
function openCrop(p, i) {
  const ph = p.dossier.photos[i];
  const box = $("crop"), img = $("crop-img"), fr = $("crop-frame");
  box.hidden = false;
  img.onload = () => {
    const iw = img.naturalWidth, ih = img.naturalHeight;
    const sc = Math.min((innerWidth * 0.8) / iw, (innerHeight * 0.72) / ih, 1);
    img.style.width = iw * sc + "px"; img.style.height = ih * sc + "px";
    const A = PH_W / PH_H; // пропорція картки
    let c = ph.crop && ph.crop.iw === iw ? { ...ph.crop } : null;
    if (!c) { let w = iw, h = w / A; if (h > ih) { h = ih; w = h * A; } c = { x: (iw - w) / 2, y: 0, w, h }; }
    const show = () => { fr.style.left = c.x * sc + "px"; fr.style.top = c.y * sc + "px"; fr.style.width = c.w * sc + "px"; fr.style.height = c.h * sc + "px"; };
    show();
    let drag = null;
    fr.onpointerdown = (e) => { drag = { h: e.target.dataset.h || "move", sx: e.clientX, sy: e.clientY, c0: { ...c } }; fr.setPointerCapture(e.pointerId); e.preventDefault(); };
    fr.onpointermove = (e) => {
      if (!drag) return;
      const dx = (e.clientX - drag.sx) / sc, dy = (e.clientY - drag.sy) / sc, c0 = drag.c0, h = drag.h;
      if (h === "move") { c.x = Math.min(Math.max(0, c0.x + dx), iw - c.w); c.y = Math.min(Math.max(0, c0.y + dy), ih - c.h); show(); return; }
      // квадрат тягнеться за будь-який кут чи сторону; протилежний бік стоїть на місці
      const sx = h.includes("e") ? 1 : h.includes("w") ? -1 : 0, sy = h.includes("s") ? 1 : h.includes("n") ? -1 : 0;
      let size = sx && sy ? c0.w + Math.max(sx * dx, sy * dy) : sx ? c0.w + sx * dx : c0.w + sy * dy;
      const cx = c0.x + c0.w / 2, cy = c0.y + c0.h / 2;
      const limX = sx > 0 ? iw - c0.x : sx < 0 ? c0.x + c0.w : 2 * Math.min(cx, iw - cx);
      const limY = sy > 0 ? ih - c0.y : sy < 0 ? c0.y + c0.h : 2 * Math.min(cy, ih - cy);
      size = Math.max(30, Math.min(size, limX, limY));
      c.w = c.h = size;
      c.x = sx > 0 ? c0.x : sx < 0 ? c0.x + c0.w - size : cx - size / 2;
      c.y = sy > 0 ? c0.y : sy < 0 ? c0.y + c0.h - size : cy - size / 2;
      show();
    };
    fr.onpointerup = () => (drag = null);
    $("crop-ok").onclick = () => { ph.crop = { x: Math.round(c.x), y: Math.round(c.y), w: Math.round(c.w), h: Math.round(c.h), iw, ih }; closeCrop(p); };
    $("crop-reset").onclick = () => { delete ph.crop; closeCrop(p); };
  };
  img.src = photoUrl(ph.file);
  $("crop-cancel").onclick = () => (box.hidden = true);
}
function squareCrops() { // старі кадри 10:7 → квадрат: ширина = висота, центр на місці
  let n = 0;
  for (const id in P) for (const ph of P[id].dossier.photos || []) {
    const c = ph.crop;
    if (!c || c.w === c.h) continue;
    const side = Math.min(c.h, c.iw, c.ih);
    c.x = Math.round(Math.min(Math.max(0, c.x + (c.w - side) / 2), c.iw - side));
    c.y = Math.round(Math.min(Math.max(0, c.y + (c.h - side) / 2), c.ih - side));
    c.w = c.h = side; n++;
  }
  return n;
}
function closeCrop(p) { $("crop").hidden = true; markDirty(); render(); openDossier(p.id); }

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
    const words = q.split(/\s+/).filter(Boolean); // слова в будь-якому порядку
    items = Object.values(P).filter((p) => { const hay = [p.surname, p.given, p.patronymic, p.latin, p.birth && p.birth.place].join(" ").toLowerCase(); return words.every((w) => hay.includes(w)); }).slice(0, 30);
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
  $("btn-mode").onclick = () => setMode(mode === "main" ? "all" : "main", mode === "main" ? null : (selected || focusId || DATA.root));
  $("btn-zoom-in").onclick = () => zoomAt(1.25);
  $("btn-zoom-out").onclick = () => zoomAt(0.8);
  $("btn-layout").onclick = () => {
    if (!confirm("Скинути всі ручні переміщення карток і розкласти дерево автоматично?")) return;
    for (const id in P) delete P[id].pos;
    layout(); render(); markDirty();
  };
  $("d-close").onclick = closeDossier;
  $("file-input").addEventListener("change", (e) => uploadFiles([...e.target.files]));
  setupFileDrop();
  $("lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox" || e.target.id === "lb-img") $("lightbox").hidden = true; });
  $("lb-prev").onclick = (e) => { e.stopPropagation(); lbIdx = (lbIdx - 1 + lbList.length) % lbList.length; showLb(); };
  $("lb-next").onclick = (e) => { e.stopPropagation(); lbIdx = (lbIdx + 1) % lbList.length; showLb(); };
  document.addEventListener("keydown", (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    if (e.key === "Escape" && !$("crop").hidden) { $("crop").hidden = true; return; }
    if (e.key === "Escape") { if (!$("lightbox").hidden) $("lightbox").hidden = true; else if (!typing) closeDossier(); }
    if (!$("lightbox").hidden && (e.key === "ArrowLeft" || e.key === "ArrowRight")) (e.key === "ArrowLeft" ? $("lb-prev") : $("lb-next")).click();
    if (typing) return;
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === "z" || e.key === "я" || e.key === "Z")) { e.preventDefault(); undo(); return; }
    if ((e.ctrlKey || e.metaKey) && (e.key === "v" || e.key === "м") && selected && !$("dossier").hidden && photoClip) { e.preventDefault(); pastePhoto(P[selected]); return; }
    if ((e.ctrlKey || e.metaKey) && (e.key === "c" || e.key === "с") && selected && !$("lightbox").hidden && lbList[lbIdx]) { e.preventDefault(); copyPhoto(lbList[lbIdx], selected); return; }
    if ((e.ctrlKey || e.metaKey) && (e.key === "y" || e.key === "н" || (e.shiftKey && (e.key === "Z" || e.key === "z")))) { e.preventDefault(); redo(); return; }
    if (e.key === "Escape") { setTool("select"); $("settings").hidden = true; }
    const TK = { v: "select", м: "select", b: "pen", и: "pen", r: "rect", к: "rect", e: "ellipse", у: "ellipse", a: "arrow", ф: "arrow", t: "text", е: "text", m: "mark", ь: "mark", x: "erase", ч: "erase" };
    if (!e.ctrlKey && !e.metaKey && TK[e.key.toLowerCase()]) { setTool(TK[e.key.toLowerCase()]); return; }
    if (e.key === "+" || e.key === "=") zoomAt(1.25);
    if (e.key === "-") zoomAt(0.8);
    if (e.key === "f" || e.key === "F" || e.key === "а" || e.key === "А") fitAll();
    if (e.key === "Home") centerOn(DATA.root, 1);
    if ((e.ctrlKey || e.metaKey) && (e.key === "f" || e.key === "а")) { e.preventDefault(); $("search").focus(); }
  });
  setupCanvas(); setupSearch(); setupToolbox();
}
/* ---------- телефонний блокнот: правки зберігаються в хмарі артефакту ---------- */
let BASE_P = null, BASE_F = null, cloudTimer = null;
const SENT = {};
function corePerson(p) {
  if (!p) return null;
  return { given: p.given || "", surname: p.surname || "", ...(p.maiden ? { maiden: p.maiden } : {}), patronymic: p.patronymic || "", sex: p.sex || "", living: !!p.living,
    birth: p.birth || null, death: p.death || null, unverified: !!p.unverified,
    notes: (p.dossier && p.dossier.notes) || "", memories: (p.dossier && p.dossier.memories) || [] };
}
function coreFam(f) { return f ? { partners: f.partners || [], children: f.children || [] } : null; }
// хмара повертає поля в іншому порядку, тому порівнюємо з відсортованими ключами
const canon = (v) => JSON.stringify(v, (k, x) => (x && typeof x === "object" && !Array.isArray(x) ? Object.fromEntries(Object.keys(x).sort().map((n) => [n, x[n]])) : x));
const MINE = new Set(); // що записано з цього екрана: відлуння власних правок не застосовуємо
function cloudBase() {
  BASE_P = {}; for (const id in P) BASE_P[id] = canon(corePerson(P[id]));
  BASE_F = {}; for (const f of F) BASE_F[f.id] = canon(coreFam(f));
}
function cloudQueue() { clearTimeout(cloudTimer); cloudTimer = setTimeout(cloudSync, 800); setStatus("Є зміни…"); }
async function cloudSync() {
  const db = window.claude && await window.claude.use("db");
  if (!db) { setStatus("Немає зв'язку з хмарою — правка лише на цьому екрані", true); return; }
  const ops = [];
  for (const id in P) {
    const j = canon(corePerson(P[id]));
    if (j !== (SENT["p_" + id] ?? BASE_P[id])) ops.push(["p_" + id, { kind: "p", id, isNew: !(id in BASE_P), data: JSON.parse(j), ts: Date.now() }, j]);
  }
  for (const f of F) {
    const j = canon(coreFam(f));
    if (j !== (SENT["f_" + f.id] ?? BASE_F[f.id])) ops.push(["f_" + f.id, { kind: "f", id: f.id, isNew: !(f.id in BASE_F), data: JSON.parse(j), ts: Date.now() }, j]);
  }
  try {
    for (const [key, doc, j] of ops) { const old = SENT[key]; SENT[key] = j; MINE.add(key + j); try { await db.doc("edits/" + key).set(doc); } catch (e) { SENT[key] = old; throw e; } }
    setStatus("Збережено · " + new Date().toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }));
  } catch (e) { setStatus("Не збережено: " + e.message, true); }
}
function cloudApply(docs) {
  let changed = false;
  for (const d of docs) {
    if (d.ts && d.ts <= (DATA.synced || 0)) continue; // вже перенесено на компʼютер і є у знімку
    if (d.kind === "p") {
      const key = "p_" + d.id, j = canon(d.data);
      if (SENT[key] === j || MINE.has(key + j)) continue;
      const p = P[d.id] = P[d.id] || { id: d.id, latin: "", sources: {}, dossier: { notes: "", memories: [], photos: [], documents: [], sections: [] } };
      const { notes, memories, ...rest } = d.data;
      Object.assign(p, rest); p.dossier.notes = notes; p.dossier.memories = memories;
      SENT[key] = canon(corePerson(p)); changed = true;
    } else if (d.kind === "f") {
      const key = "f_" + d.id, j = canon(d.data);
      if (SENT[key] === j || MINE.has(key + j)) continue;
      const f = F.find((x) => x.id === d.id);
      if (f) { f.partners = d.data.partners; f.children = d.data.children; } else F.push({ id: d.id, ...d.data });
      SENT[key] = j; changed = true;
    }
  }
  if (changed) { buildIndex(); layout(); render(); }
}
async function cloudStart() {
  cloudBase();
  const db = window.claude && await window.claude.use("db");
  if (!db) return;
  db.collection("edits").onSnapshot((snap) => cloudApply(snap.docs.map((x) => x.data())), () => {});
}

/* ---------- імпорт підготовлених змін (imports/index.json у папці даних) ---------- */
async function applyImports() {
  if (STATIC) return 0;
  let list;
  try { const r = await fetch("/photos/imports/index.json?t=" + Date.now(), { cache: "no-store" }); if (!r.ok) return 0; list = await r.json(); }
  catch (e) { return 0; }
  const done = DATA.imports_applied = DATA.imports_applied || [];
  let n = 0;
  for (const name of list || []) {
    if (done.includes(name)) continue;
    try {
      const r = await fetch("/photos/imports/" + encodeURIComponent(name) + "?t=" + Date.now(), { cache: "no-store" });
      const imp = await r.json();
      for (const [id, p] of Object.entries(imp.people || {})) if (!P[id]) {
        p.dossier = { notes: "", memories: [], photos: [], documents: [], sections: [], ...(p.dossier || {}) }; P[id] = p; n++;
      }
      for (const f of imp.families || []) {
        const ex = F.find((x) => x.id === f.id);
        if (ex) {
          for (const c of f.children || []) if (!ex.children.includes(c)) ex.children.push(c);
          for (const q of f.partners || []) if (!ex.partners.includes(q)) ex.partners.push(q);
        }
        else F.push({ partners: [], children: [], ...f });
      }
      for (const [id, docs] of Object.entries(imp.documents || {})) if (P[id])
        for (const d of docs) if (!P[id].dossier.documents.some((x) => x.file === d.file)) P[id].dossier.documents.push(d);
      for (const [id, txt] of Object.entries(imp.notes || {})) if (P[id] && !(P[id].dossier.notes || "").includes(txt))
        P[id].dossier.notes = (P[id].dossier.notes ? P[id].dossier.notes + "\n\n" : "") + txt;
      for (const [id, phs] of Object.entries(imp.photos || {})) if (P[id]) // нові фото: головне лише якщо фото ще не було
        for (const ph of phs) if (!P[id].dossier.photos.some((x) => x.file === ph.file)) P[id].dossier.photos.push(ph);
      for (const [id, ch] of Object.entries(imp.set || {})) { // точкові правки: лише якщо поле ще не змінили вручну
        const p = P[id]; if (!p) continue;
        for (const [k, v] of Object.entries(ch)) {
          if (k === "note") { if (!(p.dossier.notes || "").includes(v)) p.dossier.notes = (p.dossier.notes ? p.dossier.notes + "\n" : "") + v; continue; }
          if ((p[k] || "") === (v[0] || "")) p[k] = v[1];
        }
      }
      for (const [id, u] of Object.entries(imp.update_unverified || {})) { // лише неперевірені, лише порожні поля
        const p = P[id]; if (!p || !p.unverified) continue;
        if (u.surname && !p.surname) p.surname = u.surname;
        if (u.birth && !(p.birth && p.birth.date)) p.birth = { date: u.birth, place: (p.birth && p.birth.place) || "" };
        if (u.death && !(p.death && p.death.date)) p.death = { date: u.death, place: (p.death && p.death.place) || "" };
        if (u.living !== undefined) p.living = u.living;
        if (u.note && !(p.dossier.notes || "").includes(u.note)) p.dossier.notes = (p.dossier.notes ? p.dossier.notes + "\n" : "") + u.note;
      }
      done.push(name); n++;
    } catch (e) { setStatus("Не вдалося застосувати " + name + ": " + e.message, true); }
  }
  return n;
}
async function start() {
  setupUi();
  try {
    const r = await fetch(STATIC ? "data.json" : "/api/data");
    const j = STATIC ? { data: await r.json(), data_dir: "знімок для перегляду" } : await r.json();
    DATA = j.data; P = DATA.people; F = DATA.families;
    F.forEach((f, i) => (f.id = f.id || "F" + i));
    for (const id in P) { const d = P[id].dossier = P[id].dossier || {}; d.photos = d.photos || []; d.memories = d.memories || []; d.documents = d.documents || []; d.sections = d.sections || []; }
    S = { ...DEFAULTS, ...(DATA.settings || {}) };
    DATA.drawings = DATA.drawings || [];
    buildIndex();
    if (fillPatronymics() + squareCrops()) markDirty();
    if (await applyImports()) { buildIndex(); markDirty(); }
    if (STATIC) cloudStart();
    applySettingsUi(); layout(); render(); renderDrawings();
    lastSnap = JSON.stringify(DATA);
    centerOn(DATA.root, 0.85);
    setStatus(Object.keys(P).length + " людей · дані: " + j.data_dir);
  } catch (e) {
    setStatus("Не вдалося завантажити дані: " + e.message, true);
  }
}
start();
