// Collections, Explore, Timeline (chronicle), People and Add & process views.
// Builds on the helpers in app.js (node, button, api, number, recorded, timestamp, badge, summary, table, bars,
// label, showRecording, correctionForm). Views are addressed by the URL hash, so every view can be bookmarked.

let vocab = null, lastExplore = {unit: "items"}, chronicleState = null, jobTimer = null;
// Names come from the archive (participants.py), never from this file.
const everyone = () => (vocab?.participants.people || []).map(p => [p.name, p.name]);
const speakers = () => (vocab?.speakers || []).map(name => [name, name]);
const ownerName = () => vocab?.participants.owner || "the archive owner";
const ownerLabel = () => vocab?.participants.owner_label || "";
const nameOf = person => vocab?.participants.people.find(p => p.label === person)?.name || person;
const UNIT_LABELS = {items: "Themes", facts: "Facts", moments: "Transcript moments", mentions: "Animal and subject mentions", recordings: "Recordings"};
const SORT_LABELS = {newest: "Newest first", oldest: "Oldest first", relevance: "Best text match", longest: "Longest recording",
                     intensity: "Most emotionally intense", confidence: "Highest score", mentions: "Most-mentioned ideas"};
const GROUP_LABELS = {"": "No grouping", year: "Year", month: "Month", thread: "Conversation", speaker: "Speaker", type: "Theme type",
                      area: "Subject area", kind: "Fact kind", value: "Animal or subject", owner: "Whose idea", group: "Idea group"};
const TYPE_ICONS = {story_idea: "✎", invention: "⚙", theory: "✦", explanation: "∑", animal: "🐾", death: "✝", emotional: "♥",
                    dream: "☾", memory: "⌛", recommendation: "★", advice: "➜", funny: "☺"};
const MARKER_TYPES = ["story_idea", "death", "invention", "theory", "explanation", "emotional", "dream", "memory", "animal", "recommendation"];

async function vocabulary() { return vocab || (vocab = await api("/api/vocabulary")); }
function typeLabel(id) { return vocab?.types.find(t => t.id === id)?.label || label(id); }
function subjectLabel(id) { return vocab?.subjects.find(s => s.id === id)?.label || label(id); }
function topicLabel(id) { return vocab?.topics.find(t => t.id === id)?.label || label(id); }
function shortDate(value) { return value ? value.slice(0, 10) : "–"; }
function span(first, last) { return first ? (shortDate(first) === shortDate(last) ? shortDate(first) : shortDate(first) + " → " + shortDate(last)) : "–"; }
function begin(name) {
  sequence++;
  tab(name);
  message.textContent = "";
  content.replaceChildren(node("p", "Loading…", "empty"));
  return sequence;
}
function stale(request) { return request !== sequence; }
function fail(request, error) { if (!stale(request)) content.replaceChildren(node("p", error.message, "error")); }

// ------------------------------------------------------------------------------------------------ routing

function hashFor(view, arg, params) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    const text = Array.isArray(value) ? value.join(",") : value;
    if (text !== "" && text != null && text !== false) query.set(key, text);
  }
  const q = query.toString();
  return "#" + view + (arg ? "/" + encodeURIComponent(arg) : "") + (q ? "?" + q : "");
}
function go(view, arg, params) {
  const next = hashFor(view, arg, params);
  if (location.hash === next) route(); else location.hash = next;
}
const ROUTES = {
  collections: () => showCollections(), collection: (arg, p) => showCollection(arg, p), group: arg => showGroup(arg),
  animals: (arg, p) => showAnimals(p), animal: (arg, p) => showAnimal(arg, p), subjects: (arg, p) => showSubjects(p),
  explore: (arg, p) => showExplore(p), timeline: (arg, p) => showChronicle(p), people: () => showPeople(),
  person: arg => showPerson(arg), library: () => showLibrary(), speaking: () => showSpeaking(),
};
function route() {
  const raw = location.hash.slice(1);
  if (!raw) return;
  const [path, query] = raw.split("?");
  const [view, ...rest] = path.split("/");
  const handler = ROUTES[view];
  if (!handler) return;
  if (jobTimer && view !== "library") { clearTimeout(jobTimer); jobTimer = null; }
  handler(rest.length ? decodeURIComponent(rest.join("/")) : "", Object.fromEntries(new URLSearchParams(query || "")));
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------------------------------- shared cards

function chip(text, onClick, title) {
  const item = onClick ? button(text, onClick, "chip-button") : node("span", text, "chip static");
  if (title) item.title = title;
  return item;
}
function chips(values, onClick) {
  const row = node("div", undefined, "chip-row");
  for (const value of values.filter(Boolean)) row.append(chip(String(value), onClick ? () => onClick(value) : null));
  return row;
}
function quoteBlock(text) {
  const q = node("blockquote");
  q.append(badge("Transcript", "source"), document.createTextNode(" " + (text || "")));
  return q;
}
function interpretation(text) {
  const p = node("p");
  p.append(badge("Interpretation", "interp"), document.createTextNode(" " + (text || "")));
  return p;
}
function playButton(hit) {
  return button(hit.start_ms == null ? "Open recording" : "Play " + timestamp(hit.start_ms),
    () => showRecording(hit.recording_id, {start_ms: hit.start_ms, quote: hit.quote, description: hit.interpretation || hit.description,
                                           segment_id: hit.segment_id, segment_end_id: hit.segment_end_id}));
}
function intensityDots(value) {
  const span = node("span", "●".repeat(value || 0) + "○".repeat(5 - (value || 0)), "dots");
  span.title = "Emotional depth " + (value || 0) + " of 5 (model estimate)";
  return span;
}
function metaLine(hit) {
  const who = nameOf(hit.speaker || ""), partner = nameOf(hit.thread || "");
  const direction = !hit.thread || hit.thread === "Unassigned" ? "" : who === partner ? "to " + ownerName() : "to " + partner;
  return node("div", [who, direction, recorded(hit.date, hit.zone)].filter(Boolean).join(" · "), "meta");
}
function itemCard(item, {showGroup = true, refresh} = {}) {
  const card = node("article", undefined, "card item-card");
  const head = node("div", undefined, "item-head");
  head.append(node("span", (TYPE_ICONS[item.type] || "•") + " " + (item.type_label || typeLabel(item.type)), "type-tag " + item.type));
  if (item.fiction) head.append(badge("fiction", "partial"));
  if (item.intensity) head.append(intensityDots(item.intensity));
  card.append(head, node("h3", item.title), metaLine(item));
  card.append(interpretation(item.interpretation));
  if (item.details?.length) {
    const list = node("ul", undefined, "details");
    for (const d of item.details) list.append(node("li", d));
    card.append(list);
  }
  const sameAsAnimal = item.concept && item.animal && item.concept.toLowerCase().replace(/[\s-]/g, "") === item.animal.replace(/[\s-]/g, "");
  const tags = [item.owner && "whose: " + item.owner, item.area && label(item.area), sameAsAnimal ? null : item.concept, item.animal && "🐾 " + item.animal,
                ...(item.people || []).map(p => "with " + p), ...(item.emotions || [])];
  if (tags.filter(Boolean).length) card.append(chips(tags));
  if (item.event_time?.expression) card.append(node("div", "When: “" + item.event_time.expression + "”" + (item.event_time.earliest ? " → " + span(item.event_time.earliest, item.event_time.latest_exclusive) : " (before the recording)"), "meta"));
  card.append(quoteBlock(item.quote));
  const actions = node("div", undefined, "actions");
  actions.append(playButton(item));
  if (showGroup && item.group_key && item.group_items > 1) actions.append(button("All " + item.group_items + " mentions of this", () => go("group", item.group_key)));
  else if (showGroup && item.group_key) actions.append(button("Details", () => go("group", item.group_key)));
  card.append(actions);
  card.append(itemTools(item, refresh));
  return card;
}
function itemTools(item, refresh) {
  const box = node("div", undefined, "tools");
  const send = async (action, updated, reason) => {
    await api("/api/correct", {type: "item", item_key: item.item_key, action, updated, reason});
    if (refresh) refresh();
  };
  const forms = node("div");
  forms.append(
    correctionForm([["action", "Action", [["reject", "Not a real item"], ["restore", "Restore"]], "select"]], "Save", (v, r) => send(v.action, null, r)),
    correctionForm([["title", "New title", item.title]], "Retitle", (v, r) => send("retitle", {title: v.title}, r)),
    correctionForm([["type", "Move to collection", (vocab?.types || []).map(t => [t.id, t.label]), "select"]], "Change type", (v, r) => send("retype", {type: v.type}, r)),
    correctionForm([["to", "Same idea as item key", ""]], "Merge into", (v, r) => send("move", {to: v.to}, r)),
    correctionForm([["title", "Name for the whole group", item.group_title || item.title]], "Rename group", (v, r) => send("rename_group", {title: v.title}, r)),
  );
  forms.append(node("p", "Item key: " + item.item_key, "meta path"));
  box.append(summary("Correct", forms));
  return box;
}
function factCard(fact) {
  const card = node("article", undefined, "card compact");
  card.append(node("div", label(fact.kind) + " · " + label(fact.modality) + (fact.importance ? " · " + fact.importance + " importance" : ""), "meta"));
  card.append(interpretation(fact.interpretation), metaLine(fact));
  if (fact.event_time?.expression || fact.event_time?.earliest) card.append(node("div", "Happened: " + (fact.event_time.expression ? "“" + fact.event_time.expression + "” → " : "") + span(fact.event_time.earliest, fact.event_time.latest_exclusive), "meta"));
  card.append(quoteBlock(fact.quote), playButton(fact));
  return card;
}
function mentionCard(m) {
  const card = node("article", undefined, "card compact");
  card.append(node("div", (m.facet === "animal" ? "🐾 " + m.value + " · " + m.family : subjectLabel(m.value)) + " · matched “" + m.surface + "”", "meta"));
  card.append(metaLine(m), quoteBlock(m.quote), playButton(m));
  return card;
}
function momentCard(m) {
  const card = node("article", undefined, "card compact");
  card.append(metaLine(m), quoteBlock(m.snippet || m.quote), playButton(m));
  return card;
}
function recordingCard(r) {
  const card = node("article", undefined, "card compact");
  card.append(metaLine(r), node("div", "Length " + timestamp(r.duration_ms) + " · " + number(r.characters) + " characters", "meta"));
  card.append(node("p", (r.quote || "").slice(0, 320) + "…"), playButton(r));
  return card;
}
function resultCard(result, refresh) {
  return {items: () => itemCard(result, {refresh}), facts: () => factCard(result), mentions: () => mentionCard(result),
          moments: () => momentCard(result), recordings: () => recordingCard(result)}[result.unit]();
}
function pager(page, size, total, onPage) {
  const bar = node("div", undefined, "pager");
  const pages = Math.max(1, Math.ceil(total / size));
  if (page > 0) bar.append(button("← Previous", () => onPage(page - 1)));
  bar.append(node("span", "Page " + (page + 1) + " of " + pages, "meta"));
  if (page + 1 < pages) bar.append(button("Next →", () => onPage(page + 1)));
  return bar;
}
function progressNotice(progress) {
  if (!progress || !progress.revision) return node("p", "The themes pass has not started. Collections fill in as it runs (Add & process).", "notice");
  const share = progress.recordings ? progress.complete / progress.recordings : 0;
  const box = node("div", undefined, "notice");
  const meter = node("div", undefined, "meter");
  const fill = node("span");
  fill.style.width = Math.round(share * 100) + "%";
  meter.append(fill);
  box.append(node("div", `Themes pass: ${number(progress.complete)} of ${number(progress.recordings)} recordings read (${Math.round(share * 100)}%). ` +
    (share < 1 ? "Counts below grow as it runs. Recordings most likely to contain stories, ideas and memories are read first." : "Complete."), "meta"), meter);
  return box;
}

// -------------------------------------------------------------------------------------------- collections

async function showCollections() {
  const request = begin("collections");
  try {
    const [data] = await Promise.all([api("/api/collections"), vocabulary()]);
    if (stale(request)) return;
    const page = node("div");
    page.append(node("h2", "Collections"), node("p", "Browse everything of one kind across all conversations. Each idea, story or event is grouped across the recordings that mention it.", "meta"));
    page.append(progressNotice(data.progress));
    const grid = node("div", undefined, "tile-grid");
    for (const c of data.collections) {
      const tile = button("", () => go("collection", c.type), "tile");
      tile.append(node("span", TYPE_ICONS[c.type] || "•", "tile-icon"), node("strong", c.label),
                  node("span", number(c.groups) + " groups · " + number(c.items) + " mentions", "meta"),
                  node("span", c.first ? span(c.first, c.last) : "Not found yet", "meta"), node("span", c.description, "tile-desc"));
      grid.append(tile);
    }
    const animalTile = button("", () => go("animals"), "tile");
    animalTile.append(node("span", "🐾", "tile-icon"), node("strong", "Every animal"),
      node("span", number(data.animals.species) + " kinds · " + number(data.animals.recordings) + " recordings", "meta"),
      node("span", data.animals.top.slice(0, 8).map(a => a.value).join(", "), "tile-desc"));
    const subjectTile = button("", () => go("subjects"), "tile");
    subjectTile.append(node("span", "∫", "tile-icon"), node("strong", "Subjects"),
      node("span", data.subject_areas.map(a => a.area).join(" · "), "tile-desc"),
      node("span", "Math, quantum mechanics, physics, mind, life sciences, creative work and more, tagged in every recording", "meta"));
    const peopleTile = button("", () => go("people"), "tile");
    peopleTile.append(node("span", "☺", "tile-icon"), node("strong", "People"), node("span", everyone().map(([name]) => name).join(", ") + " and everyone they talk about", "tile-desc"));
    grid.prepend(animalTile);
    grid.append(subjectTile, peopleTile);
    page.append(grid, node("p", data.count_definition, "meta"));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

function filterBar(fields, values, onChange) {
  // fields: [name, label, kind, options]; kind is select | text | number | date | checkbox
  const bar = node("form", undefined, "filter-bar");
  for (const [name, title, kind, options] of fields) {
    const wrap = node("label", title);
    let input;
    if (kind === "select") {
      input = node("select");
      for (const [value, text] of options) { const o = node("option", text); o.value = value; input.append(o); }
    } else {
      input = node("input");
      input.type = kind;
      if (options) Object.assign(input, options);
    }
    input.name = name;
    if (kind === "checkbox") input.checked = values[name] === "1"; else input.value = values[name] || "";
    input.addEventListener("change", () => onChange(read()));
    if (kind === "text") input.addEventListener("keydown", event => { if (event.key === "Enter") { event.preventDefault(); onChange(read()); } });
    wrap.append(input);
    bar.append(wrap);
  }
  function read() {
    const out = {};
    for (const el of bar.elements) if (el.name) out[el.name] = el.type === "checkbox" ? (el.checked ? "1" : "") : el.value;
    return out;
  }
  return bar;
}
const COMMON_FILTERS = () => [
  ["q", "Search", "text", {placeholder: "words, \"a phrase\", -exclude"}],
  ["owner", "Whose", "select", [["", "Anyone"], ...everyone()]],
  ["speaker", "Said by", "select", [["", "Anyone"], ...speakers()]],
  ["thread", "Conversation", "select", [["", "All"], ...(vocab?.threads || []).map(t => [t, t])]],
  ["area", "Subject area", "select", [["", "Any"], ...(vocab?.areas || []).map(a => [a, label(a)])]],
  ["emotion", "Emotion", "select", [["", "Any"], ...(vocab?.emotions || []).map(e => [e, e])]],
  ["min_intensity", "Depth at least", "select", [["", "Any"], ["2", "2"], ["3", "3"], ["4", "4"], ["5", "5"]]],
  ["start", "From", "date"], ["end", "Before", "date"],
];

async function showCollection(type, params) {
  const request = begin("collections");
  try {
    await vocabulary();
    const view = params.view || "groups";
    const query = {...params, type, size: 60};
    delete query.view;
    const data = view === "groups" ? await api("/api/collections/groups?" + new URLSearchParams(query))
                                   : await api("/api/explore?" + new URLSearchParams({...query, unit: "items", size: 40}));
    if (stale(request)) return;
    const meta = vocab.types.find(t => t.id === type) || {label: label(type), description: ""};
    const page = node("div");
    page.append(node("div", undefined, "crumbs"));
    page.firstChild.append(button("← Collections", () => go("collections")));
    page.append(node("h2", (TYPE_ICONS[type] || "") + " " + meta.label), node("p", "Every " + meta.description + ".", "meta"));
    const fields = [...COMMON_FILTERS(),
      ["fiction", "Fiction", "select", [["", "Either"], ["1", "Fiction only"], ["0", "Real life only"]]],
      ["sort", "Sort", "select", view === "groups"
        ? [["mentions", "Most mentioned"], ["recordings", "Most recordings"], ["newest", "Most recent"], ["oldest", "Earliest"], ["span", "Longest-running"], ["intensity", "Deepest"], ["title", "A–Z"]]
        : Object.entries(SORT_LABELS)],
      ["view", "Show", "select", [["groups", "Grouped ideas"], ["items", "Every mention"]]]];
    page.append(filterBar(fields, {...params, view}, values => go("collection", type, values)));
    if (view === "groups") {
      page.append(node("p", number(data.total) + " groups from " + number(data.items) + " mentions. " + data.count_definition, "meta"));
      const list = node("div", undefined, "group-grid");
      for (const g of data.groups) list.append(groupCard(g));
      if (!data.groups.length) list.append(node("p", "Nothing found yet with these filters.", "empty"));
      page.append(list, pager(data.page, data.size, data.total, p => go("collection", type, {...params, page: p})));
    } else {
      page.append(node("p", number(data.total) + " mentions in " + number(data.recordings) + " recordings.", "meta"));
      const list = node("div", undefined, "stack");
      for (const item of data.results) list.append(itemCard(item, {refresh: () => showCollection(type, params)}));
      page.append(list, pager(data.page, data.size, data.total, p => go("collection", type, {...params, page: p})));
    }
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

function groupCard(g) {
  const card = node("article", undefined, "card group-card");
  const head = node("div", undefined, "item-head");
  head.append(node("span", (TYPE_ICONS[g.type] || "•") + " " + g.type_label, "type-tag " + g.type));
  if (g.fiction) head.append(badge("fiction", "partial"));
  if (g.max_intensity) head.append(intensityDots(g.max_intensity));
  const title = button(g.title, () => go("group", g.key), "title-link");
  card.append(head, title);
  card.append(node("div", number(g.items) + (g.items === 1 ? " mention" : " mentions") + " · " + number(g.recordings) + " recordings · " + span(g.first, g.last), "meta"));
  card.append(node("p", g.summary, "summary-text"));
  card.append(chips([...g.owners.map(o => "whose: " + o), ...g.areas.map(label), ...g.concepts, ...g.animals.map(a => "🐾 " + a), ...g.emotions]));
  const actions = node("div", undefined, "actions");
  actions.append(button("Open", () => go("group", g.key)), playButton({...g.preview, interpretation: g.summary}));
  card.append(actions);
  return card;
}

async function showGroup(key) {
  const request = begin("collections");
  try {
    await vocabulary();
    const data = await api("/api/collections/group/" + key);
    if (stale(request)) return;
    const page = node("div");
    const crumbs = node("div", undefined, "crumbs");
    crumbs.append(button("← " + data.type_label, () => go("collection", data.type)));
    page.append(crumbs, node("h2", (TYPE_ICONS[data.type] || "") + " " + data.title));
    page.append(node("p", number(data.items.length) + " mentions in " + number(data.recordings) + " recordings · " + span(data.first, data.last), "meta"));
    if (data.recurring_details.length) page.append(node("h3", "Details that come up more than once"), chips(data.recurring_details));
    const dossierBox = node("div", undefined, "dossier");
    const write = async refresh => {
      dossierBox.replaceChildren(node("p", "The local model is reading every mention…", "meta"));
      try { renderDossier(dossierBox, await api("/api/dossier", {key, refresh}), () => write(true)); }
      catch (error) { dossierBox.replaceChildren(node("p", error.message, "error")); }
    };
    dossierBox.append(button("Write a cited dossier with the local model", () => write(false)));
    page.append(dossierBox);
    page.append(node("h3", "Every mention, oldest first"));
    const list = node("div", undefined, "stack");
    for (const item of data.items) list.append(itemCard(item, {showGroup: false, refresh: () => showGroup(key)}));
    page.append(list);
    page.append(button("Open these in Explore", () => go("explore", "", {unit: "items", group_key: key})));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

function renderDossier(box, result, regenerate) {
  box.replaceChildren();
  if (result.notice) { box.append(node("p", result.notice, "notice")); return; }
  const cite = sources => {
    const wrap = node("span", undefined, "cites");
    for (const n of sources) {
      const source = result.sources[n - 1];
      const b = button("[" + n + "]", () => showRecording(source.recording_id, {start_ms: source.start_ms, quote: source.quote}), "cite");
      b.title = (source.speaker || "") + " · " + shortDate(source.date) + ": " + (source.quote || "").slice(0, 140);
      wrap.append(b);
    }
    return wrap;
  };
  const sentence = entry => { const p = node("p"); p.append(document.createTextNode(entry.text + " "), cite(entry.sources)); return p; };
  box.append(node("div", "Local-model dossier (" + result.model + (result.cached ? ", cached" : "") + ") from " + result.evidence_count + " numbered sources. Interpretation: check the cited moments.", "meta"));
  if (result.overview.length) { box.append(node("h3", "Overview")); result.overview.forEach(e => box.append(sentence(e))); }
  if (result.timeline.length) {
    box.append(node("h3", "How it developed"));
    const list = node("ol", undefined, "timeline-list");
    for (const e of result.timeline) { const li = node("li"); li.append(node("strong", e.when + " "), document.createTextNode(e.text + " "), cite(e.sources)); list.append(li); }
    box.append(list);
  }
  if (result.details.length) { box.append(node("h3", "Details")); result.details.forEach(e => box.append(sentence(e))); }
  if (result.open_questions.length) { box.append(node("h3", "Open questions")); const ul = node("ul"); result.open_questions.forEach(q => ul.append(node("li", q))); box.append(ul); }
  box.append(button("Rewrite", regenerate));
}

// ------------------------------------------------------------------------------------- animals, subjects

async function showAnimals(params) {
  const request = begin("collections");
  try {
    await vocabulary();
    const data = await api("/api/animals?" + new URLSearchParams(params));
    if (stale(request)) return;
    const page = node("div");
    const crumbs = node("div", undefined, "crumbs");
    crumbs.append(button("← Collections", () => go("collections")));
    page.append(crumbs, node("h2", "🐾 Every animal in the archive"), node("p", data.count_definition, "meta"));
    page.append(filterBar([["speaker", "Said by", "select", [["", "Anyone"], ...speakers()]],
      ["thread", "Conversation", "select", [["", "All"], ...vocab.threads.map(t => [t, t])]], ["start", "From", "date"], ["end", "Before", "date"],
      ["family", "Group", "select", [["", "All groups"], ...data.families.map(f => [f.family, f.family + " (" + f.recordings + ")"])]],
      ["sort", "Sort", "select", [["recordings", "Most recordings"], ["mentions", "Most mentions"], ["first", "First mentioned"], ["name", "A–Z"], ["stories", "Most stories"]]]],
      params, values => go("animals", "", values)));
    if (data.named_animals.length) {
      page.append(node("h3", "Named animals (from animal stories)"));
      page.append(chips(data.named_animals.map(([kind, name]) => name + " (" + kind + ")")));
    }
    let species = data.species.filter(s => !params.family || s.family === params.family);
    const sorters = {mentions: (a, b) => b.mentions - a.mentions, first: (a, b) => (a.first || "").localeCompare(b.first || ""),
                     name: (a, b) => a.value.localeCompare(b.value), stories: (a, b) => b.stories - a.stories || b.recordings - a.recordings};
    species = species.sort(sorters[params.sort] || ((a, b) => b.recordings - a.recordings));
    const grid = node("div", undefined, "animal-grid");
    for (const s of species) {
      const tile = button("", () => go("animal", s.value, {speaker: params.speaker || "", thread: params.thread || ""}), "animal-tile");
      tile.append(node("strong", s.value), node("span", s.family, "meta"),
        node("span", number(s.recordings) + " recordings · " + number(s.mentions) + " mentions" + (s.stories ? " · " + s.stories + " stories" : ""), "meta"),
        node("span", Object.entries(s.speakers).map(([k, v]) => k + " " + v).join(" · "), "meta"),
        node("span", span(s.first, s.last), "meta"));
      if (s.names.length) tile.append(node("span", "Named: " + s.names.join(", "), "tile-desc"));
      grid.append(tile);
    }
    page.append(node("p", number(species.length) + " kinds of animal", "meta"), grid);
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

async function showAnimal(value, params) {
  const request = begin("collections");
  try {
    await vocabulary();
    const page_ = Number(params.page || 0);
    const [mentions, stories] = await Promise.all([
      api("/api/explore?" + new URLSearchParams({...params, unit: "mentions", facet: "animal", value, sort: params.sort || "oldest", page: page_, size: 30})),
      api("/api/explore?" + new URLSearchParams({speaker: params.speaker || "", thread: params.thread || "", unit: "items", type: "animal,death,memory", item_animal: value, sort: "oldest", size: 100})),
    ]);
    if (stale(request)) return;
    const page = node("div");
    const crumbs = node("div", undefined, "crumbs");
    crumbs.append(button("← Every animal", () => go("animals")));
    page.append(crumbs, node("h2", "🐾 " + value));
    page.append(node("p", number(mentions.total) + " mentions in " + number(mentions.recordings) + " recordings · " + number(stories.total) + " stories", "meta"));
    page.append(bars(mentions.facets.year, f => f.count, f => f.value), node("p", "Mentions per year", "meta"));
    if (stories.results.length) {
      page.append(node("h3", "Stories and moments"));
      const list = node("div", undefined, "stack");
      stories.results.forEach(item => list.append(itemCard(item)));
      page.append(list);
    }
    page.append(node("h3", "Every mention"));
    page.append(filterBar([["sort", "Sort", "select", [["oldest", "Oldest first"], ["newest", "Newest first"], ["longest", "Longest recording"]]],
      ["speaker", "Said by", "select", [["", "Anyone"], ...speakers()]]], params, v => go("animal", value, v)));
    const list = node("div", undefined, "stack");
    mentions.results.forEach(m => list.append(mentionCard(m)));
    page.append(list, pager(mentions.page, mentions.size, mentions.total, p => go("animal", value, {...params, page: p})));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

async function showSubjects(params) {
  const request = begin("collections");
  try {
    await vocabulary();
    const data = await api("/api/subjects?" + new URLSearchParams(params));
    if (stale(request)) return;
    const page = node("div");
    const crumbs = node("div", undefined, "crumbs");
    crumbs.append(button("← Collections", () => go("collections")));
    page.append(crumbs, node("h2", "Subjects"), node("p", "Fine-grained subjects tagged by keyword in every recording. Open one to see each moment, or its explanations and theories.", "meta"));
    page.append(filterBar([["speaker", "Said by", "select", [["", "Anyone"], ...speakers()]],
      ["thread", "Conversation", "select", [["", "All"], ...vocab.threads.map(t => [t, t])]], ["start", "From", "date"], ["end", "Before", "date"]],
      params, values => go("subjects", "", values)));
    const AREA_TO_THEME = {"Mathematics": "mathematics", "Quantum mechanics": "quantum_physics", "Physics and cosmology": "physics",
                           "Mind and philosophy": "philosophy", "Life sciences": "biology", "History and society": "history"};
    for (const area of data.areas) {
      const section = node("section", undefined, "subject-area");
      const head = node("div", undefined, "area-head");
      head.append(node("h3", area.area));
      if (AREA_TO_THEME[area.area]) {
        head.append(button("Explanations", () => go("collection", "explanation", {area: AREA_TO_THEME[area.area]})),
                    button("Theories", () => go("collection", "theory", {area: AREA_TO_THEME[area.area]})));
      }
      section.append(head);
      const years = [...new Set(area.subjects.flatMap(s => Object.keys(s.years)))].sort();
      section.append(table(["Subject", "Recordings", "By speaker", "By year (" + (years[0] || "") + "–" + (years.at(-1) || "") + ")", ""],
        area.subjects.map(s => [
          button(s.label, () => go("explore", "", {unit: "mentions", facet: "subject", value: s.value, sort: "oldest"}), "link-strong"),
          number(s.recordings), Object.entries(s.speakers).map(([k, v]) => k + " " + v).join(" · ") || "–", sparkline(years.map(y => s.years[y] || 0)),
          button("Recordings", () => go("explore", "", {unit: "recordings", subject: s.value, sort: "oldest"}), "link")])));
      page.append(section);
    }
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}
function sparkline(values) {
  const max = Math.max(1, ...values);
  const wrap = node("span", undefined, "spark");
  for (const v of values) { const b = node("span"); b.style.height = Math.max(1, 16 * v / max) + "px"; b.title = String(v); wrap.append(b); }
  return wrap;
}

// ---------------------------------------------------------------------------------------------- explore

const EXPLORE_FIELDS = {
  items: ["type", "area", "emotion", "min_intensity", "fiction", "owner", "about"],
  facts: ["kind", "importance", "modality", "about"],
  mentions: ["facet", "value"],
  moments: [], recordings: [],
};

async function showExplore(params) {
  const request = begin("explore");
  try {
    await vocabulary();
    params = {unit: "items", ...params};
    lastExplore = params;
    const data = await api("/api/explore?" + new URLSearchParams(params));
    if (stale(request)) return;
    const page = node("div", undefined, "explore");
    const panel = explorePanel(params, data);
    const results = node("section", undefined, "explore-results");
    const head = node("div", undefined, "results-head");
    head.append(node("strong", number(data.total) + " " + UNIT_LABELS[data.unit].toLowerCase()),
                node("span", " in " + number(data.recordings) + " recordings · " + data.count_definition, "meta"));
    const tools = node("div", undefined, "actions");
    const csv = node("a", "Export CSV");
    csv.href = "/api/explore.csv?" + new URLSearchParams(params);
    csv.className = "button-link";
    const viewName = node("input");
    viewName.placeholder = "Name this view";
    viewName.className = "short";
    tools.append(csv, viewName, button("Save view", () => saveView(params, viewName.value.trim())),
      button("Show on timeline", () => go("timeline", "", {overlay: overlayFromFilters(params)})));
    head.append(tools);
    results.append(head, facetStrip(data, params));
    if (data.unit === "moments" && !params.q) results.append(node("p", "Type words to search transcript moments. Animal and subject matches are under “Animal and subject mentions”.", "notice"));
    const list = node("div", undefined, "stack");
    let current = null;
    for (const result of data.results) {
      if (data.group && result.group !== current) {
        current = result.group;
        const count = data.groups.find(g => g.key === current)?.count;
        list.append(node("h3", (current || "None") + (count != null ? " · " + number(count) : ""), "group-header"));
      }
      list.append(resultCard(result, () => showExplore(params)));
    }
    if (!data.results.length && (data.unit !== "moments" || params.q)) list.append(node("p", "Nothing matches every filter. Remove one to widen the search.", "empty"));
    results.append(list, pager(data.page, data.size, data.total, p => go("explore", "", {...params, page: p})));
    page.append(panel, results);
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

function overlayFromFilters(params) {
  if (params.q) return "q:" + params.q;
  if (params.value) return (params.facet || "subject") + ":" + params.value.split(",")[0];
  if (params.type) return "type:" + params.type.split(",")[0];
  if (params.topic) return "topic:" + params.topic.split(",")[0];
  if (params.about) return "person:" + params.about;
  return "";
}
function savedViews() { try { return JSON.parse(localStorage.getItem("momentsaid-saved-views") || localStorage.getItem("conversation-archive-saved-views") || localStorage.getItem("marco-saved-views") /* former names */ || "[]"); } catch { return []; } }
function saveView(params, name) {
  if (!name) { message.textContent = "Type a name for the view first."; return; }
  try { localStorage.setItem("momentsaid-saved-views", JSON.stringify([...savedViews().filter(v => v.name !== name), {name, params}])); }
  catch { message.textContent = "This browser would not store the view."; return; }
  showExplore(params);
}

function multiPicker(title, options, selected, onChange) {
  // A compact picker: chosen values as removable chips plus a select to add more.
  const wrap = node("div", undefined, "picker");
  wrap.append(node("span", title, "picker-title"));
  const row = node("div", undefined, "chip-row");
  for (const value of selected) {
    const text = options.find(([v]) => v === value)?.[1] || value;
    const c = node("span", text, "chip");
    c.append(button("×", () => onChange(selected.filter(v => v !== value)), "link"));
    row.append(c);
  }
  const select = node("select");
  select.append(node("option", "Add…"));
  for (const [value, text] of options) if (!selected.includes(value)) { const o = node("option", text); o.value = value; select.append(o); }
  select.addEventListener("change", () => { if (select.value && select.selectedIndex) onChange([...selected, select.value]); });
  wrap.append(row, select);
  return wrap;
}

function explorePanel(params, data) {
  const panel = node("aside", undefined, "explore-panel");
  const set = (changes) => go("explore", "", {...params, ...changes, page: ""});
  const list = key => (params[key] || "").split(",").filter(Boolean);
  const units = node("div", undefined, "segmented");
  for (const [unit, text] of Object.entries(UNIT_LABELS)) {
    const b = button(text, () => go("explore", "", {unit, q: params.q || "", speaker: params.speaker || "", thread: params.thread || "",
      start: params.start || "", end: params.end || "", topic: params.topic || "", subject: params.subject || "", animal: params.animal || ""}));
    if (unit === params.unit) b.classList.add("active");
    units.append(b);
  }
  panel.append(node("h3", "Look at"), units);
  const text = node("input");
  text.value = params.q || "";
  text.placeholder = params.unit === "mentions" ? "Words in the line" : "words, \"exact phrase\", -exclude, a OR b, prefix*";
  text.addEventListener("keydown", e => { if (e.key === "Enter") set({q: text.value.trim()}); });
  const textWrap = node("label", "Text");
  textWrap.append(text);
  panel.append(textWrap);
  const simple = (name, title, options) => {
    const wrap = node("label", title);
    const select = node("select");
    for (const [v, t] of options) { const o = node("option", t); o.value = v; select.append(o); }
    select.value = params[name] || "";
    select.addEventListener("change", () => set({[name]: select.value}));
    wrap.append(select);
    return wrap;
  };
  const people = node("div", undefined, "panel-group");
  people.append(multiPicker("Said by", speakers(), list("speaker"), v => set({speaker: v.join(",")})),
                multiPicker("Conversation", vocab.threads.map(t => [t, t]), list("thread"), v => set({thread: v.join(",")})));
  if (["items", "facts"].includes(params.unit)) {
    const about = node("input");
    about.value = params.about || "";
    about.placeholder = "First name";
    about.addEventListener("change", () => set({about: about.value.trim()}));
    const w = node("label", "About a person");
    w.append(about);
    people.append(w);
  }
  panel.append(node("h3", "Who"), people);
  const when = node("div", undefined, "panel-group");
  for (const [name, title] of [["start", "From"], ["end", "Before"]]) {
    const input = node("input");
    input.type = "date";
    input.value = params[name] || "";
    input.addEventListener("change", () => set({[name]: input.value}));
    const w = node("label", title);
    w.append(input);
    when.append(w);
  }
  if (["items", "facts"].includes(params.unit)) when.append(simple("axis", "Dates mean", [["", "When recorded"], ["event", "When it happened"]]));
  when.append(multiPicker("Weekday", ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d, i) => [String(i), d]), list("weekday"), v => set({weekday: v.join(",")})));
  const hours = node("div", undefined, "inline");
  for (const [name, title] of [["hour_from", "Hour from"], ["hour_to", "to"]]) {
    const input = node("input");
    input.type = "number"; input.min = 0; input.max = 23; input.value = params[name] || "";
    input.addEventListener("change", () => set({[name]: input.value}));
    const w = node("label", title);
    w.append(input);
    hours.append(w);
  }
  for (const [name, title] of [["min_minutes", "Min minutes"], ["max_minutes", "Max minutes"]]) {
    const input = node("input");
    input.type = "number"; input.min = 0; input.step = "0.5"; input.value = params[name] || "";
    input.addEventListener("change", () => set({[name]: input.value}));
    const w = node("label", title);
    w.append(input);
    hours.append(w);
  }
  when.append(hours);
  panel.append(node("h3", "When"), when);

  const what = node("div", undefined, "panel-group");
  const topics = vocab.topics.map(t => [t.id, t.label]);
  what.append(multiPicker("Has any topic", topics, list("topic"), v => set({topic: v.join(",")})),
              multiPicker("Has every topic", topics, list("topic_all"), v => set({topic_all: v.join(",")})),
              multiPicker("Has none of", topics, list("topic_not"), v => set({topic_not: v.join(",")})),
              multiPicker("Mentions subject", vocab.subjects.map(s => [s.id, s.area + ": " + s.label]), list("subject"), v => set({subject: v.join(",")})),
              multiPicker("Mentions animal", vocab.animals.map(a => [a.value, a.value + " (" + a.recordings + ")"]), list("animal"), v => set({animal: v.join(",")})));
  panel.append(node("h3", "Recording must contain"), what);

  if (params.unit === "items") {
    const items = node("div", undefined, "panel-group");
    items.append(multiPicker("Theme type", vocab.types.map(t => [t.id, t.label]), list("type"), v => set({type: v.join(",")})),
                 multiPicker("Subject area", vocab.areas.map(a => [a, label(a)]), list("area"), v => set({area: v.join(",")})),
                 multiPicker("Emotion", vocab.emotions.map(e => [e, e]), list("emotion"), v => set({emotion: v.join(",")})),
                 multiPicker("Whose idea or story", everyone(), list("owner"), v => set({owner: v.join(",")})),
                 simple("min_intensity", "Depth at least", [["", "Any"], ["2", "2 of 5"], ["3", "3 of 5"], ["4", "4 of 5"], ["5", "5 of 5"]]),
                 simple("fiction", "Fiction", [["", "Either"], ["1", "Fiction or imagined"], ["0", "Real life"]]));
    panel.append(node("h3", "Theme"), items);
  }
  if (params.unit === "facts") {
    const facts = node("div", undefined, "panel-group");
    facts.append(multiPicker("Kind", vocab.kinds.map(k => [k, label(k)]), list("kind"), v => set({kind: v.join(",")})),
                 multiPicker("Importance", [["high", "High"], ["medium", "Medium"], ["low", "Low"]], list("importance"), v => set({importance: v.join(",")})),
                 multiPicker("Modality", ["actual", "planned", "possible", "habitual", "habitual_past", "hypothetical", "desired", "reported", "negated", "question"].map(m => [m, label(m)]), list("modality"), v => set({modality: v.join(",")})));
    panel.append(node("h3", "Fact"), facts);
  }
  if (params.unit === "mentions") {
    const m = node("div", undefined, "panel-group");
    m.append(simple("facet", "Kind", [["", "Animals and subjects"], ["animal", "Animals"], ["subject", "Subjects"]]),
             multiPicker("Animal or subject", [...vocab.animals.map(a => [a.value, "🐾 " + a.value]), ...vocab.subjects.map(s => [s.id, s.label])], list("value"), v => set({value: v.join(",")})));
    panel.append(node("h3", "Mention"), m);
  }
  const order = node("div", undefined, "panel-group");
  order.append(simple("sort", "Sort", Object.entries(SORT_LABELS)), simple("group", "Group by", Object.entries(GROUP_LABELS)),
               simple("size", "Per page", [["", "40"], ["20", "20"], ["100", "100"], ["200", "200"]]));
  panel.append(node("h3", "Order"), order);
  const saved = savedViews();
  if (saved.length) {
    const box = node("div", undefined, "chip-row");
    for (const view of saved) {
      const c = node("span", undefined, "chip");
      c.append(button(view.name, () => go("explore", "", view.params), "link"),
        button("×", () => { try { localStorage.setItem("momentsaid-saved-views", JSON.stringify(saved.filter(v => v.name !== view.name))); } catch {} showExplore(params); }, "link"));
      box.append(c);
    }
    panel.append(node("h3", "Saved views"), box);
  }
  panel.append(button("Clear every filter", () => go("explore", "", {unit: params.unit})));
  return panel;
}

function facetStrip(data, params) {
  const strip = node("div", undefined, "facets");
  const add = (key, value) => {
    const current = (params[key] || "").split(",").filter(Boolean);
    if (!current.includes(value)) go("explore", "", {...params, [key]: [...current, value].join(","), page: ""});
  };
  const names = {thread: "Conversation", speaker: "Speaker", year: "Year", type: "Type", area: "Area", owner: "Whose", emotions: "Emotion",
                 kind: "Kind", importance: "Importance", modality: "Modality", subject: "About", facet: "Kind", value: "Animal or subject", family: "Family"};
  const filterKey = {year: null, emotions: "emotion", subject: "about", family: null};
  for (const [facet, values] of Object.entries(data.facets)) {
    if (!values.length) continue;
    const box = node("details", undefined, "facet");
    box.open = ["type", "year", "speaker", "value", "kind"].includes(facet);
    box.append(node("summary", names[facet] || facet));
    const key = facet in filterKey ? filterKey[facet] : facet;
    if (facet === "year") {
      box.append(bars(values, v => v.count, v => v.value, v => go("explore", "", {...params, start: v.value + "-01-01", end: (Number(v.value) + 1) + "-01-01", page: ""})));
    } else {
      const row = node("div", undefined, "chip-row");
      for (const v of values.slice(0, 24)) {
        const text = (facet === "type" ? (v.label || typeLabel(v.value)) : facet === "value" && v.value.includes(".") ? subjectLabel(v.value) : label(v.value)) + " · " + number(v.count);
        row.append(chip(text, key ? () => (facet === "subject" ? go("explore", "", {...params, about: v.value}) : add(key, v.value)) : null));
      }
      box.append(row);
    }
    strip.append(box);
  }
  return strip;
}

// ------------------------------------------------------------------------------------ timeline (chronicle)

const DAY = 86400000;
function toTime(day) { return Date.parse(day + "T00:00:00Z"); }
function dayOf(time) { return new Date(time).toISOString().slice(0, 10); }
function bucketSize(spanDays) { return spanDays > 1500 ? "month" : spanDays > 400 ? "week" : "day"; }
function bucketStart(time, size) {
  const d = new Date(time);
  if (size === "month") return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
  if (size === "week") return time - ((d.getUTCDay() + 6) % 7) * DAY;
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
}
function bucketEnd(start, size) {
  const d = new Date(start);
  if (size === "month") return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
  return start + (size === "week" ? 7 : 1) * DAY;
}
const OVERLAY_COLORS = ["#2a78d6", "#c2410c", "#7c3aed", "#0f766e", "#b45309", "#be185d", "#4d7c0f", "#475569"];

async function showChronicle(params) {
  const request = begin("timeline");
  try {
    await vocabulary();
    const query = {overlay: params.overlay || "", speaker: params.speaker || "", thread: params.thread || "",
                   types: params.types || MARKER_TYPES.join(",")};
    const key = JSON.stringify(query);
    if (!chronicleState || chronicleState.key !== key) {
      const data = await api("/api/chronicle?" + new URLSearchParams(query));
      if (stale(request)) return;
      const first = data.range.first ? toTime(data.range.first) : Date.now() - 365 * DAY;
      const last = data.range.last ? toTime(data.range.last) + DAY : Date.now();
      chronicleState = {key, data, params, view: [first, last], full: [first, last], selection: null,
                        show: {events: true, phases: true, markers: true}};
    }
    chronicleState.params = params;
    if (params.from && params.to) chronicleState.view = [toTime(params.from), toTime(params.to)];
    renderChronicle();
  } catch (error) { fail(request, error); }
}

function renderChronicle() {
  const state = chronicleState, data = state.data;
  const page = node("div", undefined, "chronicle");
  page.append(node("h2", "Timeline"), node("p", "Every recording by conversation and sender, with themes, life events and phases. Pinch or ⌘-scroll to zoom, drag to pan, double-click to zoom in, shift-drag to select a stretch of time. Click a bar or marker for what is inside it.", "meta"));
  const controls = node("div", undefined, "chronicle-controls");
  const zoomTo = days => {
    const center = (state.view[0] + state.view[1]) / 2;
    state.view = days ? [center - days * DAY / 2, center + days * DAY / 2] : [...state.full];
    draw();
  };
  for (const [text, days] of [["All", 0], ["2 years", 730], ["Year", 365], ["Quarter", 92], ["Month", 31], ["Week", 7]]) controls.append(button(text, () => zoomTo(days)));
  const yearSelect = node("select");
  yearSelect.append(node("option", "Jump to year"));
  for (let y = new Date(state.full[0]).getUTCFullYear(); y <= new Date(state.full[1]).getUTCFullYear(); y++) { const o = node("option", String(y)); o.value = y; yearSelect.append(o); }
  yearSelect.addEventListener("change", () => { const y = Number(yearSelect.value); if (y) { state.view = [Date.UTC(y, 0, 1), Date.UTC(y + 1, 0, 1)]; draw(); } });
  controls.append(yearSelect);
  for (const [key, text] of [["markers", "Themes"], ["events", "Life events"], ["phases", "Phases"]]) {
    const box = node("label", undefined, "checkbox");
    const input = node("input");
    input.type = "checkbox";
    input.checked = state.show[key];
    input.addEventListener("change", () => { state.show[key] = input.checked; draw(); });
    box.append(input, document.createTextNode(" " + text));
    controls.append(box);
  }
  page.append(controls);

  // Overlays: up to 8 series drawn under the lanes.
  const overlays = (state.params.overlay || "").split(",").filter(Boolean);
  const overlayBar = node("div", undefined, "overlay-bar");
  overlays.forEach((spec, i) => {
    const c = node("span", overlayName(spec), "chip overlay-chip");
    c.style.borderColor = OVERLAY_COLORS[i % 8];
    c.append(button("×", () => go("timeline", "", {...state.params, overlay: overlays.filter(o => o !== spec).join(",")}), "link"));
    overlayBar.append(c);
  });
  const kind = node("select");
  for (const [v, t] of [["topic", "Topic"], ["subject", "Subject"], ["animal", "Animal"], ["type", "Theme type"], ["q", "Words"], ["person", "Person named"]]) { const o = node("option", t); o.value = v; kind.append(o); }
  const valueBox = node("span");
  const refreshValue = () => {
    valueBox.replaceChildren();
    const options = {topic: vocab.topics.map(t => [t.id, t.label]), subject: vocab.subjects.map(s => [s.id, s.area + ": " + s.label]),
                     animal: vocab.animals.map(a => [a.value, a.value]), type: vocab.types.map(t => [t.id, t.label])}[kind.value];
    let input;
    if (options) { input = node("select"); for (const [v, t] of options) { const o = node("option", t); o.value = v; input.append(o); } }
    else { input = node("input"); input.placeholder = kind.value === "q" ? "e.g. muskox" : "First name"; }
    valueBox.append(input);
    valueBox.input = input;
  };
  kind.addEventListener("change", refreshValue);
  refreshValue();
  overlayBar.append(node("span", "Add a series:", "meta"), kind, valueBox, button("Add", () => {
    const value = valueBox.input.value.trim();
    if (!value || overlays.length >= 8) return;
    go("timeline", "", {...state.params, overlay: [...overlays, kind.value + ":" + value].join(",")});
  }));
  page.append(overlayBar);

  const markerTypes = (state.params.types || MARKER_TYPES.join(",")).split(",");
  page.append(multiPicker("Theme markers", vocab.types.map(t => [t.id, t.label]), markerTypes, v => go("timeline", "", {...state.params, types: v.join(",")})));

  const frame = node("div", undefined, "chronicle-frame");
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("class", "chronicle-svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Timeline of recordings, themes and events");
  const tip = node("div", undefined, "chronicle-tip");
  tip.hidden = true;
  frame.append(svg, tip);
  page.append(frame);
  const scale = node("p", "", "meta");
  const detail = node("div", undefined, "chronicle-detail");
  page.append(scale, detail);
  content.replaceChildren(page);

  function draw() {
    const width = Math.max(320, frame.clientWidth || 900);
    const left = 124, right = 12, plot = width - left - right;
    const [t0, t1] = state.view;
    const spanDays = (t1 - t0) / DAY;
    const size = bucketSize(spanDays);
    const x = t => left + (t - t0) / (t1 - t0) * plot;
    const rows = [];
    let y = 26;
    const el = (name, attrs, text) => {
      const e = document.createElementNS(svgNS, name);
      for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
      if (text != null) e.textContent = text;
      return e;
    };
    svg.replaceChildren();
    // Axis ticks
    const tickYears = spanDays > 900, tickMonths = !tickYears && spanDays > 70;
    const axis = el("g", {class: "axis"});
    const startDate = new Date(t0);
    let tick = tickYears ? Date.UTC(startDate.getUTCFullYear(), 0, 1) : tickMonths ? Date.UTC(startDate.getUTCFullYear(), startDate.getUTCMonth(), 1) : bucketStart(t0, spanDays > 20 ? "week" : "day");
    while (tick < t1) {
      if (tick >= t0) {
        const d = new Date(tick);
        axis.append(el("line", {x1: x(tick), x2: x(tick), y1: 18, y2: 2000, class: "gridline"}),
          el("text", {x: x(tick) + 3, y: 13, class: "tick"}, tickYears ? d.getUTCFullYear() : tickMonths ? d.toLocaleString(undefined, {month: "short", timeZone: "UTC"}) + (d.getUTCMonth() === 0 ? " " + d.getUTCFullYear() : "") : d.toISOString().slice(5, 10)));
      }
      const d = new Date(tick);
      tick = tickYears ? Date.UTC(d.getUTCFullYear() + 1, 0, 1) : tickMonths ? Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1) : tick + (spanDays > 20 ? 7 : 1) * DAY;
    }
    svg.append(axis);
    const bucketsFor = days => {
      const map = new Map();
      for (const [day, value] of Object.entries(days)) {
        const t = toTime(day);
        if (t < t0 - 40 * DAY || t > t1 + 40 * DAY) continue;
        const b = bucketStart(t, size);
        const counts = map.get(b) || [0, 0];
        const n = Array.isArray(value) ? value[0] : value, m = Array.isArray(value) ? value[1] : 0;
        map.set(b, [counts[0] + n, counts[1] + m]);
      }
      return map;
    };
    const barRow = (labelText, days, color, height, onClick, unit) => {
      const g = el("g", {class: "lane"});
      g.append(el("text", {x: 4, y: y + height - 6, class: "lane-label"}, labelText));
      g.append(el("line", {x1: left, x2: width - right, y1: y + height, y2: y + height, class: "baseline"}));
      const buckets = bucketsFor(days);
      const max = Math.max(1, ...[...buckets.values()].map(v => v[0]));
      for (const [b, [n, minutes]] of buckets) {
        const x0 = x(b), x1 = x(bucketEnd(b, size));
        if (x1 < left || x0 > width - right) continue;
        const h = Math.max(1.5, (height - 4) * n / max);
        const rect = el("rect", {x: Math.max(left, x0) + 0.5, y: y + height - h, width: Math.max(1, Math.min(x1, width - right) - Math.max(left, x0) - 1), height: h, fill: color, class: "bar"});
        rect.dataset.tip = `${labelText} · ${dayOf(b)}${size !== "day" ? " (" + size + ")" : ""}: ${n} ${unit}${minutes ? ", " + Math.round(minutes) + " min" : ""}`;
        if (onClick) rect.addEventListener("click", () => onClick(b, bucketEnd(b, size)));
        g.append(rect);
      }
      svg.append(g);
      y += height + 6;
    };
    y += 8;
    for (const lane of data.lanes) {
      const who = nameOf(lane.sender), own = lane.sender === ownerLabel();
      const text = lane.thread === "Unassigned" ? "Unassigned" : own ? who + "→" + nameOf(lane.thread) : who + "→" + ownerName();
      barRow(text, lane.days, own ? "var(--series)" : "var(--accent)", 30,
        (a, b) => showRange(a, b, {thread: lane.thread, speaker: who}), "recordings");
    }
    overlays.forEach((spec, i) => {
      const series = data.overlays[spec];
      if (series) barRow(overlayName(spec).slice(0, 13), series, OVERLAY_COLORS[i % 8], 26, (a, b) => showRange(a, b, filtersForOverlay(spec)), "recordings");
    });
    if (state.show.markers) {
      y += 6;
      svg.append(el("text", {x: 4, y: y + 6, class: "section-label"}, "Themes"));
      y += 12;
      const types = markerTypes.filter(t => data.markers.some(m => m.type === t));
      for (const type of types) {
        const g = el("g", {class: "markers"});
        g.append(el("text", {x: 4, y: y + 11, class: "lane-label"}, (TYPE_ICONS[type] || "") + " " + typeLabel(type).split(" ")[0]));
        for (const m of data.markers) {
          if (m.type !== type) continue;
          const t = toTime(m.date.slice(0, 10));
          if (t < t0 || t > t1) continue;
          const circle = el("circle", {cx: x(t), cy: y + 7, r: 2.5 + (m.intensity || 1) * 0.7, class: "marker " + type});
          circle.dataset.tip = `${typeLabel(type)} · ${m.date.slice(0, 10)} · ${m.speaker}: ${m.title}`;
          circle.addEventListener("click", () => m.group_key ? go("group", m.group_key) : showRecording(m.recording_id, {start_ms: m.start_ms, description: m.summary}));
          g.append(circle);
        }
        svg.append(g);
        y += 18;
      }
    }
    if (state.show.events) {
      y += 6;
      svg.append(el("text", {x: 4, y: y + 6, class: "section-label"}, "Life events (when they happened, if dated)"));
      y += 12;
      for (const [person] of everyone()) {
        const events = data.events.filter(e => e.subject === person);
        if (!events.length) continue;
        const g = el("g", {class: "events"});
        g.append(el("text", {x: 4, y: y + 11, class: "lane-label"}, person));
        for (const e of events) {
          const dated = e.earliest && e.latest && (toTime(e.latest) - toTime(e.earliest)) / DAY < 400;
          const a = dated ? toTime(e.earliest) : toTime(e.date.slice(0, 10)), b = dated ? toTime(e.latest) : a + DAY;
          if (b < t0 || a > t1) continue;
          const shape = el("rect", {x: x(a) - 2, y: y + 3, width: Math.max(4, x(b) - x(a)), height: 9, rx: 2, class: "event " + e.type + (dated ? "" : " recorded-only")});
          shape.dataset.tip = `${label(e.type)} · ${dated ? "happened " + e.earliest + (e.latest !== e.earliest ? " – " + e.latest : "") : "told " + e.date.slice(0, 10) + " (event date unknown)"} · said by ${e.speaker}: ${e.title}`;
          shape.addEventListener("click", () => showRecording(e.recording_id, {start_ms: e.start_ms, description: e.title}));
          g.append(shape);
        }
        svg.append(g);
        y += 18;
      }
    }
    if (state.show.phases) {
      y += 6;
      svg.append(el("text", {x: 4, y: y + 6, class: "section-label"}, "Phases (dated work and home)"));
      y += 12;
      for (const [person, phases] of Object.entries(data.phases)) {
        if (!phases.length) continue;
        const g = el("g", {class: "phases"});
        g.append(el("text", {x: 4, y: y + 12, class: "lane-label"}, person));
        phases.forEach((p, i) => {
          const a = toTime(p.start + "-01"), endMonth = new Date(toTime(p.end + "-01"));
          const b = Date.UTC(endMonth.getUTCFullYear(), endMonth.getUTCMonth() + 1, 1);
          if (b < t0 || a > t1) return;
          const rect = el("rect", {x: x(a), y: y + 2, width: Math.max(2, x(b) - x(a) - 1), height: 14, class: "phase p" + (i % 2)});
          rect.dataset.tip = `${person} · ${p.start} – ${p.end}: ${[p.place, p.work].filter(Boolean).join(" · ")}${p.events.length ? " · " + p.events.join("; ") : ""}`;
          g.append(rect);
          if (x(b) - x(a) > 60) g.append(el("text", {x: x(a) + 3, y: y + 13, class: "phase-label"}, [p.place, p.work].filter(Boolean).join(" · ").slice(0, Math.floor((x(b) - x(a)) / 6))));
        });
        svg.append(g);
        y += 20;
      }
    }
    if (state.selection) {
      const [a, b] = state.selection;
      svg.append(el("rect", {x: x(Math.min(a, b)), y: 18, width: Math.abs(x(b) - x(a)), height: y, class: "selection"}));
    }
    svg.setAttribute("viewBox", `0 0 ${width} ${y + 8}`);
    svg.setAttribute("height", y + 8);
    svg.setAttribute("width", width);
    detail.dataset.range = dayOf(t0) + " – " + dayOf(t1);
    scale.textContent = "Bars count recordings per " + size + ". Showing " + dayOf(t0) + " to " + dayOf(t1) + ".";
  }

  function showRange(a, b, filters = {}) {
    const params = {unit: "recordings", start: dayOf(a), end: dayOf(b), sort: "oldest", ...filters};
    detail.replaceChildren(node("p", "Loading " + dayOf(a) + " – " + dayOf(b) + "…", "meta"));
    Promise.all([api("/api/explore?" + new URLSearchParams({...params, size: 30})),
                 api("/api/explore?" + new URLSearchParams({...params, unit: "items", size: 30}))]).then(([recs, items]) => {
      detail.replaceChildren(node("h3", dayOf(a) + " – " + dayOf(b) + (filters.speaker ? " · " + filters.speaker : "") + (filters.thread ? " · " + filters.thread : "")));
      const actions = node("div", undefined, "actions");
      actions.append(button("Zoom here", () => { state.view = [a - (b - a) * 0.5, b + (b - a) * 0.5]; draw(); }),
        button("Open in Explore", () => go("explore", "", {...params, unit: "items"})));
      detail.append(actions, node("p", number(recs.total) + " recordings · " + number(items.total) + " theme items", "meta"));
      if (items.results.length) { const list = node("div", undefined, "stack"); items.results.slice(0, 12).forEach(i => list.append(itemCard(i))); detail.append(summary("Themes in this stretch", list, true)); }
      const list = node("div", undefined, "stack");
      recs.results.forEach(r => list.append(recordingCard(r)));
      detail.append(summary("Recordings", list, !items.results.length));
    }).catch(error => detail.replaceChildren(node("p", error.message, "error")));
  }

  // Interaction: wheel zoom, drag pan, shift-drag select, tooltips.
  let drag = null;
  const timeAt = clientX => {
    const box = svg.getBoundingClientRect();
    const left = 124, plot = box.width - left - 12;
    return state.view[0] + (clientX - box.left - left) / plot * (state.view[1] - state.view[0]);
  };
  // Pinch or Cmd/Ctrl-scroll zooms; a sideways swipe pans; ordinary scrolling still scrolls the page.
  svg.addEventListener("wheel", event => {
    const [a, b] = state.view;
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      const at = timeAt(event.clientX), factor = Math.exp(event.deltaY * (event.ctrlKey && !event.metaKey ? 0.01 : 0.002));
      let next = [at - (at - a) * factor, at + (b - at) * factor];
      if (next[1] - next[0] < 3 * DAY) next = [at - 1.5 * DAY, at + 1.5 * DAY];
      state.view = next;
      draw();
    } else if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
      event.preventDefault();
      const shift = (b - a) * event.deltaX * 0.0015;
      state.view = [a + shift, b + shift];
      draw();
    }
  }, {passive: false});
  let suppressClick = false;
  svg.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    drag = {x: event.clientX, view: [...state.view], select: event.shiftKey, start: timeAt(event.clientX), moved: false, id: event.pointerId};
  });
  svg.addEventListener("pointermove", event => {
    const target = event.target;
    if (target?.dataset?.tip && !drag) {
      tip.hidden = false;
      tip.textContent = target.dataset.tip;
      const box = frame.getBoundingClientRect();
      tip.style.left = Math.min(box.width - 260, event.clientX - box.left + 12) + "px";
      tip.style.top = (event.clientY - box.top + 14) + "px";
    } else if (!drag) tip.hidden = true;
    if (!drag) return;
    if (!drag.moved && Math.abs(event.clientX - drag.x) > 3) { drag.moved = true; svg.setPointerCapture(drag.id); tip.hidden = true; }
    if (!drag.moved) return;
    if (drag.select) { state.selection = [drag.start, timeAt(event.clientX)]; draw(); return; }
    const box = svg.getBoundingClientRect();
    const shift = (event.clientX - drag.x) / (box.width - 136) * (drag.view[1] - drag.view[0]);
    state.view = [drag.view[0] - shift, drag.view[1] - shift];
    draw();
  });
  svg.addEventListener("pointerup", event => {
    if (drag?.select && state.selection) {
      const [a, b] = state.selection.sort((p, q) => p - q);
      state.selection = null;
      if (b - a > DAY / 2) { showRange(a, b); state.view = [a, b]; }
      draw();
    }
    if (drag?.moved) { suppressClick = true; setTimeout(() => { suppressClick = false; }, 0); }
    drag = null;
  });
  svg.addEventListener("pointerleave", () => { tip.hidden = true; });
  svg.addEventListener("click", event => { if (suppressClick) event.stopPropagation(); }, true);
  svg.addEventListener("dblclick", event => {
    const at = timeAt(event.clientX), half = (state.view[1] - state.view[0]) / 4;
    state.view = [at - half, at + half];
    draw();
  });
  new ResizeObserver(() => draw()).observe(frame);
  draw();
}
function overlayName(spec) {
  const [kind, ...rest] = spec.split(":");
  const value = rest.join(":");
  if (kind === "topic") return topicLabel(value);
  if (kind === "subject") return subjectLabel(value);
  if (kind === "animal") return "🐾 " + value;
  if (kind === "type") return typeLabel(value);
  if (kind === "person") return "names " + value;
  return "“" + value + "”";
}
function filtersForOverlay(spec) {
  const [kind, ...rest] = spec.split(":");
  const value = rest.join(":");
  return {topic: {topic: value}, subject: {subject: value}, animal: {animal: value}, type: {has_items: value}, q: {q: value}, person: {}}[kind] || {};
}

// ------------------------------------------------------------------------------------------------ people

async function showPeople() {
  const request = begin("people");
  try {
    const data = await api("/api/people");
    if (stale(request)) return;
    const page = node("div");
    page.append(node("h2", "People"), node("p", data.count_definition, "meta"));
    const grid = node("div", undefined, "tile-grid");
    for (const p of data.participants) {
      const tile = button("", () => go("person", p.name), "tile");
      tile.append(node("strong", p.name), node("span", number(p.sent) + " recordings sent" + (p.conversation ? " · " + number(p.conversation) + " in the conversation with " + ownerName() : ""), "meta"),
                  node("span", number(p.facts_about) + " facts about " + p.name, "meta"));
      if (!p.sent) tile.append(node("span", "Only " + ownerName() + "'s side of this conversation is in the archive", "tile-desc"));
      grid.append(tile);
    }
    page.append(grid, node("h3", "Everyone else they talk about"));
    const filter = node("input");
    filter.placeholder = "Filter names";
    const list = node("div", undefined, "chip-row");
    const fill = () => {
      list.replaceChildren();
      for (const p of data.others.filter(o => o.name.toLowerCase().includes(filter.value.toLowerCase()))) {
        list.append(chip(p.name + " · " + p.recordings, () => go("person", p.name), number(p.facts) + " facts in " + p.recordings + " recordings"));
      }
    };
    filter.addEventListener("input", fill);
    fill();
    page.append(filter, list);
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

async function showPerson(name) {
  const request = begin("people");
  try {
    await vocabulary();
    const p = await api("/api/person/" + encodeURIComponent(name));
    if (stale(request)) return;
    const page = node("div", undefined, "person");
    const crumbs = node("div", undefined, "crumbs");
    crumbs.append(button("← People", () => go("people")));
    page.append(crumbs, node("h2", p.name));
    if (p.coverage_note) page.append(node("p", p.coverage_note, "notice"));
    const jump = node("nav", undefined, "jump");
    const sections = [];
    const section = (id, title, ...children) => {
      const s = node("section", undefined, "person-section");
      s.id = "person-" + id;
      s.append(node("h3", title), ...children);
      sections.push([id, title]);
      return s;
    };
    const blocks = [];
    if (p.stats) {
      const s = p.stats;
      const tiles = node("div", undefined, "stat-row");
      for (const [value, text] of [[number(s.recordings), s.basis || "recordings sent"], [number(s.hours), "hours"], [shortDate(s.first), "first"], [shortDate(s.last), "last"],
                                   [p.conversation?.active_days != null ? number(p.conversation.active_days) : null, "days with messages in the conversation"],
                                   [p.conversation?.strong_reply_links != null ? number(p.conversation.strong_reply_links) : null, "strongly linked replies"]]) {
        if (value == null) continue;
        const t = node("div", undefined, "stat");
        t.append(node("strong", value), node("span", text, "meta"));
        tiles.append(t);
      }
      const charts = node("div", undefined, "columns");
      if (s.by_year.length) { const c = node("div"); c.append(node("h4", (s.basis || "Recordings sent") + " per year"), bars(s.by_year, r => r.recordings, r => r.year, r => go("explore", "", {unit: "recordings", speaker: p.name, start: r.year + "-01-01", end: (Number(r.year) + 1) + "-01-01"}))); charts.append(c); }
      if (s.by_hour.length) { const c = node("div"); c.append(node("h4", "Time of day (as recorded)"), bars(s.by_hour, r => r.recordings, r => String(r.hour).padStart(2, "0") + ":00")); charts.append(c); }
      if (s.by_weekday.length) { const c = node("div"); c.append(node("h4", "Weekday"), bars(s.by_weekday, r => r.recordings, r => r.day)); charts.append(c); }
      blocks.push(section("overview", "Overview", tiles, charts));
    }
    if (p.conversation?.months) {
      const c = p.conversation;
      const chart = node("div", undefined, "stacked");
      const max = Math.max(1, ...c.months.map(m => m.from_owner + m.to_owner));
      for (const m of c.months) {
        const col = node("button", undefined, "stack-col");
        col.type = "button";
        col.title = `${m.month}: ${m.from_owner} from ${ownerName()}, ${m.to_owner} from ${p.name}, ${m.minutes} minutes`;
        const a = node("span", undefined, "seg-a"), b = node("span", undefined, "seg-b");
        a.style.height = (100 * m.from_owner / max) + "%";
        b.style.height = (100 * m.to_owner / max) + "%";
        col.append(b, a);
        col.addEventListener("click", () => go("explore", "", {unit: "recordings", thread: c.thread, start: m.month + "-01", end: nextMonth(m.month), sort: "oldest"}));
        chart.append(col);
      }
      const legend = node("div", `■ from ${ownerName()}   ■ from ${p.name}   ·   ${shortDate(c.first)} → ${shortDate(c.last)}`, "meta legend");
      const gaps = c.long_gaps.length ? table(["Silence from", "to", "days"], c.long_gaps.map(g => [g.from, g.to, g.days])) : node("p", "No gaps of 30 days or more.", "meta");
      blocks.push(section("conversation", "The conversation with " + ownerName(), chart, legend, node("h4", "Longest silences"), gaps));
    }
    const portraitBox = node("div", undefined, "dossier");
    const years = p.stats?.by_year?.map(y => y.year) || [];
    const yearSelect = node("select");
    yearSelect.append(node("option", "All years"));
    for (const y of years) { const o = node("option", y); o.value = y; yearSelect.append(o); }
    const writePortrait = async refresh => {
      portraitBox.querySelector(".dossier-out")?.remove();
      const out = node("div", undefined, "dossier-out");
      out.append(node("p", "The local model is reading the facts about " + p.name + "…", "meta"));
      portraitBox.append(out);
      try { renderDossier(out, await api("/api/portrait", {name: p.name, year: yearSelect.value && yearSelect.selectedIndex ? Number(yearSelect.value) : null, refresh}), () => writePortrait(true)); }
      catch (error) { out.replaceChildren(node("p", error.message, "error")); }
    };
    portraitBox.append(node("p", "A cited portrait written by the local model from the most important facts about " + p.name + ".", "meta"), yearSelect, button("Write portrait", () => writePortrait(false)));
    blocks.push(section("portrait", "Portrait", portraitBox));
    if (p.phases.length) {
      blocks.push(section("phases", "Phases (dated work and home)", table(["From", "To", "Place", "Work", "Events"],
        p.phases.map(ph => [ph.start, ph.end, ph.place || "–", ph.work || "–", ph.events.slice(0, 2).join("; ") || "–"]))));
    }
    const factBox = node("div");
    for (const [kind, group] of Object.entries(p.facts)) {
      const list = node("div", undefined, "stack");
      for (const f of group.items) list.append(factCard({...f, unit: "facts", interpretation: f.description, event_time: {expression: f.event_time?.expression, earliest: f.event_time?.earliest, latest_exclusive: f.event_time?.latest_exclusive}}));
      const more = button("Every " + label(kind) + " fact about " + p.name + " in Explore", () => go("explore", "", {unit: "facts", kind, about: p.name, sort: "oldest"}));
      const wrap = node("div");
      wrap.append(list, more);
      factBox.append(summary(label(kind) + " · " + number(group.count) + (group.high ? " (" + group.high + " high importance)" : ""), wrap, kind === "employment" || kind === "event"));
    }
    blocks.push(section("facts", "Life facts, by kind", factBox));
    if (p.themes.by_type.length) {
      const row = node("div", undefined, "chip-row");
      for (const t of p.themes.by_type) row.append(chip((TYPE_ICONS[t.type] || "") + " " + t.label + " · " + t.items, () => go("collection", t.type, {owner: p.participant ? p.name : ""})));
      const list = node("div", undefined, "stack");
      for (const g of p.themes.top_groups.slice(0, 20)) {
        const r = node("div", undefined, "line-item");
        r.append(button((TYPE_ICONS[g.type] || "") + " " + g.title, () => go("group", g.key), "link-strong"), node("span", " " + g.label + " · " + g.items + " mentions · " + span(g.first_at, g.last_at), "meta"));
        list.append(r);
      }
      blocks.push(section("themes", "Stories, ideas and moments", row, list));
    }
    if (p.topics.length) {
      blocks.push(section("topics", "Topics", node("p", "Share of " + p.name + "'s recordings with each topic. Lift above 1 means more often than the others.", "meta"),
        bars(p.topics.slice(0, 20), t => t.recordings, t => t.label, t => go("explore", "", {unit: "recordings", speaker: p.name, topic: t.topic}), t => `${t.label}: ${t.recordings} recordings, ${(t.share * 100).toFixed(1)}%, lift ${t.lift ?? "–"}`)));
    }
    if (p.subjects.length) {
      blocks.push(section("subjects", "Subjects", bars(p.subjects.slice(0, 20), s => s.recordings, s => s.label, s => go("explore", "", {unit: "mentions", speaker: p.name, value: s.value}))));
    }
    if (p.animals.species.length) {
      const speciesBars = bars(p.animals.species.filter(a => !["animal", "pet"].includes(a.value)).slice(0, 20), a => a.recordings, a => a.value, a => go("animal", a.value, p.coverage_note ? {thread: p.sender} : {speaker: p.name}));
      const stories = node("div", undefined, "stack");
      for (const s of p.animals.stories) { const r = node("div", undefined, "line-item"); r.append(button("🐾 " + s.title, () => showRecording(s.recording_id, {start_ms: s.start_ms}), "link-strong"), node("span", " " + shortDate(s.stamp_local), "meta")); stories.append(r); }
      blocks.push(section("animals", "Animals", speciesBars, p.animals.stories.length ? node("h4", "Animal stories") : node("span"), stories));
    }
    const nameList = (rows, kind) => table([kind, "Recordings", "First", "Last"], rows.map(r => [kind === "Person" ? button(r.name, () => go("person", r.name), "link-strong") : r.name, number(r.recordings), shortDate(r.first), shortDate(r.last)]));
    if (p.people.length || p.places.length) {
      const cols = node("div", undefined, "columns");
      if (p.people.length) { const c = node("div"); c.append(node("h4", "People"), nameList(p.people, "Person")); cols.append(c); }
      if (p.places.length) { const c = node("div"); c.append(node("h4", "Places"), nameList(p.places, "Place")); cols.append(c); }
      blocks.push(section("names", "People and places in their story", cols));
    }
    if (p.about_family.length) {
      const list = node("div", undefined, "stack");
      p.about_family.slice(0, 30).forEach(f => list.append(factCard({...f, unit: "facts", interpretation: f.description})));
      blocks.push(section("family", "Family, partners and pets (" + p.name + "'s …)", list));
    }
    if (p.said_by_others.length) {
      const list = node("div", undefined, "stack");
      p.said_by_others.slice(0, 30).forEach(f => list.append(factCard({...f, unit: "facts", interpretation: f.description})));
      blocks.push(section("others", "What others said about " + p.name, list));
    }
    for (const [id, title] of sections) jump.append(button(title, () => document.getElementById("person-" + id)?.scrollIntoView({behavior: "smooth"}), "link"));
    page.append(jump, ...blocks, node("p", Object.values(p.count_definitions).join(" · "), "meta"));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}
function nextMonth(month) { const [y, m] = month.split("-").map(Number); return m === 12 ? (y + 1) + "-01-01" : y + "-" + String(m + 1).padStart(2, "0") + "-01"; }

// --------------------------------------------------------------------------------------- add & process

async function showLibrary() {
  const request = begin("library");
  try {
    const data = await api("/api/library");
    if (stale(request)) return;
    await vocabulary();
    const page = node("div", undefined, "library");
    page.append(node("h2", "Add & process"), node("p", "Add new videos or transcripts, then press Process. New videos are transcribed on this Mac with the same Whisper model as the rest of the archive. Every stage then runs only on what is new.", "meta"));
    const scan = data.scan;
    const auto = node("section", undefined, "scheduler-panel");
    page.append(auto);
    renderScheduler(auto);
    const status = node("div", undefined, "stat-row");
    for (const [value, text] of [[scan.new.length, "new recordings found"], [scan.changed.length, "changed"], [scan.untranscribed.length, "videos without a transcript"],
                                 [scan.duplicates.length, "copies of indexed videos (skipped)"], [scan.missing, "indexed but no longer in the folder"]]) {
      const t = node("div", undefined, "stat" + (value ? " attention" : ""));
      t.append(node("strong", number(value)), node("span", text, "meta"));
      status.append(t);
    }
    page.append(status);
    const tools = node("div", undefined, "notice");
    tools.append(node("div", "Transcription: " + (scan.transcriber.available ? "MLX Whisper ready (" + scan.transcriber.model + ")" : scan.transcriber.note), "meta"),
                 node("div", "Local model: " + (scan.model_server.reachable ? "LM Studio reachable" + (scan.model_server.model_available ? ", " + scan.model_server.model + " available" : ", " + scan.model_server.model + " not listed") : scan.model_server.note), "meta"),
                 node("div", "Archive folder: " + scan.root, "meta path"));
    page.append(tools);

    const options = node("div", undefined, "process-row");
    const transcribe = node("input"); transcribe.type = "checkbox"; transcribe.checked = true;
    const model = node("input"); model.type = "checkbox"; model.checked = !!scan.model_server.reachable;
    const l1 = node("label", undefined, "checkbox"); l1.append(transcribe, document.createTextNode(" Transcribe new videos"));
    const l2 = node("label", undefined, "checkbox"); l2.append(model, document.createTextNode(" Run local-model stages (facts, themes, conflicts)"));
    const run = button("Process", async () => {
      try { await api("/api/process", {transcribe: transcribe.checked, model: model.checked, speaking: speaking.checked}); showLibrary(); }
      catch (error) { message.textContent = error.message; }
    }, "primary");
    const speaking = node("input"); speaking.type = "checkbox";
    const l3 = node("label", undefined, "checkbox"); l3.append(speaking, document.createTextNode(" Measure speaking style (optional)"));
    options.append(run, l1, l2, l3);
    page.append(options);

    const jobBox = node("div");
    page.append(jobBox);
    const running = data.jobs.find(j => j.status === "running");
    renderJobs(jobBox, data.jobs);
    if (running) { run.disabled = true; pollJobs(jobBox, run); }

    const unread = Object.entries(scan.unsupported || {});
    if (unread.length) page.append(node("p", "Not imported, because this version cannot read them: " + unread.map(([type, count]) => number(count) + " " + type).join(", ") + ".", "meta warn"));
    if (scan.new.length || scan.changed.length || scan.untranscribed.length || scan.duplicates.length) {
      const found = node("div");
      const listRows = entries => table(["Conversation", "Sender", "Recorded", "Files", "Path"], entries.slice(0, 200).map(e => [e.thread, e.sender, recorded(e.recorded, e.zone), e.files.join(", "), node("span", e.key, "path")]));
      if (scan.new.length) found.append(summary("New (" + scan.new.length + ")", listRows(scan.new), true));
      if (scan.changed.length) found.append(summary("Changed (" + scan.changed.length + ")", listRows(scan.changed)));
      if (scan.untranscribed.length) found.append(summary("Need transcription (" + scan.untranscribed.length + ")", listRows(scan.untranscribed)));
      if (scan.duplicates.length) found.append(summary("Copies of indexed videos (" + scan.duplicates.length + ")", table(["New copy", "Already indexed as"], scan.duplicates.slice(0, 200).map(d => [d.key, d.duplicate_of]))));
      page.append(node("h3", "Waiting to be processed"), found);
    }

    page.append(node("h3", "Add files"), uploader(scan));
    const how = node("div", undefined, "meta");
    how.append(node("p", "You can also save new Marco Polo exports straight into the archive folder in the usual layout (Name_N_of_M/<date>_<time>_<zone>_<Sender>/…), and press Process. Byte-identical copies of indexed videos are detected and skipped."),
             node("p", "The app only adds files: uploads go to Added/<Conversation>/ and transcripts are written next to videos that have none. Nothing existing is changed, moved or deleted."));
    page.append(how);

    const cov = data.coverage, th = data.themes;
    page.append(node("h3", "Processing coverage"), table(["Stage", "Recordings complete", "Of"], [
      ["Full-text index", number(cov.fts), number(cov.recordings)], ["Verified videos", number(cov.media), number(cov.recordings)],
      ["Semantic index", number(cov.semantic), number(cov.recordings)], ["Keyword topics", number(cov.rules), number(cov.recordings)],
      ["Animals and subjects", number(data.lexicon), number(cov.recordings)], ["Model facts", number(cov.extraction), number(cov.recordings)],
      ["Themes (stories, ideas, deaths…)", number(th.complete || 0), number(th.recordings || cov.recordings)]]));
    page.append(button("Detailed coverage by conversation", () => { location.hash = ""; document.querySelector("#coverage-tab").click(); }));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

// ------------------------------------------------------------------------------- automatic processing

const PHASE_LABELS = {watching: "Watching", checking: "Checking", blocked: "Waiting", countdown: "Starting soon",
  starting: "Starting", preparing: "Getting ready", needs_you: "Waiting for you", running: "Processing", pausing: "Pausing", postponed: "Postponed", suppressed: "Not this session",
  cooldown: "Cooling down", paused: "Paused", stopped: "Stopped", disabled: "Off", complete: "Complete",
  "not running": "Scheduler not running"};
let schedulerTimer = null;
async function renderScheduler(box) {
  clearTimeout(schedulerTimer);
  let s;
  try { s = await api("/api/scheduler"); } catch (error) { box.replaceChildren(node("p", error.message, "error")); return; }
  const send = async body => {
    try { await api("/api/scheduler", body); message.textContent = "Sent. The scheduler applies it within a few seconds."; }
    catch (error) { message.textContent = error.message; }
    setTimeout(() => renderScheduler(box), 2500);
  };
  if (!s.installed) { box.remove(); return; }  // The idle scheduler is an optional extra with its own setup.
  const cfg = s.config || {};
  box.replaceChildren(node("h3", "Automatic processing"));
  const head = node("div", undefined, "scheduler-head");
  head.append(node("span", (s.running ? "" : "⚠ ") + (PHASE_LABELS[s.phase] || s.phase), "badge " + ({running: "ok", countdown: "partial", stopped: "bad", blocked: "unknown"}[s.phase] || "source")),
              node("span", s.running ? (s.reason || "") : "The scheduler is not running, so nothing starts by itself.", "meta"));
  box.append(head);
  if (s.prompt) {
    const left = Math.max(0, Math.round(s.prompt.deadline - Date.now() / 1000));
    const panel = node("div", undefined, "notice");
    panel.append(node("strong", "Processing will begin in " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0") + " unless you postpone it."));
    const row = node("div", undefined, "actions");
    row.append(button("Start now", () => send({action: "start_now", prompt: s.prompt.id})));
    for (const [text, minutes] of [["Not yet: 15 min", 15], ["30 min", 30], ["1 hour", 60], ["2 hours", 120]]) row.append(button(text, () => send({action: "not_yet", minutes, prompt: s.prompt.id})));
    row.append(button("Don't start this session", () => send({action: "skip_session", prompt: s.prompt.id})));
    panel.append(row);
    box.append(panel);
  }
  const facts = node("div", undefined, "stat-row");
  const done = s.total != null && s.remaining != null ? s.total - s.remaining : null;
  for (const [value, text] of [[done != null ? number(done) + " / " + number(s.total) : "–", "recordings read"],
                               [s.idle_seconds != null ? Math.round(s.idle_seconds / 60) + " min" : "–", "since your last input"],
                               [s.last_run?.started ? new Date(s.last_run.started * 1000).toLocaleString() : "never", "last run started"],
                               [s.last_run?.stop_seconds != null ? s.last_run.stop_seconds + " s" : "–", "last stop took"]]) {
    const t = node("div", undefined, "stat"); t.append(node("strong", value), node("span", text, "meta")); facts.append(t);
  }
  box.append(facts);
  if (s.last_run?.reason) box.append(node("p", "Last run ended because " + s.last_run.reason + ".", "meta"));
  const controls = node("div", undefined, "actions");
  controls.append(cfg.enabled ? button("Turn off automatic processing", () => send({action: "disable"})) : button("Turn on automatic processing", () => send({action: "enable"}), "primary"));
  if (s.phase === "needs_you" && s.needs) {
    const list = node("ul");
    for (const r of s.needs.reasons || []) list.append(node("li", r));
    for (const a of s.needs.apps || []) list.append(node("li", `Close ${a.name} (${(a.mb / 1024).toFixed(1)} GB)`));
    box.append(node("p", "Start now is waiting for room; it starts by itself once this is resolved:", "meta"), list);
    for (const m of s.needs.models || []) controls.append(button(`Eject ${m.id}`, () => send({action: "unload_foreign", instances: [m.id]}), "primary"));
  }
  if (s.phase === "running" && s.progress) box.append(node("p", `${s.progress.done.toLocaleString()} of ${s.progress.total.toLocaleString()} read (${s.progress.percent}%)` +
    (s.progress.per_hour ? ` · about ${Math.round(s.progress.per_hour)} an hour · ${s.progress.hours_left} h left` : ""), "meta"));
  if (["running", "starting", "pausing"].includes(s.phase)) controls.append(button("Pause now", () => send({action: "pause"}), "primary"));
  else if (["preparing", "needs_you"].includes(s.phase)) controls.append(button("Cancel start", () => send({action: "cancel"})));
  else controls.append(button("Start now", () => send({action: "start_now"}), "primary"));
  if (["paused", "stopped", "postponed", "suppressed", "cooldown"].includes(s.phase)) controls.append(button("Resume automatic runs", () => send({action: "resume"})));
  controls.append(button("Not yet: 1 hour", () => send({action: "not_yet", minutes: 60})));
  box.append(controls);
  const settings = node("div", undefined, "inline settings");
  for (const [key, title] of [["idle_minutes", "Start after idle (minutes)"], ["countdown_minutes", "Countdown (minutes)"]]) {
    const input = node("input"); input.type = "number"; input.min = 1; input.max = 240; input.value = cfg[key] ?? "";
    input.addEventListener("change", () => send({action: "set", [key]: Number(input.value)}));
    const l = node("label", title); l.append(input); settings.append(l);
  }
  const ac = node("input"); ac.type = "checkbox"; ac.checked = !!cfg.require_ac_power;
  ac.addEventListener("change", () => send({action: "set", require_ac_power: ac.checked}));
  const acLabel = node("label", undefined, "checkbox"); acLabel.append(ac, document.createTextNode(" Only on AC power"));
  settings.append(acLabel);
  box.append(settings);
  const check = s.last_check;
  if (check) {
    const list = node("ul", undefined, "meta");
    list.append(node("li", `Memory pressure ${({1: "normal", 2: "warning", 4: "critical"})[check.pressure] || check.pressure} · ${check.free_percent}% free · swap +${check.swap_growth_mb} MB in 2 min · other work ${check.cpu_cores} cores`));
    list.append(node("li", "LM Studio: " + (check.lm_instances == null ? "server not running" : check.lm_instances.length ? check.lm_instances.join(", ") : "no model loaded")));
    for (const r of check.reasons || []) list.append(node("li", "Waiting: " + r));
    box.append(summary("Last safety check (" + new Date(check.at * 1000).toLocaleTimeString() + ")", list, !!(check.reasons || []).length));
  }
  box.append(node("p", "Menu-bar helper: " + (s.agent?.running ? "running (it shows the countdown panel)" : "not running — the countdown appears as a notification banner instead"), "meta"));
  if (s.history?.length) box.append(summary("Recent scheduler events", table(["When", "Event", "Detail"], s.history.slice(0, 15).map(h => [new Date(h.at * 1000).toLocaleString(), label(h.event), Object.entries(h).filter(([k]) => !["at", "event"].includes(k)).map(([k, v]) => label(k) + ": " + (Array.isArray(v) ? v.join("; ") : v)).join(" · ")]))));
  schedulerTimer = setTimeout(() => { if (box.isConnected) renderScheduler(box); }, 3000);
}

function renderJobs(box, jobs) {
  box.replaceChildren();
  if (!jobs.length) return;
  const latest = jobs[0];
  const card = node("div", undefined, "card job " + latest.status);
  card.append(node("div", "Latest run · " + latest.status + " · started " + latest.started + " UTC" + (latest.finished ? " · finished " + latest.finished + " UTC" : ""), "meta"));
  const steps = node("ol", undefined, "steps");
  for (const step of latest.steps) {
    const li = node("li", undefined, "step " + step.status);
    const detail = step.detail && typeof step.detail === "object" ? Object.entries(step.detail).map(([k, v]) => label(k) + " " + (typeof v === "object" ? JSON.stringify(v) : v)).join(" · ") : (step.detail || "");
    li.append(node("strong", step.name), node("span", " " + step.status + (step.seconds != null ? " · " + step.seconds + " s" : ""), "meta"));
    if (detail) li.append(node("div", detail, "meta"));
    steps.append(li);
  }
  card.append(steps);
  if (latest.log) card.append(summary("Log", node("pre", latest.log.split("\n").slice(-40).join("\n"), "log"), latest.steps.some(s => s.status === "failed" || s.detail?.failed)));
  box.append(card);
  if (jobs.length > 1) box.append(summary("Earlier runs", table(["Started (UTC)", "Status", "Steps"], jobs.slice(1).map(j => [j.started, j.status, j.steps.length]))));
}
function pollJobs(box, run) {
  jobTimer = setTimeout(async () => {
    try {
      const data = await api("/api/library");
      renderJobs(box, data.jobs);
      if (data.jobs[0]?.status === "running") pollJobs(box, run); else showLibrary();
    } catch { pollJobs(box, run); }
  }, 2500);
}

const recordedLabel = () => "Recorded (" + vocab.time_zone.split("/").pop().replaceAll("_", " ") + " time)";

function uploader(scan) {
  const wrap = node("div", undefined, "uploader");
  const drop = node("label", undefined, "dropzone");
  const input = node("input");
  input.type = "file"; input.multiple = true; input.accept = ".mp4,.json,.srt,.txt,video/mp4,text/plain,application/json";
  drop.append(node("strong", "Drop videos or transcripts here"), node("span", "or click to choose · .mp4 videos, Whisper .json/.srt, or plain .txt transcripts", "meta"), input);
  const rows = node("div", undefined, "stack");
  const pending = [];
  const threadOptions = [...vocab.threads.filter(t => t !== "Unassigned"), "New conversation…"];
  const parseStamp = file => {
    const m = file.name.match(/(\d{4}-\d\d-\d\d)[_ T](\d\d)[-:](\d\d)[-:](\d\d)/);
    if (m) return m[1] + "T" + m[2] + ":" + m[3] + ":" + m[4];
    const d = new Date(file.lastModified);
    return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  };
  const guess = file => {
    const m = file.name.match(/_(?:[A-Z]{3,4}|(?:GMT|UTC)[+-]\d{1,4})_([A-Za-z]+)_([A-Z])\b/);
    return m ? m[1] + " " + m[2] : ownerLabel();
  };
  const addFiles = files => {
    for (const file of files) {
      const row = node("div", undefined, "upload-row");
      const thread = node("select");
      for (const t of threadOptions) { const o = node("option", t); o.value = t; thread.append(o); }
      const custom = node("input"); custom.placeholder = "Conversation name, e.g. Priya K"; custom.hidden = true;
      thread.addEventListener("change", () => { custom.hidden = thread.value !== "New conversation…"; });
      const sender = node("input"); sender.value = guess(file);
      sender.setAttribute("list", "sender-names");
      const when = node("input"); when.type = "datetime-local"; when.step = 1; when.value = parseStamp(file);
      const state = node("span", (file.size / 1048576).toFixed(1) + " MB", "meta");
      const name = node("strong", file.name);
      const remove = button("Remove", () => { row.remove(); pending.splice(pending.findIndex(p => p.file === file), 1); }, "link");
      const fields = node("div", undefined, "inline");
      for (const [title, el] of [["Conversation", thread], ["", custom], ["Sender (as in the export, e.g. Jordan M)", sender], [recordedLabel(), when]]) { const l = node("label", title); l.append(el); fields.append(l); }
      row.append(name, fields, state, remove);
      rows.append(row);
      pending.push({file, thread, custom, sender, when, state});
    }
  };
  input.addEventListener("change", () => addFiles(input.files));
  drop.addEventListener("dragover", event => { event.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", event => { event.preventDefault(); drop.classList.remove("over"); addFiles(event.dataTransfer.files); });
  const names = node("datalist"); names.id = "sender-names";
  for (const {label: n} of vocab.participants.people) { const o = node("option"); o.value = n; names.append(o); }
  const send = async (blob, filename, thread, sender, when) => {
    const params = new URLSearchParams({filename, thread, sender, recorded: when});
    const response = await fetch("/api/upload?" + params, {method: "POST", body: blob, headers: {"Content-Type": "application/octet-stream", "X-Archive-Request": "1"}});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Upload failed");
    return result.saved;
  };
  const uploadAll = button("Add files to the archive", async () => {
    for (const p of [...pending]) {
      const thread = p.thread.value === "New conversation…" ? p.custom.value.trim() : p.thread.value;
      p.state.textContent = "Uploading…";
      try { p.state.textContent = "Saved as " + await send(p.file, p.file.name, thread, p.sender.value.trim(), p.when.value); pending.splice(pending.indexOf(p), 1); }
      catch (error) { p.state.textContent = error.message; p.state.className = "error"; }
    }
  }, "primary");
  const paste = node("details", undefined, "paste");
  paste.append(node("summary", "Or paste a transcript"));
  const text = node("textarea"); text.placeholder = "Transcript text";
  const pThread = node("select");
  for (const t of vocab.threads.filter(t => t !== "Unassigned")) { const o = node("option", t); o.value = t; pThread.append(o); }
  const pSender = node("input"); pSender.value = ownerLabel(); pSender.setAttribute("list", "sender-names");
  const pWhen = node("input"); pWhen.type = "datetime-local"; pWhen.step = 1;
  const pState = node("span", "", "meta");
  const pFields = node("div", undefined, "inline");
  for (const [title, el] of [["Conversation", pThread], ["Sender", pSender], [recordedLabel(), pWhen]]) { const l = node("label", title); l.append(el); pFields.append(l); }
  paste.append(text, pFields, button("Save transcript", async () => {
    if (!text.value.trim() || !pWhen.value) { pState.textContent = "Add the text and the recording time."; return; }
    try { pState.textContent = "Saved as " + await send(new Blob([text.value], {type: "text/plain"}), "pasted.txt", pThread.value, pSender.value.trim(), pWhen.value); text.value = ""; }
    catch (error) { pState.textContent = error.message; }
  }), pState);
  wrap.append(drop, names, rows, uploadAll, paste, node("p", "After adding files, press Process above.", "meta"));
  return wrap;
}

// ---------------------------------------------------------------------------------------- speaking style

function basisBadge(basis) { return basis === "measured" ? badge("Measured", "ok") : badge("Estimate", "partial"); }
function seconds(ms) { return ms == null ? "–" : (ms / 1000).toFixed(1) + " s"; }
function level(value) { return value == null ? "–" : value.toFixed(1) + " dBFS"; }
function speakingLimits(data) {
  const list = node("ul", undefined, "meta");
  for (const text of data.limitations) list.append(node("li", text));
  return summary("What these numbers can and cannot tell you", list);
}
function speakingDetail(style, id) {
  const box = node("div", undefined, "stack");
  if (!style) { box.append(node("p", "Not measured. Speaking style is optional: open the Speaking style tab to run it.", "meta")); return box; }
  const m = style.measured, e = style.estimated;
  const rows = [
    ["measured", "Pauses", number(m.pause_count) + " of at least " + style.settings.minimum_pause_seconds + " s, " + seconds(m.inner_quiet_ms) + " in total"],
    ["measured", "Longest pause", m.pause_count ? seconds(m.longest_pause_ms) : "–"],
    ["measured", "Loudness while sounding", level(m.active_rms_dbfs)],
    ["measured", "Background level", level(m.noise_floor_dbfs)],
    ["estimated", "Pace while speaking", e.wpm_speaking == null ? "–" : Math.round(e.wpm_speaking) + " words per minute"],
    ["estimated", "Pace overall", e.wpm_overall == null ? "–" : Math.round(e.wpm_overall) + " words per minute"],
    ["estimated", "Fillers written down", e.fillers ? "at least " + Object.values(e.fillers).reduce((a, b) => a + b, 0) : "not counted (not English)"]];
  box.append(table(["", "", ""], rows.map(([basis, name, value]) => [basisBadge(basis), name, value])));
  for (const f of style.flags) box.append(node("p", "Caution: " + f.meaning + ".", "meta warn"));
  if (m.longest_pauses.length) {
    const row = node("div", "Longest pauses: ", "chip-row");
    for (const [start, end] of m.longest_pauses) row.append(chip(timestamp(start) + " · " + seconds(end - start), () => showRecording(id, {start_ms: Math.max(0, start - 2000)})));
    box.append(row);
  }
  box.append(speakingLimits(style));
  return box;
}
async function showSpeaking() {
  const request = begin("speaking");
  try {
    const data = await api("/api/speaking");
    if (stale(request)) return;
    const page = node("div"), p = data.progress, left = p.recordings_with_video - p.measured;
    page.append(node("h2", "Speaking style"), node("p", "How things were said: pauses and loudness measured from the audio, and pace estimated from the transcripts you already have. Optional, on this Mac only, and it never changes a recording.", "meta"),
      node("p", number(p.measured) + " of " + number(p.recordings_with_video) + " videos measured" + (p.failed ? ", " + number(p.failed) + " could not be read" : "") + ".", "meta"));
    if (left > 0) page.append(button("Measure " + number(left) + " videos", async () => {
      try { await api("/api/process", {transcribe: false, model: false, speaking: true}); go("library"); }
      catch (error) { message.textContent = error.message; }
    }, "primary"));
    const headers = ["Recordings", "Pace (words/min) · estimate", "Pauses per minute · measured", "Time in pauses · measured", "Loudness (dBFS) · measured"];
    const cells = r => [number(r.recordings), r.wpm_speaking ?? "–", r.pauses_per_minute ?? "–", percent(r.pause_share), r.active_rms_dbfs ?? "–"];
    if (data.people.length) {
      page.append(node("p", data.count_definition, "meta"), node("h3", "By person"), table(["Person", ...headers], data.people.map(r => [r.name, ...cells(r)])));
      for (const person of data.people) page.append(summary(person.name + " by year", table(["Year", ...headers], person.by_year.map(r => [r.year, ...cells(r)])), data.people.length === 1));
      page.append(node("p", "Differences between years mostly reflect phones and background noise. Do not read a change in pauses or loudness as a change in how someone speaks.", "meta warn"));
    }
    if (data.flags.length) page.append(node("h3", "Recordings to be careful with"), table(["Reason", "Recordings"], data.flags.map(f => [f.meaning, number(f.recordings)])));
    page.append(speakingLimits(data));
    content.replaceChildren(page);
  } catch (error) { fail(request, error); }
}

// ----------------------------------------------------------------------------------------------- wiring

document.querySelector("#collections-tab").addEventListener("click", () => go("collections"));
document.querySelector("#explore-tab").addEventListener("click", () => go("explore", "", lastExplore));
document.querySelector("#people-tab").addEventListener("click", () => go("people"));
document.querySelector("#speaking-tab").addEventListener("click", () => go("speaking"));
document.querySelector("#library-tab").addEventListener("click", () => go("library"));
vocabulary().then(data => {
  for (const name of data.speakers) document.querySelector("#speakers").append(new Option(name, name));
  for (const example of data.examples) document.querySelector("#examples").append(button(example, () => { question.value = example; search(); }, "example"));
}).catch(() => {});
if (location.hash) route();
