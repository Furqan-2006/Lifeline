"use strict";

const byId = (id) => document.getElementById(id);
const run = JSON.parse(byId("run-data").textContent);
const canvas = byId("map");
const context = canvas.getContext("2d");
const timeline = byId("timeline");
const speed = byId("speed");
const play = byId("play");
const topology = byId("topology");
const dropFilter = byId("drop-filter");
const messageFilter = byId("message-filter");
const list = byId("message-list");
const details = byId("message-details");
const nodeNames = new Set(run.nodes.map((node) => node.name));
const neighbors = new Map();
let nextLink = 0;
let linkTime = -Infinity;
let time = run.start;
let playing = false;
let frame = 0;
let lastFrame = null;
let selected = null;
let selectedButton = null;
let points = new Map();

const formatTime = (t, precision = 2) => t == null ? "—" : `${t.toFixed(precision)} s`;
const number = new Intl.NumberFormat();

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function afterTime(rows, t) {
  let lo = 0;
  let hi = rows.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (rows[mid][0] <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function position(samples, t) {
  const hi = afterTime(samples, t);
  if (!hi) return samples[0].slice(1);
  if (hi === samples.length) return samples[hi - 1].slice(1);
  const [t0, x0, y0] = samples[hi - 1];
  const [t1, x1, y1] = samples[hi];
  const fraction = (t - t0) / (t1 - t0);
  return [x0 + (x1 - x0) * fraction, y0 + (y1 - y0) * fraction];
}

function updateNeighbors() {
  if (time < linkTime) {
    neighbors.clear();
    nextLink = 0;
  }
  while (nextLink < run.links.length && run.links[nextLink][0] <= time) {
    const [, node, peer, up] = run.links[nextLink++];
    const pair = [node, peer].sort();
    const key = JSON.stringify(pair);
    const sides = neighbors.get(key)?.sides ?? new Set();
    if (up) sides.add(node);
    else sides.delete(node);
    if (sides.size) neighbors.set(key, {pair, sides});
    else neighbors.delete(key);
  }
  linkTime = time;
}

function line(x1, y1, x2, y2, color, width = 1) {
  context.beginPath();
  context.moveTo(x1, y1);
  context.lineTo(x2, y2);
  context.strokeStyle = color;
  context.lineWidth = width;
  context.stroke();
}

function circle(x, y, radius, fill, stroke, width = 1) {
  context.beginPath();
  context.arc(x, y, radius, 0, Math.PI * 2);
  if (fill) {
    context.fillStyle = fill;
    context.fill();
  }
  if (stroke) {
    context.strokeStyle = stroke;
    context.lineWidth = width;
    context.stroke();
  }
}

function drawGrid(width, height) {
  const [east, north] = run.area;
  const scale = Math.min((width - 88) / east, (height - 56) / north);
  const left = (width - east * scale) / 2;
  const bottom = (height + north * scale) / 2;
  const x = (metres) => left + metres * scale;
  const y = (metres) => bottom - metres * scale;

  context.fillStyle = "#f4f9f6";
  context.fillRect(0, 0, width, height);
  context.fillStyle = "#eaf3ed";
  context.fillRect(left, y(north), east * scale, north * scale);
  context.font = "10px system-ui";
  for (let tick = 0; tick <= 4; tick++) {
    const metresX = east * tick / 4;
    const metresY = north * tick / 4;
    line(x(metresX), bottom, x(metresX), y(north), "#c9dbd1");
    line(left, y(metresY), x(east), y(metresY), "#c9dbd1");
    context.fillStyle = "#50645e";
    context.textAlign = "center";
    context.fillText(`${Math.round(metresX)} m`, x(metresX), bottom + 15);
    context.textAlign = "right";
    context.fillText(`${Math.round(metresY)} m`, left - 5, y(metresY) + 3);
  }

  points = new Map();
  for (const node of run.nodes) {
    if (!node.positions.length) continue;
    const [east, north] = position(node.positions, time);
    points.set(node.name, [x(east), y(north)]);
  }
}

function drawHops(window) {
  if (!selected) return;
  const {hops} = selected;
  const lastHop = afterTime(hops, time);
  const color = selected.type === "TEXT" ? "#047a92" : "#b7520b";
  for (let index = afterTime(hops, time - window); index < lastHop; index++) {
    const [stamp, tx, rx] = hops[index];
    if (!points.has(tx) || !points.has(rx)) continue;
    const [x1, y1] = points.get(tx);
    const [x2, y2] = points.get(rx);
    const age = (time - stamp) / window;
    const progress = Math.min(1, age * 2);
    context.globalAlpha = Math.max(.15, 1 - age);
    line(x1, y1, x2, y2, color, 2);
    circle(x1 + (x2 - x1) * progress, y1 + (y2 - y1) * progress, 4, color, "white");
  }
  context.globalAlpha = 1;
  for (const [stamp, node] of selected.deliveries) {
    if (stamp <= time && points.has(node)) circle(...points.get(node), 11, null, "#047a92", 2.5);
  }
  for (const [start, end, carrier] of selected.carries) {
    if (start <= time && time < end && points.has(carrier)) {
      circle(...points.get(carrier), 13, "#ffdc9655", "#9c5a13", 2);
    }
  }
}

function drawDrops(window) {
  const reason = dropFilter.value;
  if (reason === "off") return;
  const counts = new Map();
  const end = afterTime(run.drops, time);
  for (let index = afterTime(run.drops, time - window); index < end; index++) {
    const [, node, bucketReason, count] = run.drops[index];
    if (reason === "all" || reason === bucketReason) {
      counts.set(node, (counts.get(node) ?? 0) + count);
    }
  }
  for (const [node, count] of counts) {
    if (!points.has(node)) continue;
    const [x, y] = points.get(node);
    circle(x - 9, y + 11, 7, "#923d37", "white");
    context.font = "bold 9px system-ui";
    context.textAlign = "center";
    context.fillStyle = "white";
    context.fillText(count > 9 ? "9+" : count, x - 9, y + 14);
  }
}

function draw() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (width < 100 || height < 100) return;
  const pixelRatio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * pixelRatio);
  const pixelHeight = Math.round(height * pixelRatio);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
  drawGrid(width, height);
  updateNeighbors();
  if (topology.checked) {
    for (const {pair: [a, b], sides} of neighbors.values()) {
      if (points.has(a) && points.has(b)) {
        line(...points.get(a), ...points.get(b), sides.size === 2 ? "#94b5a9" : "#bfd1c8");
      }
    }
  }
  const eventWindow = Math.max(1.25, Number(speed.value));
  drawHops(eventWindow);
  for (const node of run.nodes) {
    if (!points.has(node.name)) continue;
    const [x, y] = points.get(node.name);
    if (node.role) {
      context.setLineDash([3, 2]);
      circle(x, y, 8, null, "#9c4238", 1.5);
      context.setLineDash([]);
    }
    if (node.node_class === 1) {
      context.save();
      context.translate(x, y);
      context.rotate(Math.PI / 4);
      context.fillStyle = "#434f9d";
      context.fillRect(-4.5, -4.5, 9, 9);
      context.restore();
    } else {
      circle(x, y, 4.5, "#15694f", "#fff", 1);
    }
    context.textAlign = "left";
    context.font = "600 11px system-ui";
    context.lineWidth = 3;
    context.strokeStyle = "#f4f9f6";
    context.strokeText(node.name, x + 9, y + 3);
    context.fillStyle = "#1b352f";
    context.fillText(node.name, x + 9, y + 3);
  }
  drawDrops(eventWindow);
}

function seek(t) {
  time = Math.max(run.start, Math.min(run.end, t));
  timeline.value = time;
  byId("time").value = formatTime(time);
  timeline.setAttribute("aria-valuetext", formatTime(time));
  byId("phase").textContent = time < 0 ? "Before start" : time > run.duration ? "After run" : "Run time";
  draw();
  const count = neighbors.size;
  byId("map-status").textContent = `${points.size} nodes · ${count} neighbor ${count === 1 ? "link" : "links"}`;
}

function tick(now) {
  if (lastFrame != null) seek(time + (now - lastFrame) / 1000 * Number(speed.value));
  lastFrame = now;
  if (time >= run.end) setPlaying(false);
  else frame = requestAnimationFrame(tick);
}

function setPlaying(on) {
  cancelAnimationFrame(frame);
  if (on && time >= run.end) seek(run.start);
  playing = on;
  play.textContent = playing ? "Pause" : "Play";
  lastFrame = null;
  if (playing) frame = requestAnimationFrame(tick);
}

function displayName(name) {
  if (!name) return "Unknown node";
  return nodeNames.has(name) ? name : `${name.slice(0, 8)}…`;
}

function route(message) {
  const source = displayName(message.sender);
  if (message.type === "TEXT") return `${source} → ${displayName(message.recipient)}`;
  return `${source} · ${message.status === "cancel" ? "Cancel" : "Beacon"}`;
}

function jumpButton(t, label = formatTime(t, 3)) {
  const button = element("button", label, "jump");
  button.type = "button";
  button.addEventListener("click", () => {
    setPlaying(false);
    seek(t);
  });
  return button;
}

function showDetails(message) {
  const {sent, deliveries, ack, hops, carries, outcome} = message;
  const facts = element("dl");
  function fact(label, value) {
    const description = element("dd");
    description.append(value);
    facts.append(element("dt", label), description);
  }
  fact("Sent", sent == null ? "Unrecorded" : jumpButton(sent));
  if (message.type === "TEXT") {
    fact("Delivered", deliveries.length ? jumpButton(deliveries[0][0]) : "Unrecorded");
    fact("ACK received", ack == null ? "Unrecorded" : jumpButton(ack));
    if (outcome) fact("Sender outcome", outcome);
  } else {
    fact("Delivered to", `${deliveries.length} nodes`);
  }
  fact("Recorded receptions", `${number.format(hops.length)}`);
  details.replaceChildren(element("h3", route(message)), element("p", message.mid, "message-id"), facts);
  if (message.type === "SOS" && deliveries.length) {
    const reached = element("ul", null, "delivery-list");
    for (const [stamp, node] of deliveries) {
      const item = element("li", `${node} `);
      item.append(jumpButton(stamp));
      reached.append(item);
    }
    details.append(reached);
  }
  if (carries.length) {
    details.append(element("p", "Store-and-forward waits"));
    const waits = element("ul", null, "carry-list");
    for (const [start, end, node] of carries) {
      const item = element("li", `${node} carried for ${formatTime(end - start, 1)} · `);
      item.append(jumpButton(start, formatTime(start)));
      waits.append(item);
    }
    details.append(waits);
  }
}

function showMessages() {
  const visible = run.messages.filter((message) => messageFilter.value === "all" || messageFilter.value === message.type);
  const rows = document.createDocumentFragment();
  for (const message of visible) {
    const button = element("button", null, "message-row");
    button.type = "button";
    button.setAttribute("aria-pressed", String(selected === message));
    button.title = message.mid;
    button.append(element("span", message.type, `message-type ${message.type.toLowerCase()}`),
      element("span", route(message), "message-route"), element("span", formatTime(message.sent), "message-time"));
    if (selected === message) selectedButton = button;
    button.addEventListener("click", () => {
      selectedButton?.setAttribute("aria-pressed", "false");
      selected = message;
      selectedButton = button;
      button.setAttribute("aria-pressed", "true");
      showDetails(message);
      seek((message.sent ?? message.hops[0]?.[0] ?? message.deliveries[0]?.[0] ?? run.start) - .35);
      setPlaying(true);
    });
    rows.append(button);
  }
  if (!visible.length) rows.append(element("div", "No messages in this view.", "empty-list"));
  list.replaceChildren(rows);
  byId("message-count").textContent = `${number.format(visible.length)} of ${number.format(run.messages.length)} messages`;
}

for (const [label, value] of [["Scenario", run.scenario], ["Variant", run.variant], ["Seed", run.seed], ["Duration", formatTime(run.duration, 0)]]) {
  const item = element("span", `${label} `);
  item.append(element("strong", value));
  byId("run-meta").append(item);
}

const counts = element("dl", null, "drop-counts");
let dropTotal = 0;
for (const [reason, count] of Object.entries(run.drop_counts)) {
  const option = element("option", reason);
  option.value = reason;
  dropFilter.append(option);
  counts.append(element("dt", reason), element("dd", number.format(count), "number"));
  dropTotal += count;
}
byId("drop-counts").replaceWith(counts);
byId("drop-total").textContent = `${number.format(dropTotal)} recorded`;
dropFilter.disabled = dropTotal === 0;
byId("role-legend").hidden = !run.nodes.some((node) => node.role);

timeline.min = run.start;
timeline.max = run.end;
byId("time-start").textContent = formatTime(run.start);
byId("time-end").textContent = formatTime(run.end);
timeline.addEventListener("input", () => {
  setPlaying(false);
  seek(timeline.valueAsNumber);
});
for (const input of [topology, dropFilter, speed]) input.addEventListener("change", draw);
play.addEventListener("click", () => setPlaying(!playing));
messageFilter.addEventListener("change", showMessages);
canvas.addEventListener("pointermove", (event) => {
  const node = run.nodes.find(({name}) => {
    const point = points.get(name);
    return point && Math.hypot(event.offsetX - point[0], event.offsetY - point[1]) <= 10;
  });
  canvas.title = node ? [node.name, node.node_class === 1 ? "Relay" : "Handheld", node.role].filter(Boolean).join(" · ") : "";
});
new ResizeObserver(draw).observe(canvas);
showMessages();
seek(time);
