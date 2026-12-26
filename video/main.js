// Zaman cizelgesini (timeline.json) kare kare cizer. frame(i) -> JPEG (data URL).
const W = 1080, H = 1920, out = document.getElementById('out'), g2 = out.getContext('2d', {alpha: false});
let photo = null, D, R, cam, cur = -1, S = null;
const T0 = .2; // altin panel gecisinin yari suresi

async function setup(data) {
  D = data; L = T[D.lang] || T.tr;
  const probe = 'AaĞğİıŞşÇçÖöÜü→✓';
  await Promise.all([500, 700, 800].map(w => document.fonts.load(`${w} 40px P`, probe)));
  if (D.photo) { const im = new Image(); im.src = D.photo; try { await im.decode(); photo = im; } catch (e) { console.log('foto acilamadi'); } }
  R = new THREE.WebGLRenderer({antialias: true, preserveDrawingBuffer: true});
  R.setPixelRatio(1); R.setSize(720, 1280, false); R.shadowMap.enabled = true; R.shadowMap.type = THREE.PCFShadowMap;
  R.toneMapping = THREE.ACESFilmicToneMapping; R.toneMappingExposure = 1.12;
  cam = new THREE.PerspectiveCamera(38, 9 / 16, .1, 60);
  return Math.ceil(D.duration * D.fps);
}

function build(sc) {
  const set = SETS[sc.set] || SETS.office, b = set(), scene = new THREE.Scene();
  scene.background = new THREE.Color(b.bg); if (b.fog) scene.fog = new THREE.Fog(b.bg, 9, 20);
  scene.add(b.g, new THREE.HemisphereLight('#ffffff', '#6b5a70', 1.55));
  const k = new THREE.DirectionalLight(b.key, 2.5); k.position.set(-2.6, 5.5, 5); k.castShadow = true; k.shadow.mapSize.set(1024, 1024); k.shadow.radius = 4; k.shadow.bias = -.0006; k.shadow.normalBias = .03;
  Object.assign(k.shadow.camera, {left: -4, right: 4, top: 5, bottom: -3, near: .5, far: 16}); scene.add(k);
  const items = [], who = sc.character !== 'none' ? person(sc.character) : null;
  if (who) { who.position.set(-.88, 0, .35); who.scale.setScalar(1.08); scene.add(who); }
  const slots = who ? [[.78, 0, .1, 1], [.85, 2.2, .1, .4]] : (sc.objects.length > 1 ? [[-.1, 0, .2, 1.12], [.95, 2.22, .2, .42]] : [[0, 0, .2, 1.45]]);
  const dur = sc.end - sc.start;
  sc.objects.slice(0, sc.i === 0 ? 1 : 2).forEach((n, i) => { const f = OBJECTS[n]; if (!f) return; const o = f(sc.screen), [x, y, z, s] = slots[i], w = grp(o); w.position.set(x, y, z); scene.add(w); items.push({o, w, s, y, at: i ? Math.min(dur * .45, 3) : .22, fl: i}); });
  return {scene, who, items, fx: effect(scene, sc.effect), sc};
}
function effect(scene, kind) {
  if (!kind || kind === 'none') return null;
  const n = 46, a = []; for (let i = 0; i < n; i++) { const c = [C.gold, C.red, C.violet, C.teal, C.white][i % 5]; const o = kind === 'coins' ? rot(cyl(.1, .1, .035, M(C.gold, {metalness: .3})), 1.2) : kind === 'stars' ? star(.09, glow(C.gold, .6)) : kind === 'rain' ? cap(.012, .22, glow('#a9c8ff', .3)) : box(.1, .06, .015, c, 0, 0, 0, .005); o.castShadow = false; scene.add(o); a.push(o); }
  return t => a.forEach((o, i) => { const sp = kind === 'rain' ? 5 : 1.2 + (i % 5) * .22, d = (i * .137) % 1 * (kind === 'rain' ? 1 : 2.2), q = t - .5 - d; o.visible = q > 0; const y = 4.4 - (q * sp) % 4.4; o.position.set(-1.9 + (i * 61 % 100) * .038 + Math.sin(q * 2 + i) * .1, y, -1.2 + (i * 29 % 100) * .025); if (kind !== 'rain') o.rotation.set(q * 3 + i, q * 2, i); });
}

function wrap(words, font, max) { g2.font = font; const ls = [[]]; let w = 0; for (const x of words) { const m = g2.measureText((x.w ?? x) + ' ').width; if (w + m > max && ls.at(-1).length) { ls.push([]); w = 0; } ls.at(-1).push(x); w += m; } return ls; }
function pop(x, y, k, f) { if (k <= 0) return; g2.save(); g2.translate(x, y); g2.scale(k, k); f(); g2.restore(); }
function pill(text, x, y, k, bg, fg, size = 54) {
  const ls = wrap(text.split(' '), `800 ${size}px P`, 780).map(l => l.join(' ')); const w = Math.max(...ls.map(l => g2.measureText(l).width)) + 76, h = ls.length * size * 1.25 + 40;
  pop(x, y, k, () => { g2.shadowColor = '#0006'; g2.shadowBlur = 24; g2.shadowOffsetY = 10; rr(g2, -w / 2, -h / 2, w, h, 30, bg); g2.shadowColor = 'transparent'; ls.forEach((l, i) => tx(g2, l, 0, (i - (ls.length - 1) / 2) * size * 1.25 + 3, size, fg, 800, 'center')); });
}
function bubble(text, x, y, k, t) {
  const size = 46, ls = wrap(text.split(' '), `700 ${size}px P`, 560).map(l => l.join(' ')); const w = Math.max(...ls.map(l => g2.measureText(l).width)) + 72, h = ls.length * 60 + 44; const cx = Math.max(w / 2 + 50, x + 40);
  let n = Math.floor(Math.max(0, t) * 26);
  pop(cx, y - h, k, () => { g2.shadowColor = '#0005'; g2.shadowBlur = 20; g2.shadowOffsetY = 8; rr(g2, -w / 2, 0, w, h, 34, '#fff'); g2.shadowColor = 'transparent'; g2.beginPath(); g2.moveTo(x - cx - 20, h - 4); g2.lineTo(x - cx + 34, h - 4); g2.lineTo(x - cx - 4, h + 42); g2.fill(); ls.forEach((l, i) => { const s = l.slice(0, n); n -= l.length; if (s) tx(g2, s, -w / 2 + 36, 22 + 30 + i * 60, size, '#1b1b22', 700); }); });
}
function captions(sc, t) {
  const ws = sc.words; if (!ws.length) return; let c = ws.findIndex(c => t < c.e); if (c < 0) c = ws.length - 1; if (t > ws.at(-1).e + .35) return;
  // en fazla 4 kelimelik, noktalamada bolunen gruplar
  let g = [], G = []; ws.forEach((w, i) => { g.push(i); const len = g.reduce((a, j) => a + ws[j].w.length + 1, 0), nx = ws[i + 1]?.w.length ?? 0; if (g.length >= 4 || len + nx > 30 || /[.!?]$/.test(w.w) || (g.length > 1 && /[,:;]$/.test(w.w)) || i === ws.length - 1) { G.push(g); g = []; } });
  const k = G.find(q => q.includes(c)), ls = wrap(k.map(i => ({...ws[i], i})), '800 66px P', 860);
  g2.lineJoin = 'round'; ls.forEach((l, r) => { g2.font = '800 66px P'; const sp = g2.measureText(' ').width, tot = l.reduce((a, w) => a + g2.measureText(w.w).width, 0) + sp * (l.length - 1); let x = W / 2 - tot / 2; const y = 1385 + r * 84;
    l.forEach(w => { const m = g2.measureText(w.w).width; g2.textAlign = 'left'; g2.textBaseline = 'middle'; g2.lineWidth = 14; g2.strokeStyle = '#000000b0'; g2.strokeText(w.w, x, y); g2.fillStyle = w.i === c && t >= w.s - .03 ? C.pill : '#fff'; g2.fillText(w.w, x, y); x += m + sp; }); });
}
function header() { tx(g2, D.brand.handle, 70, 190, 34, '#fff', 700); g2.font = '800 30px P'; const w = g2.measureText(D.brand.tag).width + 40; rr(g2, W - 70 - w, 164, w, 52, 14, C.pill); tx(g2, D.brand.tag, W - 70 - w / 2, 192, 30, '#15151c', 800, 'center'); }
function shot(sc, t) {
  const u = t - sc.start, dur = sc.end - sc.start, p = Math.min(1, u / dur), side = sc.i % 2 ? 1 : -1;
  if (S.who) S.who.userData.update(u, sc.pose, sc.bubble && u > .6 && u < 2.6);
  S.items.forEach(({o, w, s, y, at, fl}) => { const k = back((u - at) / .5); w.scale.setScalar(Math.max(.001, k * s)); w.position.y = y + (fl ? Math.sin(u * 2) * .06 : 0); o.userData.update?.(u - at); });
  S.fx?.(u);
  const a = side * (.16 - p * .26), z = 9.1 - ease(p) * .75; cam.position.set(Math.sin(a) * z, 2.05 + (1 - ease(u / .9)) * .35, Math.cos(a) * z); cam.lookAt(0, .72, 0);
  R.render(S.scene, cam); g2.imageSmoothingQuality = 'high'; g2.drawImage(R.domElement, 0, 0, W, H);
  let gr = g2.createLinearGradient(0, 1150, 0, H); gr.addColorStop(0, '#0000'); gr.addColorStop(.35, '#0000004d'); gr.addColorStop(1, '#000000a6'); g2.fillStyle = gr; g2.fillRect(0, 1150, W, H - 1150);
  gr = g2.createLinearGradient(0, 0, 0, 330); gr.addColorStop(0, '#00000080'); gr.addColorStop(1, '#0000'); g2.fillStyle = gr; g2.fillRect(0, 0, W, 330);
  header();
  if (sc.i === 0) { const ls = wrap(D.hook.split(' '), '800 84px P', 900).map(l => l.join(' ')); const k = back((u + .25) / .45); ls.forEach((l, i) => pop(W / 2, 320 + i * 102, k, () => { g2.lineJoin = 'round'; g2.font = '800 84px P'; g2.textAlign = 'center'; g2.textBaseline = 'middle'; g2.lineWidth = 18; g2.strokeStyle = '#000000b0'; g2.strokeText(l, 0, 0); g2.fillStyle = i === ls.length - 1 ? C.pill : '#fff'; g2.fillText(l, 0, 0); })); }
  else if (sc.bubble && S.who) { const v = new THREE.Vector3(-.88, 2.18, .35).project(cam); bubble(sc.bubble, (v.x + 1) / 2 * W, (1 - v.y) / 2 * H - 40, back((u - .5) / .4), u - .7); }
  if (sc.label) pill(sc.label, W / 2, 1235, back((u - Math.min(1.3, dur * .3)) / .4), C.pill, '#15151c');
  captions(sc, t);
}
function outro(sc, t) {
  const u = t - sc.start; g2.fillStyle = '#141414'; g2.fillRect(0, 0, W, H); let gr = g2.createRadialGradient(W / 2, 680, 50, W / 2, 680, 900); gr.addColorStop(0, '#F2C94C3a'); gr.addColorStop(1, '#0000'); g2.fillStyle = gr; g2.fillRect(0, 0, W, H);
  S.who.userData.update(u, u > 1.6 ? 'cheer' : 'wave', false); cam.position.set(0, 1.5, 5.6); cam.lookAt(0, 1.05, 0); R.render(S.scene, cam);
  const k = back(u / .5); pop(W / 2, 640, k, () => { g2.beginPath(); g2.arc(0, 0, 250, 0, 7); g2.fillStyle = C.gold; g2.fill(); g2.save(); g2.beginPath(); g2.arc(0, 0, 234, 0, 7); g2.clip(); if (photo) { const m = Math.min(photo.width, photo.height); g2.imageSmoothingQuality = 'high'; g2.drawImage(photo, (photo.width - m) / 2, (photo.height - m) / 2, m, m, -234, -234, 468, 468); } else g2.drawImage(R.domElement, 0, 240, 720, 720, -234, -234, 468, 468); g2.restore(); });
  tx(g2, D.brand.handle, W / 2, 960, 64, '#fff', 800, 'center'); wrap(D.outro.line.split(' '), '500 44px P', 820).forEach((l, i) => tx(g2, l.join(' '), W / 2, 1045 + i * 58, 44, '#d9d9d9', 500, 'center'));
  const on = u > 1.6; pop(W / 2, 1220, back((u - .5) / .4) * (Math.abs(u - 1.62) < .09 ? .92 : 1), () => { rr(g2, -230, -52, 460, 104, 28, on ? '#3a3a44' : C.pill); tx(g2, on ? D.outro.following : D.outro.follow, 0, 3, 44, on ? '#fff' : '#15151c', 800, 'center'); });
  captions(sc, t);
}
function frame(i) {
  const t = i / D.fps; let k = D.scenes.findIndex(s => t < s.end); if (k < 0) k = D.scenes.length - 1; const sc = D.scenes[k]; sc.i = k;
  if (k !== cur) { S?.scene.traverse(o => o.geometry?.dispose()); S = build(sc.outro ? {set: 'studio', character: 'dev', objects: [], start: 0, end: 1, i: k} : sc); cur = k; if (sc.outro) S.who.position.set(0, 0, .35); }
  g2.shadowColor = 'transparent'; sc.outro ? outro(sc, t) : shot(sc, t);
  // sahne gecisi: marka renginde panel
  const a = sc.end - t, b = t - sc.start; let x = null; if (a < T0 && k < D.scenes.length - 1) x = W * (1 - ease(1 - a / T0)); else if (b < T0 && k > 0) x = -W * ease(b / T0);
  if (x !== null) { g2.fillStyle = C.gold; g2.beginPath(); g2.moveTo(x - 60, 0); g2.lineTo(x + W + 60, 0); g2.lineTo(x + W + 60, H); g2.lineTo(x - 60, H); g2.fill(); }
  return out.toDataURL('image/jpeg', .92);
}
