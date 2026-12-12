// Only source fields belong here. normalize() also carries AI-generated briefs.
function timelineArticle(row) {
  if (row.kind !== "article") return null;
  const source = row.linked_article || row;
  const title = source.title?.trim() || "";
  const intro = row.article_intro?.trim() || "";
  const opening = source.post_body?.trim() || "";
  const description = source.post_description?.trim() || "";
  const key = text => text.replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/\s+/g, "").replace(/(?:…+|\.{3,})$/, "");
  const original = key(intro);
  const shell = !row.article_blocks && row.article_url && !row.post_body && !row.post_description;
  // Some previews repeat the title, the first paragraph or a bare article URL.
  const speech = original && intro !== row.article_url && original !== key(title) &&
    ![opening, description].some(text => key(text).startsWith(original)) ? intro : "";
  if (shell && !row.linked_article && (!title || title === intro || title === "X 文章")) {
    return { speech: intro, unavailable: true };
  }
  const excerpt = [description, opening].map(text => {
    if (title && text.startsWith(title)) text = text.slice(title.length).replace(/^[\s:：—-]+/, "");
    if (speech && text.startsWith(speech)) text = text.slice(speech.length).trim();
    return key(text) === key(speech) || key(text) === key(title) ? "" : text;
  }).find(Boolean);
  return { id: source.id, title, excerpt, speech, cover: source.cover || source.preview_image };
}

function articleHref(id, from, owner) {
  return researchHref(id, from) + (id === owner ? "" : "&owner=" + encodeURIComponent(owner));
}

// On a return, don't briefly rebuild the illustrated layout of an image
// that just failed. Allow transient failures to retry on later visits.
const unavailableCovers = new Map();
function unavailableArticleCover(image) {
  if (unavailableCovers.size >= 128) unavailableCovers.delete(unavailableCovers.keys().next().value);
  unavailableCovers.set(image.getAttribute("src"), performance.now() + 60000);
  image.closest(".timeline-article")?.classList.remove("illustrated");
  image.parentElement?.remove();
}

function articleCard(article, from, owner) {
  const {id, title, excerpt} = article;
  const cover = unavailableCovers.get(article.cover) > performance.now() ? null : article.cover;
  const url = articleHref(id, from, owner);
  const tint = articleTints.get(cover);
  return `<a class="timeline-article${cover ? " illustrated" : ""}" href="${esc(url)}"
    onclick="postQueue('${from}')" ${tint ? `style="${tint}"` : ""}>
    ${cover ? `<div class="article-art"><img loading="lazy" decoding="async" src="${esc(cover)}" alt=""
      onload="tintArticle(this)" onerror="unavailableArticleCover(this)"></div>` : ""}
    <div class="article-caption">${title ? `<h3>${esc(title)}</h3>` : ""}
      ${excerpt ? `<p>${esc(Array.from(excerpt.slice(0, 600)).slice(0, 280).join(""))}</p>` : ""}</div>
  </a>`;
}

const articleTints = new Map();
function tintArticle(image) {
  const key = image.getAttribute("src");
  const card = image.closest(".timeline-article");
  if (!card) return;
  if (!articleTints.has(key)) {
    // Sample the lower band of the visible object-fit:cover crop. Quantized
    // clusters keep small bright highlights from washing out dark photographs.
    const canvas = document.createElement("canvas");
    canvas.width = 48;
    canvas.height = 12;
    const ctx = canvas.getContext("2d");
    const width = image.naturalWidth, height = image.naturalHeight;
    const scale = Math.min(width / (image.clientWidth || 3), height / (image.clientHeight || 1));
    const w = scale * (image.clientWidth || 3), h = scale * (image.clientHeight || 1);
    let pixels;
    try {
      ctx.drawImage(image, (width-w)/2, (height-h)/2 + h*.64, w, h*.34, 0, 0, 48, 12);
      pixels = ctx.getImageData(0, 0, 48, 12).data;
    } catch {
      // Cross-origin covers remain visible over the theme's opaque surface.
      return;
    }
    const bins = new Map();
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i+3] < 160) continue;
      const bucket = (pixels[i] >> 5) * 64 + (pixels[i+1] >> 5) * 8 + (pixels[i+2] >> 5);
      const bin = bins.get(bucket) || [0,0,0,0];
      for (let c = 0; c < 3; c++) bin[c] += pixels[i+c];
      bin[3]++;
      bins.set(bucket, bin);
    }
    const main = [...bins.values()].sort((a,b) => b[3]-a[3])[0];
    if (!main) return;
    const rgb = main.slice(0,3).map(v => v / main[3]);
    const gray = rgb.reduce((a,b) => a+b) / 3;
    const fill = rgb.map(v => Math.round(.72*v + .28*gray));
    const [r,g,b] = fill.map(v => v/255 <= .04045 ? v/3294.6 : ((v/255+.055)/1.055)**2.4);
    const lightness = .2126*r + .7152*g + .0722*b;
    const ink = lightness > .179 ? "black" : "white";
    if (articleTints.size >= 256) articleTints.delete(articleTints.keys().next().value);
    articleTints.set(key, `--paper:rgb(${fill.join(" ")});--ink:${ink};--secondary:${lightness < .09 || lightness > .4 ? ".8" : "1"}`);
  }
  card.style.cssText = articleTints.get(key);
}
