// Draw the distant ridges at device resolution without external image requests.
const canvas = document.querySelector("#landscape");
const ctx = canvas.getContext("2d");

function paint() {
  const scale = Math.min(devicePixelRatio, 2);
  const w = canvas.width = Math.round(canvas.clientWidth * scale);
  const h = canvas.height = Math.round(canvas.clientHeight * scale);
  const sky = ctx.createLinearGradient(0, 0, 0, h);
  for (const [offset, color] of [[0, "#faf9f1"], [.38, "#fcf5e5"], [.69, "#ffdda7"], [.8, "#f5d7aa"], [1, "#81a79a"]]) {
    sky.addColorStop(offset, color);
  }
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, w, h);
  const sun = w * .79;
  const radius = Math.min(w, h) * .066;
  ctx.fillStyle = "#fff8ce";
  ctx.beginPath();
  ctx.arc(sun, h * .54, radius, 0, Math.PI * 2);
  ctx.fill();
  let seed = 77;
  function random() {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  }
  const colors = ["#ead2ad", "#dec097", "#a9ac94", "#74978a", "#47766d", "#23544d"];
  colors.forEach((color, layer) => {
    ctx.fillStyle = color;
    ctx.beginPath();
    const shore = h * (.74 + layer * .036);
    ctx.moveTo(0, shore);
    let noise = 0;
    for (let x = 0; x < w; x += 2) {
      const t = x / w;
      const edge = Math.abs(t * 2 - 1);
      noise = noise * .91 + (random() - .5) * 3;
      const ridge = .68 + layer * .08 - edge * (.24 + .018 * layer)
          + .045 * Math.sin(t * 12 + layer * 3) + .014 * Math.sin(t * 43 + layer);
      ctx.lineTo(x, Math.min(shore, ridge * h + noise));
    }
    ctx.lineTo(w, shore);
    ctx.fill();
  });
  for (let i = 0; i < 1100; i++) {
    const x = random() * w;
    const y = h * (.745 + random() * .255);
    ctx.fillStyle = Math.abs(x - sun) < radius ? "#fff6c24d" : "#ffffff21";
    ctx.fillRect(x, y, random() * w * .055, scale);
  }
}
new ResizeObserver(paint).observe(canvas);
