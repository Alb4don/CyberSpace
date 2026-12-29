const COLORS = {
  ground: "#2b0503",
  line: "#360805",
  tick: "#7a1f12",
  dim: "#6d1a0e",
  mid: "#b83420",
  lit: "#ff5a36",
  hot: "#ffe3cf",
};
const SYMBOLS = ["#6d1a0e", "#962a19", "#c93c22", "#ff5a36"];

export class Viewport {
  constructor(canvas, onSelect) {
    this.canvas = canvas;
    this.context = canvas.getContext("2d");
    this.onSelect = onSelect;
    this.places = new Map();
    this.view = null;
    this.selected = null;
    this.animation = 0;
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    canvas.addEventListener("click", (event) => this.pick(event));
    canvas.addEventListener("mousemove", (event) => {
      canvas.style.cursor = this.nodeAt(event) ? "pointer" : "default";
    });
    new ResizeObserver(() => this.resize()).observe(canvas);
    document.fonts.load('8px "Silkscreen"').then(() => this.draw(1), () => {});
  }

  resize() {
    const { clientWidth, clientHeight } = this.canvas;
    if (!clientWidth) return;
    this.scale = clientWidth >= 560 ? 2 : 1.5;
    const width = Math.round(clientWidth / this.scale);
    const height = Math.round(clientHeight / this.scale);
    if (width !== this.canvas.width || height !== this.canvas.height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
    this.draw(1);
  }

  show(frame, previous, options) {
    this.view = { frame, previous, ...options };
    cancelAnimationFrame(this.animation);
    if (!previous || !options.duration || this.still.matches) {
      this.draw(1);
      return;
    }
    const began = performance.now();
    const tick = (now) => {
      const progress = Math.min(1, Math.max(0, (now - began) / options.duration));
      this.draw(progress);
      if (progress < 1) this.animation = requestAnimationFrame(tick);
    };
    this.animation = requestAnimationFrame(tick);
  }

  clear() {
    cancelAnimationFrame(this.animation);
    this.view = null;
    this.selected = null;
    this.draw(1);
  }

  nodeAt(event) {
    const box = this.canvas.getBoundingClientRect();
    const x = ((event.clientX - box.left) / box.width) * this.canvas.width;
    const y = ((event.clientY - box.top) / box.height) * this.canvas.height;
    let best = null;
    let reach = 16;
    for (const [name, place] of this.places) {
      const distance = Math.hypot(place.x - x, place.y - y);
      if (distance < reach) {
        reach = distance;
        best = name;
      }
    }
    return best;
  }

  pick(event) {
    if (!this.view) return;
    const name = this.nodeAt(event);
    this.onSelect(name === this.selected ? null : name);
  }

  layout(nodes) {
    const { width, height } = this.canvas;
    const points = nodes.map(([name, x, y, z]) => [name, x + 0.25 * z, y + 0.15 * z]);
    const xs = points.map((point) => point[1]);
    const ys = points.map((point) => point[2]);
    const [left, right, low, high] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const margin = { x: Math.min(54, width * 0.17), top: 48, bottom: 34 };
    this.places = new Map(
      points.map(([name, x, y]) => [
        name,
        {
          x: Math.round(right > left ? margin.x + ((x - left) / (right - left)) * (width - 2 * margin.x) : width / 2),
          y: Math.round(
            high > low ? margin.top + ((high - y) / (high - low)) * (height - margin.top - margin.bottom) : height / 2,
          ),
        },
      ]),
    );
  }

  draw(progress) {
    const { context: pen, canvas } = this;
    const { width, height } = canvas;
    pen.fillStyle = COLORS.ground;
    pen.fillRect(0, 0, width, height);
    pen.fillStyle = COLORS.line;
    for (let y = 0; y < height; y += 2) pen.fillRect(0, y, width, 1);
    pen.fillStyle = COLORS.tick;
    for (let x = 10; x < width; x += 10) pen.fillRect(x, height - (x % 50 ? 3 : 6), 1, 6);
    for (let y = 10; y < height; y += 10) pen.fillRect(width - (y % 50 ? 3 : 6), y, 6, 1);
    if (!this.view) return;
    this.layout(this.view.frame.nodes);
    this.drawLinks(pen);
    this.drawNodes(pen);
    this.drawUnits(pen, progress);
    this.drawStatus(pen);
  }

  drawLinks(pen) {
    const { frame, truth } = this.view;
    const accepted = new Set();
    for (const { path } of frame.paths) {
      path.slice(1).forEach((node, index) => accepted.add(`${path[index]}\n${node}`));
    }
    frame.beliefs.forEach(([source, destination, , belief], index) => {
      const from = this.places.get(source);
      const to = this.places.get(destination);
      const onPath = accepted.has(`${source}\n${destination}`);
      pen.strokeStyle = onPath ? COLORS.hot : SYMBOLS[Math.min(3, Math.floor(belief * 4))];
      pen.lineWidth = onPath ? 3 : 1;
      pen.setLineDash(belief < 0.5 && !onPath ? [2, 4] : []);
      pen.beginPath();
      pen.moveTo(from.x + 0.5, from.y + 0.5);
      pen.lineTo(to.x + 0.5, to.y + 0.5);
      pen.stroke();
      pen.setLineDash([]);
      const reach = Math.hypot(to.x - from.x, to.y - from.y) || 1;
      const [ux, uy] = [(to.x - from.x) / reach, (to.y - from.y) / reach];
      const tip = { x: to.x - ux * 9, y: to.y - uy * 9 };
      pen.fillStyle = pen.strokeStyle;
      pen.beginPath();
      pen.moveTo(tip.x, tip.y);
      pen.lineTo(tip.x - ux * 7 - uy * 4, tip.y - uy * 7 + ux * 4);
      pen.lineTo(tip.x - ux * 7 + uy * 4, tip.y - uy * 7 - ux * 4);
      pen.fill();
      if (truth && frame.passable[index] !== belief >= 0.5) {
        const x = Math.round((from.x + to.x) / 2);
        const y = Math.round((from.y + to.y) / 2);
        pen.strokeStyle = "#fff";
        pen.lineWidth = 2;
        pen.beginPath();
        pen.moveTo(x - 5, y - 5);
        pen.lineTo(x + 5, y + 5);
        pen.moveTo(x + 5, y - 5);
        pen.lineTo(x - 5, y + 5);
        pen.stroke();
      }
    });
  }

  drawNodes(pen) {
    const { frame, truth } = this.view;
    const labelled = frame.nodes.length <= 24;
    for (const [name, , , , target, active] of frame.nodes) {
      const { x, y } = this.places.get(name);
      const down = truth && !active;
      pen.fillStyle = COLORS.ground;
      pen.fillRect(x - 6, y - 6, 13, 13);
      pen.fillStyle = down ? COLORS.dim : COLORS.lit;
      pen.fillRect(x - 4, y - 4, 9, 9);
      if (down) {
        pen.fillStyle = COLORS.ground;
        pen.fillRect(x - 3, y - 3, 7, 7);
      }
      if (target) this.brackets(pen, x, y, 12, COLORS.hot);
      if (name === this.selected) this.brackets(pen, x, y, 16, "#fff");
      if (labelled || target || name === this.selected) {
        const text = name.length > 14 ? `${name.slice(0, 13)}.` : name;
        this.text(pen, text, x, y + 15, COLORS.hot, "center", true);
      }
    }
  }

  brackets(pen, x, y, size, color) {
    pen.fillStyle = color;
    for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
      pen.fillRect(x + sx * size - (sx > 0 ? 4 : 0), y + sy * size, 5, 1);
      pen.fillRect(x + sx * size, y + sy * size - (sy > 0 ? 4 : 0), 1, 5);
    }
  }

  drawUnits(pen, progress) {
    const { frame, previous } = this.view;
    const slots = (agents) => {
      const used = new Map();
      return agents.map((node) => {
        const slot = used.get(node) ?? 0;
        used.set(node, slot + 1);
        const place = this.places.get(node);
        return { x: place.x - 18 + (slot % 4) * 12, y: place.y - 26 - Math.floor(slot / 4) * 12 };
      });
    };
    const now = slots(frame.agents);
    const before = previous ? slots(previous.agents) : now;
    now.forEach((place, index) => {
      const from = before[index] ?? place;
      const x = Math.round(from.x + (place.x - from.x) * progress);
      const y = Math.round(from.y + (place.y - from.y) * progress);
      const doubted = (frame.trust[index] ?? 1) < 0.6;
      pen.fillStyle = COLORS.hot;
      pen.fillRect(x, y, 11, 11);
      if (doubted) {
        pen.fillStyle = COLORS.ground;
        pen.fillRect(x + 1, y + 1, 9, 9);
      }
      this.text(pen, String(index + 1), x + 6, y + 2, doubted ? COLORS.hot : COLORS.ground, "center");
    });
  }

  drawStatus(pen) {
    const { frame } = this.view;
    const count = (kind) => frame.messages.filter((message) => message.kind === kind).length;
    this.text(pen, `Step ${frame.step}/${frame.total}`, 8, 7, COLORS.hot, "left");
    this.text(pen, `Readings ${frame.expanded}`, 8, 17, COLORS.lit, "left");
    this.text(pen, `Paths ${frame.paths.length}`, this.canvas.width - 10, 7, COLORS.hot, "right");
    if (count("challenge")) {
      this.text(pen, `Disputes ${count("challenge")}`, this.canvas.width - 10, 17, COLORS.lit, "right");
    }
  }

  text(pen, value, x, y, color, align, backed = false) {
    pen.font = '8px "Silkscreen", monospace';
    pen.textAlign = "left";
    pen.textBaseline = "top";
    const size = pen.measureText(value).width;
    const left = Math.round(align === "center" ? x - size / 2 : align === "right" ? x - size : x);
    if (backed) {
      pen.fillStyle = COLORS.ground;
      pen.fillRect(left - 2, y - 1, Math.ceil(size) + 3, 10);
    }
    pen.fillStyle = color;
    pen.fillText(value, left, y);
  }
}
