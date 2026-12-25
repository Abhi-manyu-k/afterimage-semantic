// The sky is painted here, apart from the page, so that no key ever waits for a cloud.
import { SkyPainter } from "./sky.js";

let painter, last;
const paint = () => { if (last) painter.paint(last.sky, last.light, last); };

/** Small pictures for stamps, sleeves and mornings are all made with the one brush. */
let small;
function pictures(list) {
  small ??= new SkyPainter(new OffscreenCanvas(1, 1));
  if (!small.gl) return list.map(() => null); // the page will make them
  return list.map(({ sky, light, w, h, detail, city, small: half }) => {
    if (small.canvas.width !== w || small.canvas.height !== h) Object.assign(small.canvas, { width: w, height: h });
    return small.paint(sky, light, { w, h, detail, city, small: half }) ? small.canvas.transferToImageBitmap() : null;
  });
}

onmessage = ({ data }) => {
  if (data.canvas) {
    const { canvas } = data;
    painter = new SkyPainter(canvas);
    canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
    canvas.addEventListener("webglcontextrestored", () => { painter = new SkyPainter(canvas); paint(); });
    if (!painter.gl) postMessage({ failed: true });
  } else if (data.sleep) {
    last = null;
    if (painter?.canvas) {
      painter.canvas.width = 1;
      painter.canvas.height = 1;
    }
  } else if (data.pictures) {
    const made = pictures(data.pictures);
    postMessage({ made, id: data.id }, made.filter(Boolean));
  } else {
    last = data;
    const { canvas } = painter;
    if (canvas.width !== data.w || canvas.height !== data.h) Object.assign(canvas, { width: data.w, height: data.h });
    paint();
    postMessage({ painted: true });
  }
};

let able = false;
try { able = Boolean(new OffscreenCanvas(1, 1).getContext("webgl")); } catch { /* the page will paint it */ }
postMessage({ able });
