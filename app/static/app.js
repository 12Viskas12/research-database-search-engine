const $ = (id) => document.getElementById(id);

const BUSY = ["processing", "packing", "unpacking", "deleting", "downloading", "extracting", "splitting"];
const selected = new Set();
const TABS = [
  { id: "search" },
  { id: "history" },
  { id: "profile" },
  { id: "files", admin: true },
  { id: "requests", admin: true },
  { id: "invites", admin: true },
  { id: "users", admin: true },
  { id: "stats", admin: true },
  { id: "missed", admin: true },
  { id: "backups", admin: true },
  { id: "audit", admin: true },
];

let me = null;
let tab = "search";
let timer = null;
let toastTimer = null;
let current = null;
let auditBefore = null;
let editing = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, className, handler) {
  const node = el("button", className, label);
  node.type = "button";
  node.addEventListener("click", handler);
  return node;
}

function locale() {
  return LANG === "uk" ? "uk-UA" : "en-GB";
}

function date(value) {
  return value ? new Date(value).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" }) : "";
}

function size(bytes) {
  const units = LANG === "uk" ? ["Б", "КБ", "МБ", "ГБ", "ТБ"] : ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let value = Number(bytes) || 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toFixed(i ? 1 : 0)} ${units[i]}`;
}

function toast(text) {
  let node = $("toast");
  if (!node) {
    node = el("div", "toast");
    node.id = "toast";
    document.body.append(node);
  }
  node.textContent = text;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 3500);
}

async function api(url, options = {}) {
  const init = { method: options.method || "GET", headers: {}, credentials: "same-origin" };
  if (options.json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.json);
  }
  if (options.form) init.body = options.form;
  const res = await fetch(url, init);
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (res.status === 401 && me && !url.startsWith("/api/auth/")) {
    me = null;
    showAuth();
  }
  return { ok: res.ok, status: res.status, data };
}

function detail(res) {
  const d = res.data && res.data.detail;
  if (typeof d === "string") return errorText(d);
  return d ? t("err_check") : t("err_generic");
}

async function act(url, options, done) {
  const res = await api(url, options);
  if (!res.ok) {
    toast(detail(res));
    return null;
  }
  if (done) done(res.data);
  return res.data;
}

function showAuth() {
  clearInterval(timer);
  $("app").hidden = true;
  $("me").hidden = true;
  $("auth").hidden = false;
}

function renderNav() {
  const nav = $("nav");
  const tabs = TABS.filter((x) => !x.admin || isStaff());
  const nodes = [];
  let divider = false;
  for (const item of tabs) {
    if (item.admin && !divider) {
      nodes.push(el("span", "nav-gap"));
      divider = true;
    }
    const b = button(t(`tab_${item.id}`), `tab${item.id === tab ? " active" : ""}`, () => switchTab(item.id));
    b.dataset.tab = item.id;
    nodes.push(b);
  }
  nav.replaceChildren(...nodes);
  nav.hidden = tabs.length < 2;
}

function showApp() {
  $("auth").hidden = true;
  $("app").hidden = false;
  $("me").hidden = false;
  $("hidden-box").hidden = !isStaff();
  const adminOption = $("invite-role").querySelector('option[value="admin"]');
  if (adminOption) { adminOption.hidden = me.role !== "creator"; adminOption.disabled = me.role !== "creator"; }
  tab = "search";
  renderMe();
  renderNav();
  switchTab("search");
}

function isStaff() {
  return !!me && (me.role === "admin" || me.role === "creator");
}

function roleName(role) {
  return t(`role_${role}`);
}

function renderMe() {
  $("me-name").textContent = me.username;
  const badge = $("me-role");
  badge.textContent = roleName(me.role);
  badge.className = `badge ${me.role}`;
  badge.title = me.role_until ? t("until", { date: date(me.role_until) }) : "";
  $("me-rank").textContent = rankLine(me.rank);
  renderQuota(me.quota);
}

function rankLine(rank) {
  let text = t("rank_line", { title: t(`rank_${rank.title}`), total: rank.total });
  if (rank.next_at) {
    text += t("rank_next", { next: t(`rank_${rank.next_title}`), left: rank.next_at - rank.total });
  }
  return text;
}

function renderQuota(quota) {
  const text = $("quota-text");
  const fill = $("quota-fill");
  fill.className = "bar-fill";
  if (quota.limit === null) {
    text.textContent = t("quota_unlimited");
    fill.style.width = "100%";
    return;
  }
  text.textContent = t("quota_used", { used: quota.used, limit: quota.limit });
  const ratio = quota.limit ? quota.used / quota.limit : 1;
  fill.style.width = `${Math.min(100, Math.round(ratio * 100))}%`;
  if (quota.remaining === 0) fill.classList.add("full");
  else if (ratio >= 0.8) fill.classList.add("warn");
}

async function refreshMe() {
  const res = await api("/api/auth/me");
  if (!res.ok) return;
  const before = me && me.rank.title;
  me = res.data;
  renderMe();
  if (before && before !== me.rank.title) toast(t("rank_new", { title: t(`rank_${me.rank.title}`) }));
}

function switchTab(id) {
  tab = id;
  clearInterval(timer);
  document.querySelectorAll("section[data-tab]").forEach((node) => {
    node.hidden = node.dataset.tab !== id;
  });
  document.querySelectorAll("#nav .tab").forEach((node) => {
    node.classList.toggle("active", node.dataset.tab === id);
  });
  const loaders = {
    files: [loadFiles, 1500],
    requests: [loadRequests, 5000],
    invites: [loadInvites, 0],
    users: [loadUsers, 0],
    audit: [() => loadAudit(true), 0],
    stats: [loadStats, 0],
    missed: [loadMissed, 0],
    backups: [loadBackups, 3000],
    history: [loadHistory, 0],
    profile: [renderProfile, 0],
    search: [loadSources, 0],
  };
  if (id === "files") loadAutopack();
  const entry = loaders[id];
  if (!entry) return;
  entry[0]();
  if (entry[1]) timer = setInterval(entry[0], entry[1]);
}

function escapeRe(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlight(text, list) {
  const frag = document.createDocumentFragment();
  const marks = [...new Set((list || []).filter(Boolean))].sort((a, b) => b.length - a.length);
  if (!marks.length) {
    frag.append(text);
    return frag;
  }
  const re = new RegExp(`(${marks.map(escapeRe).join("|")})`, "giu");
  text.split(re).forEach((part, i) => {
    if (i % 2) frag.append(el("mark", "", part));
    else if (part) frag.append(part);
  });
  return frag;
}

function hiddenCols() {
  try {
    return new Set(JSON.parse(localStorage.getItem("hiddenCols") || "[]"));
  } catch {
    return new Set();
  }
}

function saveHiddenCols(set) {
  try {
    localStorage.setItem("hiddenCols", JSON.stringify([...set]));
  } catch {
    return;
  }
}

function groupKeys(groups) {
  const keys = [];
  for (const g of groups) {
    for (const r of g.records) {
      for (const key of Object.keys(r.data)) if (!keys.includes(key)) keys.push(key);
    }
  }
  return keys;
}

function mergeFields(records) {
  const map = new Map();
  records.forEach((rec, i) => {
    for (const [k, v] of Object.entries(rec.data)) {
      if (v === null || v === "") continue;
      const text = String(v);
      if (!map.has(k)) map.set(k, new Map());
      const values = map.get(k);
      const norm = text.trim().toLowerCase();
      if (!values.has(norm)) values.set(norm, { text, srcs: [] });
      values.get(norm).srcs.push(i);
    }
  });
  return map;
}

function sourceTags(srcs) {
  const wrap = el("span", "srcs");
  srcs.forEach((i) => wrap.append(el("sup", "src", String(i + 1))));
  return wrap;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast(t("copied"));
  } catch {
    toast(t("err_generic"));
  }
}

const ICONS = {
  phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>',
  email: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  name: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  addr: '<path d="M12 21s7-6.2 7-11a7 7 0 0 0-14 0c0 4.8 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>',
  date: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  id: '<circle cx="8" cy="12" r="4"/><path d="M12 12h9M18 12v4M15 12v3"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  tag: '<path d="M4 4h8l8 8-8 8-8-8z"/><circle cx="8.5" cy="8.5" r="1"/>',
};

const KIND_ORDER = ["name", "phone", "email", "addr", "date", "id", "link", "tag"];
const KEY_KINDS = [
  ["email", /mail|пошт|почт/],
  ["phone", /phone|tel|mobile|whatsapp|viber|тел|моб|телефон/],
  ["link", /url|link|site|сайт|telegram|instagram|facebook|github|social|(^|_)(tg|vk)(_|$)/],
  ["name", /name|піб|пиб|фио|фіо|імя|ім_я|имя|прізвище|фамил|surname|nick|login|user/],
  ["addr", /addr|адрес|адреса|city|місто|город|street|вул|улиц|region|област|країна|страна|country|індекс|index/],
  ["date", /date|дата|birth|народж|рожд|born|(^|_)(dob|др)(_|$)/],
  ["id", /(^|_)(id|inn|іпн|інн|passport|паспорт|vin|snils|снилс|edrpou|єдрпоу|код|номер|number|iban|card)(_|$)/],
];

function kindOf(key, text) {
  const value = String(text).trim();
  if (/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(value)) return "email";
  if (/^https?:\/\//i.test(value)) return "link";
  if (/^\+?[\d\s().-]{9,20}$/.test(value) && value.replace(/\D/g, "").length >= 9) return "phone";
  if (/^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}$|^\d{4}-\d{2}-\d{2}/.test(value)) return "date";
  const name = String(key).toLowerCase();
  for (const [kind, re] of KEY_KINDS) if (re.test(name)) return kind;
  return "tag";
}

function icon(kind) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "ico");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ICONS[kind] || ICONS.tag;
  return svg;
}

const FIELD_LIMIT = 9;

function fieldRows(records, marks, hide, tagged) {
  const rows = [];
  for (const [key, values] of mergeFields(records)) {
    if (hide && hide.has(key)) continue;
    const first = values.values().next().value;
    const kind = kindOf(key, first.text);
    const field = el("div", `field kind-${kind}`);
    const label = el("span", "field-key");
    label.append(icon(kind), key);
    field.append(label);
    const box = el("div", "field-vals");
    let long = false;
    for (const v of values.values()) {
      if (v.text.length > 70) long = true;
      const val = el("span", "val");
      val.title = t("click_copy");
      val.append(highlight(v.text, marks));
      val.addEventListener("click", () => copyText(v.text));
      if (tagged) val.append(sourceTags(v.srcs));
      box.append(val);
    }
    if (long) field.classList.add("wide");
    field.append(box);
    rows.push({ field, kind, order: KIND_ORDER.indexOf(kind) });
  }
  return rows.sort((a, b) => a.order - b.order).map((r) => r.field);
}

function keyFacts(records, hide) {
  const found = {};
  for (const [key, values] of mergeFields(records)) {
    if (hide && hide.has(key)) continue;
    for (const v of values.values()) {
      const kind = kindOf(key, v.text);
      if ((kind === "phone" || kind === "email") && !found[kind]) found[kind] = v.text;
    }
  }
  return Object.entries(found).map(([kind, text]) => {
    const chip = el("button", `fact kind-${kind}`);
    chip.type = "button";
    chip.title = t("click_copy");
    chip.append(icon(kind), text);
    chip.addEventListener("click", () => copyText(text));
    return chip;
  });
}

function initialOf(text) {
  const m = String(text || "").match(/[\p{L}\p{N}]/u);
  return m ? m[0].toUpperCase() : "#";
}

function cardTitle(record) {
  for (const v of Object.values(record.data)) {
    const text = v === null ? "" : String(v).trim();
    if (text && text.length <= 80) return text;
  }
  return "";
}

function findGroupOf(rec) {
  return current && current.items.find((g) => g.records.includes(rec));
}

function afterRecordChange(group, rec, removed) {
  if (removed) {
    group.records = group.records.filter((r) => r !== rec);
    group.own_ids = group.own_ids.filter((id) => id !== rec.id);
    if (!group.records.length) {
      current.items = current.items.filter((g) => g !== group);
    } else if (group.id === rec.id) {
      group.id = group.records[0].id;
      group.file_id = group.records[0].file_id;
      group.data = group.records[0].data;
    }
  } else if (group.id === rec.id) {
    group.data = rec.data;
  }
  refreshTools();
  drawResults();
}

function recordActions(rec) {
  const bar = el("div", "rec-actions");
  if (!me || !isStaff()) return bar;
  if (typeof rec.id !== "number") {
    bar.append(el("span", "muted-inline", t("packed_note")));
    return bar;
  }
  const group = () => findGroupOf(rec);
  const hiddenMode = current && current.hidden;
  bar.append(
    button(t("edit"), "mini", () => openEdit(rec, group)),
    button(hiddenMode ? t("unhide") : t("hide"), "mini", () =>
      act(`/api/admin/records/${rec.id}/hide`, { method: "POST", json: { hidden: !hiddenMode } }, () => {
        toast(t(hiddenMode ? "record_unhidden" : "record_hidden"));
        const g = group();
        if (g) afterRecordChange(g, rec, true);
      })
    ),
    button(t("delete"), "mini danger", () => {
      if (!confirm(t("delete_record_q"))) return;
      act(`/api/admin/records/${rec.id}`, { method: "DELETE" }, () => {
        toast(t("record_deleted"));
        const g = group();
        if (g) afterRecordChange(g, rec, true);
      });
    })
  );
  return bar;
}

function recordPanel(rec, index, marks, hide) {
  const box = el("div", "rec");
  const head = el("div", "rec-head");
  head.append(el("span", "src-num", String(index + 1)), el("span", "rec-file", rec.file || t("from_file")));
  box.append(head);
  for (const [k, v] of Object.entries(rec.data)) {
    if (v === null || v === "" || (hide && hide.has(k))) continue;
    const row = el("div", "row");
    row.append(el("b", "", `${k}: `), highlight(String(v), marks));
    box.append(row);
  }
  box.append(recordActions(rec));
  return box;
}

function renderGroup(group, marks, hide, label) {
  const card = el("article", "card");
  const records = group.records;
  const head = el("div", "card-head");
  const title = label || cardTitle(records[0]);
  const heading = el("div", "card-heading");
  heading.append(el("div", "card-title", title));
  const where = records.length > 1 ? t("sources_n", { n: records.length }) : records[0].file;
  if (where) heading.append(el("div", "card-sub", where));
  head.append(el("div", "avatar", initialOf(title)), heading);
  const badges = el("div", "card-badges");
  if (current && current.hidden) badges.append(el("span", "badge muted", t("hidden_mark")));
  if (records.length > 1) badges.append(el("span", "badge vip", t("sources_n", { n: records.length })));
  head.append(badges);
  card.append(head);
  const facts = keyFacts(records, hide);
  if (facts.length) {
    const keys = el("div", "card-keys");
    keys.append(...facts);
    card.append(keys);
  }
  const body = el("div", "card-body fields");
  const rows = fieldRows(records, marks, hide, records.length > 1);
  body.append(...rows);
  if (rows.length > FIELD_LIMIT) {
    const extra = rows.slice(FIELD_LIMIT);
    extra.forEach((row) => (row.hidden = true));
    const more = button(t("show_more_fields", { n: extra.length }), "link more-fields", () => {
      const open = extra[0].hidden;
      extra.forEach((row) => (row.hidden = !open));
      more.textContent = open ? t("show_less_fields") : t("show_more_fields", { n: extra.length });
    });
    body.append(more);
  }
  card.append(body);
  if (records.length === 1) {
    const foot = el("div", "card-foot");
    if (records[0].file) foot.append(el("span", "chip", records[0].file));
    foot.append(recordActions(records[0]));
    card.append(foot);
    return card;
  }
  const chips = el("div", "card-foot");
  records.forEach((rec, i) => {
    const chip = el("span", "chip");
    chip.append(el("span", "src-num", String(i + 1)), rec.file || "");
    chips.append(chip);
  });
  card.append(chips);
  const details = el("div", "details");
  details.hidden = true;
  records.forEach((rec, i) => details.append(recordPanel(rec, i, marks, hide)));
  const toggle = button(t("details"), "link toggle", () => {
    details.hidden = !details.hidden;
    toggle.textContent = t(details.hidden ? "details" : "hide_details");
  });
  card.append(toggle, details);
  return card;
}

function sortedItems() {
  const items = [...current.items];
  const [field, dir] = $("sort").value.split(":");
  if (!field) return items;
  const sign = dir === "desc" ? -1 : 1;
  const value = (g) => String(g.data[field] ?? "");
  return items.sort((x, y) => sign * value(x).localeCompare(value(y), locale(), { numeric: true }));
}

function refreshTools() {
  const keys = groupKeys(current.items);
  const sort = $("sort");
  const chosen = sort.value;
  sort.replaceChildren(new Option(t("as_found"), ""));
  for (const key of keys) {
    sort.append(
      new Option(t("sort_asc", { k: key }), `${key}:asc`),
      new Option(t("sort_desc", { k: key }), `${key}:desc`)
    );
  }
  sort.value = [...sort.options].some((o) => o.value === chosen) ? chosen : "";
  const hidden = hiddenCols();
  $("cols-list").replaceChildren(
    ...keys.map((key) => {
      const label = el("label", "check");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = !hidden.has(key);
      box.addEventListener("change", () => {
        const set = hiddenCols();
        if (box.checked) set.delete(key);
        else set.add(key);
        saveHiddenCols(set);
        drawResults();
      });
      label.append(box, ` ${key}`);
      return label;
    })
  );
}

function drawSourceChips() {
  const counts = new Map();
  for (const g of current.items) {
    for (const name of new Set(g.records.map((r) => r.file).filter(Boolean))) {
      counts.set(name, (counts.get(name) || 0) + 1);
    }
  }
  const box = $("source-chips");
  if (!current.pick) current.pick = new Set();
  for (const name of [...current.pick]) if (!counts.has(name)) current.pick.delete(name);
  box.hidden = counts.size < 2;
  if (box.hidden) return;
  const chips = [...counts].sort((a, b) => b[1] - a[1]).map(([name, n]) => {
    const chip = button("", `pick-chip${current.pick.has(name) ? " on" : ""}`, () => {
      if (current.pick.has(name)) current.pick.delete(name);
      else current.pick.add(name);
      drawResults();
    });
    chip.append(el("span", "pick-name", name), el("span", "pick-n", String(n)));
    return chip;
  });
  box.replaceChildren(el("span", "muted-inline", t("in_sources")), ...chips);
}

function drawResults() {
  drawSourceChips();
  const pick = current.pick;
  const items = sortedItems().filter((g) => !pick.size || g.records.some((r) => pick.has(r.file)));
  const hide = hiddenCols();
  $("results").replaceChildren(
    ...(items.length ? items.map((g) => renderGroup(g, current.marks, hide)) : [el("p", "empty", t("empty"))])
  );
  $("more").hidden = !current.more;
  $("result-tools").hidden = !current.items.length;
  $("result-count").textContent = t("found_count", { n: items.length });
  $("export").hidden = current.hidden;
}

function showMessage(node) {
  current = null;
  $("results").replaceChildren(node);
  $("more").hidden = true;
  $("result-tools").hidden = true;
  $("source-chips").hidden = true;
}

const scope = { all: [], picked: new Set() };

function scopeValue() {
  return scope.picked.size && scope.picked.size < scope.all.length ? [...scope.picked].join(",") : "";
}

function setScope(value) {
  const ids = String(value || "").split(",").map(Number).filter((n) => scope.all.some((f) => f.id === n));
  scope.picked = new Set(ids);
  drawScope();
}

function drawScope() {
  const total = scope.all.length;
  const n = scope.picked.size;
  $("scope-btn").textContent = n && n < total ? t("scope_n", { n, total }) : t("all_files");
  const needle = $("scope-filter").value.trim().toLowerCase();
  const rows = scope.all
    .filter((f) => !needle || f.name.toLowerCase().includes(needle))
    .map((f) => {
      const label = el("label", "scope-item");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = scope.picked.has(f.id);
      box.addEventListener("change", () => {
        if (box.checked) scope.picked.add(f.id);
        else scope.picked.delete(f.id);
        $("scope-btn").textContent =
          scope.picked.size && scope.picked.size < total ? t("scope_n", { n: scope.picked.size, total }) : t("all_files");
      });
      label.append(box, el("span", "scope-name", f.name), el("span", "scope-rows", Number(f.rows_count || 0).toLocaleString(locale())));
      return label;
    });
  $("scope-list").replaceChildren(...(rows.length ? rows : [el("p", "empty", t("scope_empty"))]));
}

$("scope-btn").addEventListener("click", () => {
  $("scope-pop").hidden = !$("scope-pop").hidden;
  if (!$("scope-pop").hidden) $("scope-filter").focus();
});
$("scope-filter").addEventListener("input", drawScope);
$("scope-all").addEventListener("click", () => {
  scope.picked = new Set(scope.all.map((f) => f.id));
  drawScope();
});
$("scope-none").addEventListener("click", () => {
  scope.picked = new Set();
  drawScope();
});
document.addEventListener("click", (e) => {
  if (!$("scope").contains(e.target)) $("scope-pop").hidden = true;
});

async function loadRecent() {
  const res = await api("/api/history");
  if (!res.ok) return;
  const seen = new Set();
  const options = [];
  for (const h of res.data) {
    if (seen.has(h.query)) continue;
    seen.add(h.query);
    const option = document.createElement("option");
    option.value = h.query;
    options.push(option);
    if (options.length >= 12) break;
  }
  $("recent-queries").replaceChildren(...options);
}

async function loadSources() {
  const res = await api("/api/sources");
  if (!res.ok) return;
  scope.all = res.data;
  scope.picked = new Set([...scope.picked].filter((id) => scope.all.some((f) => f.id === id)));
  drawScope();
  loadRecent();
}

async function runSearch(url, render) {
  const res = await api(url);
  if (!res.ok) {
    showMessage(el("p", "empty", detail(res)));
    if (res.status === 429) refreshMe();
    return false;
  }
  render(res.data);
  if (res.data.quota) renderQuota(res.data.quota);
  refreshMe();
  return true;
}

function searchUrl(state) {
  const params = new URLSearchParams({ q: state.q, offset: String(state.offset) });
  if (state.files) params.set("files", state.files);
  if (state.hidden) params.set("hidden", "true");
  if (state.searchId && state.offset) params.set("search_id", String(state.searchId));
  return `/api/search?${params}`;
}

function takeFresh(data) {
  const fresh = data.items.filter((g) => !g.own_ids.every((id) => current.seen.has(id)));
  for (const g of data.items) {
    for (const id of g.own_ids) current.seen.add(id);
    for (const r of g.records) current.seen.add(r.id);
  }
  return fresh;
}

async function startSearch(q, files) {
  const hidden = isStaff() && $("show-hidden").checked;
  const next = { q, files, hidden, offset: 0, searchId: null, marks: [], items: [], more: false, seen: new Set() };
  await runSearch(searchUrl(next), (data) => {
    current = next;
    current.searchId = data.search_id;
    current.marks = data.marks || [];
    current.offset = data.raw;
    current.items = takeFresh(data);
    current.more = data.more;
    refreshTools();
    drawResults();
  });
}

$("more").addEventListener("click", async () => {
  if (!current) return;
  await runSearch(searchUrl(current), (data) => {
    current.items = current.items.concat(takeFresh(data));
    current.offset += data.raw;
    current.marks = data.marks || current.marks;
    current.more = data.more;
    refreshTools();
    drawResults();
  });
});

$("sort").addEventListener("change", () => current && drawResults());

$("search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("query").value.trim();
  if (!q) return;
  $("scope-pop").hidden = true;
  startSearch(q, scopeValue());
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || $("app").hidden) return;
  e.preventDefault();
  switchTab("search");
  $("query").focus();
});

$("lucky").addEventListener("click", () => {
  runSearch(`/api/lucky?t=${Date.now()}`, ({ item }) => {
    current = { q: "", files: "", hidden: false, items: [], marks: [], more: false, offset: 0, seen: new Set() };
    const group = {
      id: item.id,
      file_id: item.file_id,
      data: item.data,
      own_ids: [item.id],
      records: [{ id: item.id, file_id: item.file_id, file: "", data: item.data, own: true }],
    };
    current.items = [group];
    $("results").replaceChildren(renderGroup(group, [], hiddenCols(), t("random_record")));
    $("more").hidden = true;
    $("result-tools").hidden = true;
    $("source-chips").hidden = true;
  });
});

async function download(url, name) {
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) {
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    toast(data && typeof data.detail === "string" ? errorText(data.detail) : t("err_generic"));
    return;
  }
  saveBlob(await res.blob(), name);
  refreshMe();
}

function saveBlob(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

$("export").addEventListener("click", () => {
  if (!current || !current.q) return;
  const params = new URLSearchParams({ q: current.q });
  if (current.files) params.set("files", current.files);
  if (current.searchId) params.set("search_id", String(current.searchId));
  download(`/api/export?${params}`, "search.csv");
});

function csvCell(value) {
  let text = String(value ?? "");
  if (/^[=+\-@\t\r]/.test(text) && !/^[+-]?\d+(?:[.,]\d+)?$/.test(text)) {
    text = `'${text}`;
  }
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

let bulkRows = [];

$("bulk-toggle").addEventListener("click", () => {
  $("bulk").hidden = !$("bulk").hidden;
});

function bulkData(r) {
  return r.item ? r.item.data || r.item : {};
}

$("bulk-run").addEventListener("click", async () => {
  const values = $("bulk-text").value.split("\n").map((v) => v.trim()).filter(Boolean);
  if (!values.length) return;
  const res = await api("/api/search/bulk", {
    method: "POST",
    json: { values, files: scopeValue() || null },
  });
  if (!res.ok) {
    toast(detail(res));
    if (res.status === 429) refreshMe();
    return;
  }
  bulkRows = res.data.results;
  renderQuota(res.data.quota);
  refreshMe();
  $("bulk-summary").textContent = t("bulk_summary", { found: res.data.found, total: bulkRows.length });
  $("bulk-csv").hidden = false;
  $("bulk-result").replaceChildren(
    ...bulkRows.map((r) => {
      const li = el("li", "item");
      const info = el("div", "item-info");
      info.append(el("div", "item-title", r.value));
      if (r.item) {
        const line = Object.values(bulkData(r)).filter((v) => v).join(" · ");
        info.append(el("div", "item-sub detail", line));
      }
      const side = el("div", "item-side");
      side.append(el("span", `badge ${r.found ? "vip" : "muted"}`, t(r.found ? "found" : "not_found")));
      li.append(info, side);
      return li;
    })
  );
});

$("bulk-csv").addEventListener("click", () => {
  const keys = [];
  for (const r of bulkRows) for (const k of Object.keys(bulkData(r))) if (!keys.includes(k)) keys.push(k);
  const lines = [["value", "found", ...keys].map(csvCell).join(",")];
  for (const r of bulkRows) {
    const data = bulkData(r);
    lines.push([r.value, r.found ? "yes" : "no", ...keys.map((k) => data[k] ?? "")].map(csvCell).join(","));
  }
  saveBlob(new Blob(["﻿" + lines.join("\n")], { type: "text/csv;charset=utf-8" }), "bulk.csv");
});

function fillEditRow(key, value) {
  const row = el("div", "edit-row");
  const k = el("input");
  k.value = key;
  k.placeholder = t("edit_key");
  k.maxLength = 100;
  const v = el("input");
  v.value = value;
  v.placeholder = t("edit_value");
  row.append(k, v);
  $("edit-fields").append(row);
  return row;
}

function openEdit(rec, group) {
  editing = { rec, group };
  $("edit-fields").replaceChildren();
  for (const [key, value] of Object.entries(rec.data)) fillEditRow(key, value === null ? "" : String(value));
  $("edit-dialog").showModal();
}

$("edit-add").addEventListener("click", () => fillEditRow("", "").firstChild.focus());

$("edit-cancel").addEventListener("click", () => $("edit-dialog").close());

$("edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!editing) return;
  const data = {};
  $("edit-fields").querySelectorAll(".edit-row").forEach((row) => {
    const [k, v] = row.querySelectorAll("input");
    const key = k.value.trim();
    if (key) data[key] = v.value;
  });
  const { rec, group } = editing;
  const ok = await act(`/api/admin/records/${rec.id}`, { method: "PATCH", json: { data } });
  if (!ok) return;
  rec.data = data;
  $("edit-dialog").close();
  toast(t("record_saved"));
  const g = group();
  if (g) afterRecordChange(g, rec, false);
});

async function loadHistory() {
  const res = await api("/api/history");
  if (!res.ok) return;
  if (!res.data.length) {
    $("history").replaceChildren(el("li", "empty", t("history_empty")));
    return;
  }
  $("history").replaceChildren(
    ...res.data.map((h) => {
      const li = el("li", "item");
      const info = el("div", "item-info");
      const sub = [date(h.at), t("history_found", { n: h.results })];
      if (h.source === "bot") sub.push(t("history_bot"));
      if (h.files) sub.push(t("history_filter"));
      info.append(el("div", "item-title", h.query), el("div", "item-sub", sub.join(" · ")));
      const side = el("div", "item-side");
      side.append(
        button(t("repeat"), "mini", () => {
          $("query").value = h.query;
          setScope(h.files);
          switchTab("search");
          startSearch(h.query, scopeValue());
        })
      );
      li.append(info, side);
      return li;
    })
  );
}

$("history-clear").addEventListener("click", () => {
  if (confirm(t("history_clear_q"))) act("/api/history", { method: "DELETE" }, loadHistory);
});

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast(t("copied"));
  } catch {
    toast(text);
  }
}

function renderProfile() {
  const box = $("tg-box");
  box.replaceChildren();
  if (me.tg_linked) {
    box.append(
      el("p", "muted", t("tg_linked")),
      button(t("tg_unlink"), "mini danger", () =>
        act("/api/auth/tg", { method: "DELETE" }, async () => {
          await refreshMe();
          renderProfile();
        })
      )
    );
    return;
  }
  box.append(
    el("p", "muted", t("tg_hint")),
    button(t("tg_get_code"), "mini", () =>
      act("/api/auth/tg-code", { method: "POST" }, (d) => {
        const code = el("div", "token-box");
        code.append(
          el("span", "token mono", d.code),
          el("span", "muted-inline", t("tg_valid", { n: d.minutes })),
          button(t("copy"), "mini", () => copy(d.code))
        );
        box.append(code);
      })
    )
  );
}

$("password-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const json = { current: $("pw-current").value, new: $("pw-new").value };
  const ok = await act("/api/auth/password", { method: "POST", json });
  if (ok) {
    $("pw-current").value = "";
    $("pw-new").value = "";
    toast(t("pw_changed"));
  }
});

const fileNodes = new Map();

function fileMeta(f) {
  const busy = BUSY.includes(f.status);
  let meta = t(`status_${f.status}`);
  if (busy && f.progress > 0) meta = `${meta} ${f.progress}%`;
  if (f.status === "done") {
    meta = t("file_rows", { n: f.rows_count });
    if (f.packed && f.packed_bytes > 0) {
      meta += ", " + t("file_packed_size", {
        raw: size(f.raw_bytes),
        packed: size(f.packed_bytes),
        ratio: (f.raw_bytes / f.packed_bytes).toFixed(1),
      });
    } else if (f.packed) {
      meta += ", " + t("file_packed");
    }
  }
  return meta;
}

const passwordSkipped = new Set();
let passwordOpen = false;

function askPassword(file) {
  if (passwordOpen) return;
  passwordOpen = true;
  const dialog = $("archive-pw-dialog");
  const input = $("archive-pw-input");
  const error = $("archive-pw-error");
  $("archive-pw-name").textContent = file.name;
  input.value = "";
  error.hidden = file.error !== "Wrong password";
  error.textContent = t("archive_pw_wrong");
  const finish = () => {
    passwordOpen = false;
    $("archive-pw-form").onsubmit = null;
    $("archive-pw-cancel").onclick = null;
    dialog.onclose = null;
  };
  $("archive-pw-form").onsubmit = async (event) => {
    event.preventDefault();
    const value = input.value;
    if (!value) return;
    passwordSkipped.delete(file.id);
    dialog.onclose = null;
    dialog.close();
    finish();
    const res = await api(`/api/files/${file.id}/password`, { method: "POST", json: { password: value } });
    if (!res.ok) toast(detail(res));
    if (tab === "files") loadFiles();
    startTracking();
  };
  $("archive-pw-cancel").onclick = () => dialog.close();
  dialog.onclose = () => {
    passwordSkipped.add(file.id);
    finish();
    if (tab === "files") loadFiles();
  };
  dialog.showModal();
  input.focus();
}

function checkPasswords(files) {
  if (passwordOpen) return;
  const next = files.find((f) => f.status === "password" && !passwordSkipped.has(f.id));
  if (next) askPassword(next);
}

function fileActions(node, f) {
  const actions = el("div", "toolbar actions");
  const current = () => node.file;
  if (f.status === "password") {
    actions.append(
      button(t("archive_pw_enter"), "link", () => {
        passwordSkipped.delete(f.id);
        askPassword(current());
      })
    );
  } else if (f.status === "done") {
    const kind = f.packed ? "unpack" : "pack";
    actions.append(
      button(t(kind), "link", () => act(`/api/compress/files/${f.id}/${kind}`, { method: "POST" }, loadFiles)),
      button(t("split"), "link", () => {
        if (!confirm(t("split_q", { name: current().name }))) return;
        act(`/api/compress/files/${f.id}/split`, { method: "POST" }, loadFiles);
      })
    );
  } else {
    actions.append(
      button(t("retry"), "link", () => act(`/api/files/${f.id}/retry`, { method: "POST" }, loadFiles))
    );
  }
  actions.append(
    button(t("rename"), "link", () => {
      const name = prompt(t("rename_q"), current().name);
      if (name === null || !name.trim()) return;
      act(`/api/files/${f.id}`, { method: "PATCH", json: { name: name.trim() } }, loadFiles);
    }),
    button(t("delete"), "link", () => {
      if (!confirm(t("delete_file_q", { name: current().name }))) return;
      act(`/api/files/${f.id}`, { method: "DELETE" }, loadFiles);
    })
  );
  return actions;
}

function updateMergeSelected() {
  const btn = $("merge-selected");
  btn.textContent = t("merge_selected", { n: selected.size });
  btn.disabled = selected.size < 2;
}

function createFileNode(f) {
  const li = el("li", "file");
  const name = el("span", "file-name");
  const meta = el("span", "file-meta");
  const head = el("div", "file-head");
  const pick = el("input", "file-pick");
  pick.type = "checkbox";
  pick.addEventListener("change", () => {
    if (pick.checked) selected.add(node.id);
    else selected.delete(node.id);
    updateMergeSelected();
  });
  head.append(pick, name, meta);
  const fill = el("div", "bar-fill");
  const bar = el("div", "bar");
  bar.append(fill);
  const tail = el("div", "file-tail");
  li.append(head, bar, tail);
  const node = { li, name, meta, fill, tail, pick, id: f.id, file: f, state: null, error: null };
  return node;
}

function updateFileNode(node, f) {
  const busy = BUSY.includes(f.status);
  node.file = f;
  node.pick.disabled = f.status !== "done";
  node.pick.checked = selected.has(f.id) && f.status === "done";
  if (f.status !== "done") selected.delete(f.id);
  node.li.className = `file ${f.status}`;
  node.name.textContent = f.name;
  node.meta.textContent = fileMeta(f);
  const indeterminate = busy && f.progress === 0;
  if (indeterminate) {
    if (!node.fill.classList.contains("indeterminate")) {
      node.fill.classList.add("indeterminate");
      node.fill.style.width = "";
    }
  } else {
    node.fill.classList.remove("indeterminate");
    node.fill.style.width = f.status === "done" ? "100%" : `${f.progress}%`;
  }
  const state = f.status === "done" ? `done${f.packed ? 1 : 0}` : f.status;
  if (node.state !== state) {
    node.state = state;
    const parts = [];
    if (["done", "failed", "password"].includes(f.status)) parts.push(fileActions(node, f));
    node.actions = parts[0] || null;
    node.tail.replaceChildren(...parts, ...(node.errorEl ? [node.errorEl] : []));
  }
  const error = f.error ? errorText(f.error) : "";
  if (node.error !== error) {
    node.error = error;
    if (node.errorEl) node.errorEl.remove();
    node.errorEl = error ? el("div", "file-error", error) : null;
    if (node.errorEl) node.tail.append(node.errorEl);
  }
}

function syncFiles(list) {
  const box = $("files");
  const seen = new Set();
  list.forEach((f, index) => {
    seen.add(f.id);
    let node = fileNodes.get(f.id);
    if (!node) {
      node = createFileNode(f);
      fileNodes.set(f.id, node);
    }
    updateFileNode(node, f);
    if (box.children[index] !== node.li) box.insertBefore(node.li, box.children[index] || null);
  });
  for (const [id, node] of fileNodes) {
    if (!seen.has(id)) {
      node.li.remove();
      fileNodes.delete(id);
      selected.delete(id);
    }
  }
  updateMergeSelected();
}

async function loadFiles() {
  const res = await api("/api/files");
  if (!res.ok) return;
  syncFiles(res.data);
  checkPasswords(res.data);
  const stats = await api("/api/compress/stats");
  if (!stats.ok) return;
  const s = stats.data;
  if (!s.files) {
    $("stats").textContent = "";
    return;
  }
  let text = t("files_stats", { files: s.files, packed: s.packed_files });
  if (s.packed_files && s.packed_bytes > 0) {
    text += t("files_stats_size", { raw: size(s.raw_bytes), packed: size(s.packed_bytes) });
  }
  text += t("files_disk", { records: size(s.records_size), blocks: size(s.blocks_size) });
  $("stats").textContent = text;
}

async function loadAutopack() {
  const res = await api("/api/admin/settings");
  if (!res.ok) return;
  const a = res.data.autopack;
  $("ap-enabled").checked = a.enabled;
  $("ap-days").value = String(a.days);
  $("ap-method").value = a.method;
}

$("autopack-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const json = {
    enabled: $("ap-enabled").checked,
    days: Number($("ap-days").value),
    method: $("ap-method").value,
  };
  act("/api/admin/settings", { method: "PUT", json }, () => toast(t("saved")));
});

$("vocab-rebuild").addEventListener("click", () => {
  act("/api/admin/vocab/rebuild", { method: "POST" }, () => toast(t("vocab_started")));
});

const transfers = [];
let transferTimer = null;
let transferBusy = false;
let panel = null;

function ensurePanel() {
  if (panel) return panel;
  const title = el("span", "xfer-title");
  const fold = button("", "xfer-btn", () => {
    panel.root.classList.toggle("folded");
    fold.textContent = panel.root.classList.contains("folded") ? "+" : "-";
  });
  fold.textContent = "-";
  const close = button("x", "xfer-btn", () => {
    if (transfers.some((x) => x.phase !== "done" && x.phase !== "error")) return;
    transfers.length = 0;
    panel.root.hidden = true;
  });
  const head = el("div", "xfer-head");
  head.append(title, fold, close);
  const list = el("ul", "xfer-list");
  const root = el("div", "xfer");
  root.append(head, list);
  document.body.append(root);
  panel = { root, title, list, rows: new Map() };
  return panel;
}

function transferText(x) {
  if (x.phase === "queued") return t("xfer_queue");
  if (x.phase === "upload") return `${t("xfer_upload")} ${x.pct}% (${size(x.loaded)} / ${size(x.total)})`;
  if (x.phase === "server") return x.server > 0 ? `${t("xfer_server")} ${x.server}%` : t("xfer_server");
  if (x.phase === "done") return t("xfer_done");
  return x.error || t("err_generic");
}

function transferValue(x) {
  if (x.phase === "queued") return 0;
  if (x.phase === "upload") return x.pct;
  if (x.phase === "server") return x.server;
  return x.phase === "done" ? 100 : 0;
}

function renderTransfers() {
  const view = ensurePanel();
  view.root.hidden = false;
  const finished = transfers.filter((x) => x.phase === "done" || x.phase === "error").length;
  view.title.textContent = finished === transfers.length
    ? t("xfer_all", { ok: transfers.filter((x) => x.phase === "done").length, total: transfers.length })
    : t("xfer_title", { done: finished, total: transfers.length });
  for (const x of transfers) {
    let row = view.rows.get(x.key);
    if (!row) {
      const name = el("div", "xfer-name", x.name);
      const text = el("div", "xfer-text");
      const fill = el("div", "bar-fill");
      const bar = el("div", "bar");
      bar.append(fill);
      const li = el("li", "xfer-item");
      li.append(name, text, bar);
      view.list.append(li);
      row = { li, text, fill };
      view.rows.set(x.key, row);
    }
    row.li.className = `xfer-item ${x.phase}`;
    row.text.textContent = transferText(x);
    row.fill.classList.toggle("indeterminate", x.phase === "server" && x.server === 0);
    if (!(x.phase === "server" && x.server === 0)) row.fill.style.width = `${transferValue(x)}%`;
  }
  for (const [key, row] of view.rows) {
    if (!transfers.some((x) => x.key === key)) {
      row.li.remove();
      view.rows.delete(key);
    }
  }
}

function sendFile(file, onProgress) {
  return new Promise((resolve) => {
    const form = new FormData();
    const parts = Array.isArray(file);
    if (parts) file.forEach((part) => form.append("files", part));
    else form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", parts ? "/api/volumes" : "/api/files");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded, e.total);
    };
    xhr.onload = () => {
      let data = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        data = null;
      }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, data });
    };
    xhr.onerror = () => resolve({ ok: false, status: 0, data: null });
    xhr.send(form);
  });
}

async function pollTransfers() {
  const waiting = transfers.filter((x) => x.phase === "server");
  if (!waiting.length) {
    if (!transferBusy) {
      clearInterval(transferTimer);
      transferTimer = null;
    }
    return;
  }
  const res = await api("/api/files");
  if (!res.ok) return;
  for (const x of waiting) {
    const f = res.data.find((item) => item.id === x.fileId);
    if (!f) {
      x.phase = "done";
    } else if (f.status === "failed") {
      x.phase = "error";
      x.error = f.error ? errorText(f.error) : t("status_failed");
    } else if (f.status === "password") {
      if (passwordSkipped.has(f.id)) {
        x.phase = "error";
        x.error = t("xfer_password");
      } else {
        x.server = 0;
        checkPasswords([f]);
      }
    } else if (f.status === "done") {
      x.phase = "done";
    } else {
      x.server = Math.max(x.server, f.progress || 0);
    }
  }
  renderTransfers();
  if (tab === "files") loadFiles();
}

function startTracking() {
  if (!transferTimer) transferTimer = setInterval(pollTransfers, 1200);
}

async function runUploads() {
  if (transferBusy) return;
  transferBusy = true;
  startTracking();
  try {
    let next;
    while ((next = transfers.find((x) => x.phase === "queued"))) {
      next.phase = "upload";
      renderTransfers();
      const res = await sendFile(next.file, (loaded, total) => {
        next.loaded = loaded;
        next.total = total;
        next.pct = Math.min(100, Math.floor((loaded * 100) / total));
        renderTransfers();
      });
      next.file = null;
      if (res.status === 401 && me) {
        me = null;
        showAuth();
      }
      if (res.ok) {
        next.phase = "server";
        next.fileId = res.data && res.data.id;
        next.pct = 100;
      } else {
        next.phase = "error";
        next.error = detail(res);
      }
      renderTransfers();
      if (tab === "files") loadFiles();
    }
  } finally {
    transferBusy = false;
  }
}

const VOLUME = /\.\d{3}$/;

function groupVolumes(list) {
  const groups = new Map();
  const result = [];
  for (const file of list) {
    if (!VOLUME.test(file.name)) {
      result.push([file]);
      continue;
    }
    const base = file.name.replace(VOLUME, "").toLowerCase();
    if (!groups.has(base)) {
      const group = [];
      groups.set(base, group);
      result.push(group);
    }
    groups.get(base).push(file);
  }
  return result;
}

$("upload-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("file");
  const list = [...input.files];
  input.value = "";
  if (!list.length) return;
  if (!transfers.some((x) => x.phase !== "done" && x.phase !== "error")) transfers.length = 0;
  for (const group of groupVolumes(list)) {
    const file = group.length === 1 && !VOLUME.test(group[0].name) ? group[0] : group;
    transfers.push({
      key: `${Date.now()}-${transfers.length}`,
      name: Array.isArray(file) ? file[0].name.replace(VOLUME, "") : file.name,
      file,
      phase: "queued",
      pct: 0,
      loaded: 0,
      total: group.reduce((sum, part) => sum + part.size, 0),
      server: 0,
      fileId: null,
      error: "",
    });
  }
  renderTransfers();
  runUploads();
});

$("url-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("url-input");
  const url = input.value.trim();
  if (!url) return;
  const ok = await act("/api/files/url", { method: "POST", json: { url } });
  if (ok) {
    input.value = "";
    toast(t("url_started"));
  }
  loadFiles();
});

$("merge-selected").addEventListener("click", () => {
  const ids = [...selected];
  if (ids.length < 2) return;
  const name = prompt(t("merge_name_q"), "");
  if (name === null) return;
  act("/api/compress/merge", { method: "POST", json: { file_ids: ids, name: name.trim() || null } }, () => {
    selected.clear();
    loadFiles();
  });
});

$("merge-all").addEventListener("click", () => {
  if (!confirm(t("merge_q"))) return;
  act("/api/compress/merge", { method: "POST", json: {} }, loadFiles);
});

$("reclaim").addEventListener("click", () => {
  act("/api/compress/reclaim", { method: "POST" }, () => toast(t("reclaim_started")));
});

function days(value) {
  return value ? Number(value) : null;
}

function term(role, n) {
  return role === "vip" && n ? t("days_short", { n }) : "";
}

function who(r) {
  return r.tg_username ? `@${r.tg_username}` : `tg ${r.tg_id}`;
}

async function loadRequests() {
  const res = await api("/api/admin/requests");
  if (!res.ok) return;
  const list = res.data;
  if (!list.length) {
    $("requests").replaceChildren(el("li", "empty", t("requests_empty")));
    return;
  }
  $("requests").replaceChildren(
    ...list.map((r) => {
      const li = el("li", "item");
      const info = el("div", "item-info");
      info.append(el("div", "item-title", who(r)));
      info.append(el("div", "item-sub", [r.message, date(r.created_at)].filter(Boolean).join(" · ")));
      const side = el("div", "item-side");
      if (r.status === "pending") {
        const decide = (role) =>
          act(
            `/api/admin/requests/${r.id}/approve`,
            { method: "POST", json: { role, days: role === "vip" ? days($("req-days").value) : null } },
            () => {
              toast(t("approved_toast"));
              loadRequests();
            }
          );
        side.append(
          button(t("approve_user"), "mini", () => decide("user")),
          button(t("approve_vip"), "mini", () => decide("vip")),
          button(t("reject"), "mini danger", () =>
            act(`/api/admin/requests/${r.id}/reject`, { method: "POST" }, loadRequests)
          )
        );
      } else {
        side.append(el("span", `state ${r.status}`, t(r.status === "approved" ? "request_approved" : "request_rejected")));
      }
      li.append(info, side);
      return li;
    })
  );
}

function inviteState(i) {
  if (i.used_at) return { text: `${t("token_used")}${i.used_by_name ? `: ${i.used_by_name}` : ""}`, cls: "approved" };
  if (new Date(i.expires_at) < new Date()) return { text: t("token_expired"), cls: "rejected" };
  return { text: t("token_active", { date: date(i.expires_at) }), cls: "pending" };
}

async function loadInvites() {
  const res = await api("/api/admin/invites");
  if (!res.ok) return;
  const list = res.data;
  if (!list.length) {
    $("invites").replaceChildren(el("li", "empty", t("tokens_empty")));
    return;
  }
  $("invites").replaceChildren(
    ...list.map((i) => {
      const state = inviteState(i);
      const li = el("li", "item");
      const info = el("div", "item-info");
      const title = el("div", "item-title mono", i.token);
      title.append(" ", el("span", `badge ${i.role}`, roleName(i.role) + term(i.role, i.role_days)));
      info.append(title, el("div", "item-sub", [i.note, date(i.created_at)].filter(Boolean).join(" · ")));
      const side = el("div", "item-side");
      side.append(el("span", `state ${state.cls}`, state.text));
      if (!i.used_at) {
        side.append(
          button(t("copy"), "mini", () => copy(i.token)),
          button(t("delete"), "mini danger", () =>
            act(`/api/admin/invites/${i.id}`, { method: "DELETE" }, loadInvites)
          )
        );
      }
      li.append(info, side);
      return li;
    })
  );
}

$("invite-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const role = $("invite-role").value;
  const json = {
    role,
    note: $("invite-note").value,
    days: role === "vip" ? days($("invite-days").value) : null,
  };
  const data = await act("/api/admin/invites", { method: "POST", json });
  if (!data) return;
  $("invite-note").value = "";
  const box = $("new-token");
  box.hidden = false;
  box.replaceChildren(
    el("span", "token mono", data.token),
    el("span", "badge " + data.role, roleName(data.role) + term(data.role, data.role_days)),
    button(t("copy"), "mini", () => copy(data.token))
  );
  loadInvites();
});

async function loadUsers() {
  const res = await api("/api/admin/users");
  if (!res.ok) return;
  $("users").replaceChildren(
    ...res.data.map((u) => {
      const own = me && u.id === me.id;
      const li = el("li", "item");
      const info = el("div", "item-info");
      const sub = [];
      if (u.blocked) sub.push(t("blocked"));
      sub.push(t("user_sub", { used: u.used, total: u.total }));
      if (u.role_until) sub.push(t("until", { date: date(u.role_until) }));
      if (u.tg_id) sub.push(t("tg_bound"));
      sub.push(date(u.created_at));
      info.append(
        el("div", "item-title", own ? `${u.username} (${t("you")})` : u.username),
        el("div", "item-sub", sub.join(" · "))
      );
      const side = el("div", "item-side");
      const select = el("select");
      const staff = u.role === "admin" || u.role === "creator";
      const locked = own || u.role === "creator" || (staff && me.role !== "creator");
      const choices = me.role === "creator" ? ["user", "vip", "admin"] : ["user", "vip"];
      if (u.role === "creator") choices.push("creator");
      for (const value of choices) {
        const option = el("option", "", roleName(value));
        option.value = value;
        option.selected = value === u.role;
        select.append(option);
      }
      select.disabled = locked;
      select.addEventListener("change", async () => {
        let n = null;
        if (select.value === "vip") {
          const answer = prompt(t("vip_days_q"), "30");
          if (answer === null) {
            loadUsers();
            return;
          }
          n = days(answer.trim());
          if (answer.trim() && !n) {
            toast(t("days_number"));
            loadUsers();
            return;
          }
        }
        const ok = await act(`/api/admin/users/${u.id}`, {
          method: "PATCH",
          json: { role: select.value, days: n },
        });
        if (ok) toast(t("role_changed"));
        loadUsers();
      });
      side.append(select);
      if (!locked) {
        side.append(
          button(t("password_btn"), "mini", async () => {
            const answer = prompt(t("new_password_q"), "");
            if (answer === null) return;
            const data = await act(`/api/admin/users/${u.id}/password`, {
              method: "POST",
              json: { password: answer || null },
            });
            if (data) prompt(t("new_password_show"), data.password);
          })
        );
      }
      if (!locked && !staff) {
        side.append(
          button(t(u.blocked ? "unblock" : "block"), "mini", async () => {
            if (!u.blocked && !confirm(t("block_q", { name: u.username }))) return;
            const ok = await act(`/api/admin/users/${u.id}/block`, {
              method: "POST",
              json: { blocked: !u.blocked },
            });
            if (ok) loadUsers();
          })
        );
      }
      if (!locked) {
        side.append(
          button(t("delete"), "mini danger", () => {
            if (confirm(t("delete_user_q", { name: u.username }))) {
              act(`/api/admin/users/${u.id}`, { method: "DELETE" }, loadUsers);
            }
          })
        );
      }
      li.append(info, side);
      return li;
    })
  );
}

function statCard(label, value) {
  const card = el("div", "stat");
  card.append(el("div", "stat-value", String(value)), el("div", "stat-label", label));
  return card;
}

function statRows(node, rows, empty) {
  node.replaceChildren(
    ...(rows.length
      ? rows.map(([title, value]) => {
          const li = el("li", "item");
          li.append(el("div", "item-title", title), el("span", "state", String(value)));
          return li;
        })
      : [el("li", "empty", empty)])
  );
}

async function loadStats() {
  const res = await api("/api/admin/stats");
  if (!res.ok) return;
  const d = res.data;
  const roles = d.roles || {};
  $("stat-cards").replaceChildren(
    statCard(t("stat_today"), d.searches_today),
    statCard(t("stat_30"), d.searches_30d),
    statCard(t("stat_users"), Object.values(roles).reduce((x, y) => x + y, 0)),
    statCard(t("stat_files"), d.files.files),
    statCard(t("stat_records"), d.files.records),
    statCard(t("stat_db"), size(d.db_bytes))
  );
  const max = Math.max(1, ...d.per_day.map((p) => p.searches));
  $("stat-chart").replaceChildren(
    ...d.per_day.map((p) => {
      const bar = el("div", "chart-bar");
      bar.style.height = `${Math.max(2, Math.round((p.searches / max) * 100))}%`;
      bar.title = `${p.day}: ${p.searches}`;
      return bar;
    })
  );
  statRows($("stat-queries"), d.top_queries.map((q) => [q.query, q.n]), t("no_queries"));
  statRows($("stat-users"), d.top_users.map((u) => [u.username, u.total]), t("no_data"));
}

async function loadMissed() {
  const res = await api("/api/admin/missed");
  if (!res.ok) return;
  if (!res.data.length) {
    $("missed").replaceChildren(el("li", "empty", t("missed_empty")));
    return;
  }
  $("missed").replaceChildren(
    ...res.data.map((m) => {
      const li = el("li", "item");
      const info = el("div", "item-info");
      info.append(el("div", "item-title", m.query), el("div", "item-sub", date(m.last)));
      const side = el("div", "item-side");
      side.append(el("span", "state", t("missed_times", { n: m.n })));
      li.append(info, side);
      return li;
    })
  );
}

$("missed-clear").addEventListener("click", () => {
  if (confirm(t("history_clear_q"))) act("/api/admin/missed", { method: "DELETE" }, loadMissed);
});

function backupStatusText(s) {
  if (!s) return "";
  const action = t(s.action === "restore" ? "act_restore" : "act_backup");
  const file = s.file || "";
  if (s.state === "running") return t("backup_running", { action, file });
  if (s.state === "ok") {
    const text = t("backup_ok", { action, file });
    return s.action === "restore" ? `${text}, ${t("backup_restart")}` : text;
  }
  return t("backup_failed", { action, file, message: s.message || "" });
}

async function loadBackups() {
  const res = await api("/api/admin/backups");
  if (!res.ok) return;
  const box = $("backup-status");
  const text = backupStatusText(res.data.status);
  box.hidden = !text;
  box.textContent = text;
  box.className = `status ${res.data.status ? res.data.status.state : ""}`;
  const items = res.data.items;
  if (!items.length) {
    $("backups").replaceChildren(el("li", "empty", t("backup_empty")));
    return;
  }
  $("backups").replaceChildren(
    ...items.map((b) => {
      const li = el("li", "item");
      const info = el("div", "item-info");
      info.append(el("div", "item-title mono", b.name), el("div", "item-sub", `${date(b.at * 1000)} · ${size(b.size)}`));
      const side = el("div", "item-side");
      side.append(
        button(t("backup_download"), "mini", () =>
          download(`/api/admin/backups/${encodeURIComponent(b.name)}`, b.name)
        ),
        button(t("backup_restore"), "mini danger", () => {
          if (!confirm(t("backup_confirm", { name: b.name }))) return;
          act("/api/admin/backups/restore", { method: "POST", json: { name: b.name } }, () => {
            toast(t("backup_queued"));
            loadBackups();
          });
        })
      );
      li.append(info, side);
      return li;
    })
  );
}

$("backup-create").addEventListener("click", () => {
  act("/api/admin/backups", { method: "POST" }, () => {
    toast(t("backup_queued"));
    setTimeout(loadBackups, 1500);
  });
});

function auditRow(e) {
  const li = el("li", "item");
  const info = el("div", "item-info");
  const label = DICT[LANG][`a_${e.action}`] || e.action;
  const title = `${label}${e.actor_name ? ` · ${e.actor_name}` : ""}`;
  const parts = e.details
    ? Object.entries(e.details)
        .filter(([, v]) => v !== null && v !== "")
        .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`)
    : [];
  info.append(el("div", "item-title", title), el("div", "item-sub detail", [date(e.at), ...parts].join(" · ")));
  li.append(info);
  return li;
}

async function loadAudit(reset) {
  if (reset) auditBefore = null;
  const params = new URLSearchParams({ limit: "50" });
  if (auditBefore) params.set("before", String(auditBefore));
  if ($("audit-action").value) params.set("action", $("audit-action").value);
  if ($("audit-actor").value.trim()) params.set("actor", $("audit-actor").value.trim());
  const res = await api(`/api/admin/audit?${params}`);
  if (!res.ok) return;
  const rows = res.data.items.map(auditRow);
  if (reset) {
    $("audit").replaceChildren(...(rows.length ? rows : [el("li", "empty", t("audit_empty"))]));
    const kinds = await api("/api/admin/audit/actions");
    if (kinds.ok) {
      const select = $("audit-action");
      const value = select.value;
      select.replaceChildren(new Option(t("all_actions"), ""));
      kinds.data.forEach((a) => select.append(new Option(DICT[LANG][`a_${a}`] || a, a)));
      select.value = value;
    }
  } else {
    $("audit").append(...rows);
  }
  const items = res.data.items;
  auditBefore = items.length ? items[items.length - 1].id : auditBefore;
  $("audit-more").hidden = !res.data.more;
}

$("audit-form").addEventListener("submit", (e) => {
  e.preventDefault();
  loadAudit(true);
});

$("audit-more").addEventListener("click", () => loadAudit(false));

document.querySelectorAll("[data-auth]").forEach((node) => {
  node.addEventListener("click", () => {
    const mode = node.dataset.auth;
    document.querySelectorAll("[data-auth]").forEach((n) => n.classList.toggle("active", n === node));
    $("login-form").hidden = mode !== "login";
    $("register-form").hidden = mode !== "register";
    $("auth").querySelector("h1").textContent = t(mode === "login" ? "auth_title" : "register");
  });
});

async function enter(url, json) {
  const res = await api(url, { method: "POST", json });
  if (!res.ok) {
    toast(detail(res));
    return;
  }
  await boot();
}

$("login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  enter("/api/auth/login", { username: $("login-name").value, password: $("login-pass").value });
});

$("register-form").addEventListener("submit", (e) => {
  e.preventDefault();
  enter("/api/auth/register", {
    token: $("reg-token").value,
    username: $("reg-name").value,
    password: $("reg-pass").value,
  });
});

$("logout").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  me = null;
  current = null;
  $("results").replaceChildren();
  $("result-tools").hidden = true;
  $("more").hidden = true;
  showAuth();
});

function refreshLang() {
  applyStatic();
  document.title = t("title");
  if (!me) return;
  renderMe();
  renderNav();
  switchTab(tab);
  if (current && current.items.length) {
    refreshTools();
    drawResults();
  }
}

document.querySelectorAll("[data-lang]").forEach((node) => {
  node.addEventListener("click", () => {
    setLang(node.dataset.lang);
    refreshLang();
  });
});

async function boot() {
  const res = await api("/api/auth/me");
  if (!res.ok) {
    me = null;
    showAuth();
    return;
  }
  me = res.data;
  $("login-pass").value = "";
  $("reg-pass").value = "";
  showApp();
}

setLang(detectLang());
applyStatic();
document.title = t("title");
boot();


const THEMES = [
  ["hacker", "#00ff66"],
  ["cyber", "#00e5ff"],
  ["amber", "#ffb000"],
  ["violet", "#8b5cf6"],
  ["light", "#0a8f4a"],
  ["furry", "#ff8a3d"],
  ["custom", "linear-gradient(135deg,#ff3d6e,#3d7bff)"],
];
const CUSTOM_VARS = ["--bg", "--text", "--accent", "--on-accent"];

function readStored(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : raw;
  } catch {
    return fallback;
  }
}

function writeStored(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    return;
  }
}

function onColor(hex) {
  const n = parseInt(hex.slice(1), 16);
  const lum = (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
  return lum > 0.6 ? "#101010" : "#ffffff";
}

function applyTheme(name) {
  const root = document.documentElement;
  root.dataset.theme = name;
  writeStored("theme", name);
  for (const v of CUSTOM_VARS) root.style.removeProperty(v);
  if (name === "custom") {
    const c = customColors();
    root.style.setProperty("--bg", c.bg);
    root.style.setProperty("--text", c.text);
    root.style.setProperty("--accent", c.accent);
    root.style.setProperty("--on-accent", c.on);
  }
  document.querySelectorAll(".theme-opt").forEach((b) => b.classList.toggle("active", b.dataset.theme === name));
}

function customColors() {
  try {
    const saved = JSON.parse(readStored("themeCustom", "null"));
    if (saved) return saved;
  } catch {
    return { bg: "#101418", text: "#e6edf3", accent: "#ff3d6e", on: "#ffffff" };
  }
  return { bg: "#101418", text: "#e6edf3", accent: "#ff3d6e", on: "#ffffff" };
}

function setupThemes() {
  const list = $("theme-list");
  for (const [name, color] of THEMES) {
    const dot = el("span", "theme-dot");
    dot.style.background = color;
    const opt = el("button", "theme-opt");
    opt.type = "button";
    opt.dataset.theme = name;
    const label = el("span", "", t(`theme_${name}`));
    label.dataset.i18n = `theme_${name}`;
    opt.append(dot, label);
    opt.addEventListener("click", () => {
      applyTheme(name);
    });
    list.append(opt);
  }
  const colors = customColors();
  const inputs = { accent: $("c-accent"), bg: $("c-bg"), text: $("c-text") };
  for (const key of Object.keys(inputs)) {
    inputs[key].value = colors[key];
    inputs[key].addEventListener("input", () => {
      const next = {
        accent: inputs.accent.value,
        bg: inputs.bg.value,
        text: inputs.text.value,
      };
      next.on = onColor(next.accent);
      writeStored("themeCustom", JSON.stringify(next));
      applyTheme("custom");
    });
  }
  $("theme-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    $("theme-pop").hidden = !$("theme-pop").hidden;
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".theme-wrap")) $("theme-pop").hidden = true;
  });
  applyTheme(document.documentElement.dataset.theme || "hacker");
}

setupThemes();


async function loadFurryImages() {
  try {
    const res = await fetch("/api/furry");
    if (!res.ok) return;
    const list = await res.json();
    if (!list.length) return;
    const pool = [...list].sort(() => Math.random() - 0.5);
    const art = document.querySelectorAll(".furry-art img");
    art.forEach((img, i) => {
      img.src = pool[i % pool.length];
    });
  } catch {
    return;
  }
}

document.querySelectorAll(".furry-art img").forEach((img) => {
  const fallback = img.getAttribute("src");
  img.addEventListener("error", () => {
    if (img.getAttribute("src") !== fallback) img.src = fallback;
  });
});

loadFurryImages();
