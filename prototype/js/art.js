// 封面占位：SVG 风景画。正式实现换成真实封面，这里只为还原稿件的电影感
const SCENES = {
  dusk:   { sky: ["#2b2f45", "#a8667a", "#f2b37a"], sun: "#ffd9a0", ridge: ["#5a4a5e", "#3a3448", "#211f2c"], sunY: .58 },
  dawn:   { sky: ["#3c4a63", "#c9908a", "#f6cfa0"], sun: "#fff0cf", ridge: ["#6e6a7d", "#4a4a5e", "#2a2b38"], sunY: .62 },
  sea:    { sky: ["#6f93b8", "#a9c3d8", "#e9d9c2"], sun: "#fff6e3", ridge: ["#4f7391", "#355a78", "#24435d"], sunY: .5, sea: true },
  forest: { sky: ["#2f3b33", "#6f8566", "#d8c79a"], sun: "#f4e3b0", ridge: ["#4d6150", "#33453a", "#1e2b23"], sunY: .55 },
  night:  { sky: ["#0f1626", "#22304d", "#4a5a7c"], sun: "#e9eefc", ridge: ["#2a3550", "#1c2540", "#11182b"], sunY: .32 },
  room:   { room: true, wall: ["#3a2c22", "#7a5638", "#d79a5c"], light: "#ffd59a" },
  desk:   { room: true, wall: ["#2a2a2c", "#5d5246", "#c4a27a"], light: "#f5dfba" },
};

function ridge(w, h, base, amp, seed, freq) {
  let d = `M0 ${h}`;
  for (let x = 0; x <= w; x += w / 40) {
    const y = base + Math.sin(x / w * freq + seed) * amp + Math.sin(x / w * freq * 2.7 + seed * 1.9) * amp * .45;
    d += ` L${x.toFixed(1)} ${y.toFixed(1)}`;
  }
  return d + ` L${w} ${h}Z`;
}

function artSVG(scene = "dusk", seed = 1, w = 800, h = 450) {
  const s = SCENES[scene] || SCENES.dusk;
  if (s.room) {
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid slice">
      <defs><linearGradient id="w" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${s.wall[0]}"/><stop offset=".6" stop-color="${s.wall[1]}"/><stop offset="1" stop-color="${s.wall[2]}"/></linearGradient>
      <radialGradient id="l" cx=".72" cy=".38" r=".55"><stop offset="0" stop-color="${s.light}" stop-opacity=".85"/><stop offset="1" stop-color="${s.light}" stop-opacity="0"/></radialGradient></defs>
      <rect width="${w}" height="${h}" fill="url(#w)"/>
      <path d="M${w * .52} 0 L${w * .9} 0 L${w * .78} ${h * .72} L${w * .4} ${h * .72}Z" fill="url(#l)" opacity=".7"/>
      <rect y="${h * .72}" width="${w}" height="${h * .28}" fill="${s.wall[0]}" opacity=".85"/>
      <rect x="${w * .18 + seed * 20}" y="${h * .58}" width="${w * .12}" height="${h * .14}" rx="6" fill="${s.wall[0]}" opacity=".9"/>
      <circle cx="${w * .24 + seed * 20}" cy="${h * .5}" r="${h * .1}" fill="#3d5a3a" opacity=".85"/></svg>`;
  }
  const sx = w * (.55 + Math.sin(seed) * .2), sy = h * s.sunY;
  const water = s.sea ? `<rect y="${h * .62}" width="${w}" height="${h * .38}" fill="${s.ridge[1]}"/><ellipse cx="${sx}" cy="${h * .7}" rx="${w * .05}" ry="${h * .1}" fill="${s.sun}" opacity=".35"/>` : "";
  const ridges = s.sea
    ? `<path d="${ridge(w, h, h * .6, h * .05, seed, 3)}" fill="${s.ridge[0]}" opacity=".9" transform="translate(${-w * .55} 0)"/>`
    : s.ridge.map((c, i) => `<path d="${ridge(w, h, h * (.55 + i * .1), h * (.06 + i * .02), seed + i * 2, 4 + i * 2)}" fill="${c}"/>`).join("");
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid slice">
    <defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${s.sky[0]}"/><stop offset=".6" stop-color="${s.sky[1]}"/><stop offset="1" stop-color="${s.sky[2]}"/></linearGradient>
    <radialGradient id="g" cx="${sx / w}" cy="${sy / h}" r=".35"><stop offset="0" stop-color="${s.sun}" stop-opacity=".9"/><stop offset="1" stop-color="${s.sun}" stop-opacity="0"/></radialGradient></defs>
    <rect width="${w}" height="${h}" fill="url(#s)"/><rect width="${w}" height="${h}" fill="url(#g)"/>
    <circle cx="${sx}" cy="${sy}" r="${h * .045}" fill="${s.sun}"/>${water}${ridges}
    <rect width="${w}" height="${h}" fill="#000" opacity=".06"/></svg>`;
}
const artURL = (scene, seed, w, h) => `url('data:image/svg+xml;utf8,${encodeURIComponent(artSVG(scene, seed, w, h))}')`;
