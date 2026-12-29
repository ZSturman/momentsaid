const form = document.querySelector("#search"), content = document.querySelector("#content");
const message = document.querySelector("#message"), viewer = document.querySelector("#viewer");
const question = document.querySelector("#question");
let sequence = 0, viewerSequence = 0, topicList = [];

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function button(label, action, className) {
  const item = node("button", label, className);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}
async function api(path, body) {
  const options = {cache: "no-store"};
  if (body) Object.assign(options, {method: "POST", body: JSON.stringify(body),
    headers: {"Content-Type": "application/json", "X-Archive-Request": "1"}});
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The archive request failed.");
  return data;
}
function number(value) { return value == null ? "–" : Number(value).toLocaleString(); }
function percent(value) { return value == null ? "–" : Math.round(value * 100) + "%"; }
function timestamp(value) {
  if (value == null) return "Untimed";
  const s = Math.floor(value / 1000);
  return [Math.floor(s / 60), s % 60].map(v => String(v).padStart(2, "0")).join(":");
}
function recorded(value, zone) { return value ? value.replace("T", " ").slice(0, 16) + (zone ? " " + zone : "") : "Date unknown"; }
function summary(label, child, open) {
  const item = node("details");
  if (open) item.open = true;
  item.append(node("summary", label), child);
  return item;
}
function badge(text, kind) { return node("span", text, "badge " + (kind || "")); }
function filterParams() { return new URLSearchParams([...new FormData(form)].filter(([, value]) => value)); }
function tab(name) {
  document.body.dataset.view = name;  // The page title and example questions belong to Search only.
  for (const el of document.querySelectorAll("nav .tab")) el.classList.toggle("active", el.id === name + "-tab");
}
function closeViewer() { viewerSequence++; viewer.hidden = true; viewer.replaceChildren(); }
function label(text) { return String(text || "").replaceAll("_", " "); }
function table(headers, rows) {
  const wrap = node("div", undefined, "table-wrap"), t = node("table"), head = node("tr");
  for (const h of headers) head.append(node("th", h));
  t.append(head);
  for (const row of rows) {
    const tr = node("tr");
    for (const cell of row) {
      const td = node("td");
      if (cell instanceof Node) td.append(cell); else td.textContent = cell == null ? "–" : String(cell);
      tr.append(td);
    }
    t.append(tr);
  }
  wrap.append(t);
  return wrap;
}
function bars(items, valueOf, labelOf, onClick, tipOf) {
  // Single-series bar chart: one hue, values in text, hover title per bar.
  const chart = node("div", undefined, "bars");
  const max = Math.max(1, ...items.map(valueOf));
  for (const item of items) {
    const row = node("div", undefined, "bar-row");
    const name = node("span", labelOf(item), "bar-label");
    const track = node("span", undefined, "bar-track");
    const fill = node("span", undefined, "bar-fill");
    fill.style.width = (100 * valueOf(item) / max) + "%";
    track.append(fill);
    const value = node("span", number(valueOf(item)), "bar-value");
    row.title = tipOf ? tipOf(item) : labelOf(item) + ": " + number(valueOf(item));
    row.append(name, track, value);
    if (onClick) {
      row.tabIndex = 0;
      row.classList.add("clickable");
      row.addEventListener("click", () => onClick(item));
      row.addEventListener("keydown", event => { if (event.key === "Enter") onClick(item); });
    }
    chart.append(row);
  }
  return chart;
}

// ---------------------------------------------------------------- evidence

function confidenceText(hit) {
  const parts = [];
  if (hit.confidence != null) parts.push("statement " + Number(hit.confidence).toFixed(2));
  if (hit.date_confidence != null) parts.push("date " + Number(hit.date_confidence).toFixed(2));
  if (hit.location_confidence != null) parts.push("place " + Number(hit.location_confidence).toFixed(2));
  return parts.length ? "Provisional scores: " + parts.join(" · ") : "";
}
function evidenceCard(hit, index) {
  const card = node("article", undefined, "card");
  const speakerName = (hit.speaker || "").split(" ")[0];
  const about = hit.subject && hit.subject !== speakerName ? " · about " + hit.subject : "";
  const name = "Said by " + (hit.speaker || "") + about + " · " + (hit.thread || "") + " · recorded " + recorded(hit.date, hit.zone);
  card.append(node("div", (index ? "[" + index + "] " : "") + name, "meta"));
  if (hit.description) {
    const interp = node("p", undefined, "interpretation");
    interp.append(badge(hit.method === "llm" ? "Model interpretation" : hit.method === "rules" ? "Rule match" : "Interpretation", "interp"),
                  document.createTextNode(" " + hit.description));
    card.append(interp);
    const facts = [hit.kind, hit.modality, hit.stance].filter(Boolean).map(label).join(" · ");
    card.append(node("div", (facts ? facts + " · " : "") + (hit.temporal_label || ""), "meta"));
  } else if (hit.topic_label) {
    card.append(node("div", "Topic: " + hit.topic_label + (hit.matched ? " (keyword “" + hit.matched + "”)" : " (model label)"), "meta"));
  }
  const quote = node("blockquote");
  quote.append(badge("Transcript", "source"), document.createTextNode(" " + (hit.quote || "")));
  card.append(quote);
  if (hit.corrected_text) card.append(node("p", "Corrected transcript: " + hit.corrected_text, "meta"));
  const conf = confidenceText(hit);
  if (conf) card.append(node("div", conf, "meta"));
  const flags = hit.confidence_factors || {};
  if (flags.addressee_not_referenced) card.append(node("div", "Check attribution: the quote never refers to the person it is said to be about.", "meta warn"));
  if (flags.object_name_not_in_transcript) card.append(node("div", "Check names: " + flags.object_name_not_in_transcript.join(", ") + " does not appear in the transcript.", "meta warn"));
  if (hit.corrected) card.append(badge("Corrected by you", "ok"));
  card.append(button(hit.start_ms == null ? "Open source" : "Play at " + timestamp(hit.start_ms), () => showRecording(hit.recording_id, hit)));
  if (hit.context && hit.context !== hit.quote) card.append(summary("Surrounding passage", node("p", hit.context)));
  return card;
}
function structuredExtras(structured) {
  const box = node("div");
  if (!structured) return box;
  if (structured.count_definition) box.append(node("p", "Count definition: " + structured.count_definition, "meta"));
  if (structured.confirmed != null) {
    box.append(table(["Confirmed recordings", "Possible recordings", "Estimated distinct trips"],
                     [[structured.confirmed, structured.possible, structured.distinct_trips]]));
    const topics = Object.values(structured.topics || {});
    if (topics.length) box.append(table(["Topic", "Confirmed recordings with topic", "Within 10 min of the commute statement", "Possible recordings with topic"],
      topics.map(t => [t.label, t.confirmed_recordings_with_topic, t.within_10_minutes_of_commute_statement, t.possible_recordings_with_topic])));
  }
  if (structured.by_year) box.append(table(["Year", "Recordings with topic", "All recordings", "Share", "Mentions", "Sessions", "Tagged minutes"],
    structured.by_year.map(y => [y.year, y.recordings_with_topic, y.recordings, percent(y.share), y.mentions, y.sessions, y.tagged_minutes])));
  if (structured.periods_rate || structured.periods_gap) {
    const rows = [...(structured.periods_rate || []).map(p => ["Rate method", p.start + " – " + p.end, p.recordings, p.sessions]),
                  ...(structured.periods_gap || []).map(p => ["Gap method", p.start + " – " + p.end, p.recordings, p.sessions])];
    if (rows.length) box.append(table(["Method", "Period", "Recordings", "Sessions"], rows));
  }
  if (structured.timeline) box.append(table(["Recorded", "Stance", "Direction", "Statement"],
    structured.timeline.map(t => [t.date, label(t.stance), t.position > 0 ? "affirms" : t.position < 0 ? "denies" : "qualified", t.statement])));
  if (structured.changes && structured.changes.length) {
    const list = node("ul");
    for (const change of structured.changes) list.append(node("li", change.from.date + " → " + change.to.date + ": “" + change.from.statement + "” then “" + change.to.statement + "”"));
    box.append(node("h3", "Changes in direction"), list);
  }
  const items = structured.items || [];
  if (items.length && items[0].employer) box.append(table(["Employer or role", "Statuses", "Statements", "Observed", "In period"],
    items.map(e => [e.employer, Object.entries(e.statuses).map(([k, v]) => k + " " + v).join(", "), e.statements, e.first_observed + " – " + e.last_observed, e.in_window ? "dated" : e.near_window ? "nearby" : ""])));
  else if (items.length && items[0].place) box.append(table(["From", "Until", "Place", "Precision"], items.slice(0, 60).map(i => [i.when, i.until, i.place, i.precision])));
  else if (items.length && items[0].classification) box.append(table(["Relation", "Classification", "Earlier", "Later"],
    items.slice(0, 60).map(i => [label(i.relation), label(i.classification), i.source, i.target])));
  else if (items.length && items[0].gap_months) box.append(table(["Speaker", "Topic", "First period", "Quiet months", "Their recordings in gap", "Returned"],
    items.map(i => [i.speaker, i.label, i.first_period.join(" – "), i.gap_months, i.recordings_during_gap, i.returned.join(" – ")])));
  else if (items.length && items[0].lift !== undefined) box.append(table(["Topic", "Recordings", "Share", "Share of all recordings", "Lift"],
    items.slice(0, 15).map(i => [i.label, i.recordings, percent(i.share_of_activity_recordings), percent(i.share_of_all_recordings), i.lift])));
  else if (items.length && items[0].sessions !== undefined && items[0].statements !== undefined) box.append(table(["Subject", "Statements", "Sessions", "First", "Last"],
    items.map(i => [i.label, i.statements, i.sessions, i.first, i.last])));
  else if (items.length && items[0].when) box.append(table(["Person", "Event", "When", "Recordings"], items.slice(0, 40).map(i => [i.subject, i.description, i.when, i.recordings])));
  if (structured.prospective && structured.prospective.length) {
    const list = node("div");
    for (const hit of structured.prospective.slice(0, 10)) list.append(evidenceCard(hit));
    box.append(summary("Applications, interviews, offers and plans (" + structured.prospective.length + ", not counted as jobs)", list));
  }
  if (structured.excluded && structured.excluded.length) {
    const list = node("ul");
    for (const item of structured.excluded.slice(0, 30)) list.append(node("li", (item.date || "").slice(0, 10) + " · " + item.reason + (item.quote ? " · “" + item.quote + "”" : item.description ? " · " + item.description : "")));
    box.append(summary("Excluded candidates (" + structured.excluded.length + ")", list));
  }
  return box;
}
function explanationPanel(result) {
  const e = result.explanation || {};
  const box = node("div", undefined, "explain");
  const rows = [
    ["Question type", label(e.intent)],
    ["People", (e.resolved_entities?.people || []).join(", ") || "none named"],
    ["About", e.resolved_entities?.subject || "–"],
    ["Recordings by", e.resolved_entities?.speaker_filter || "anyone"],
    ["Topics", (e.resolved_entities?.topics || []).map(t => t.label).join(", ") || "–"],
    ["Activity", label(e.resolved_entities?.activity) || "–"],
    ["Dates apply to", e.temporal_constraints?.axis],
    ["Date window", (e.temporal_constraints?.window || []).filter(Boolean).join(" to ") || "none"],
    ["Event window", (e.temporal_constraints?.event_window || []).filter(Boolean).join(" to ") || "none"],
    ["Known by", e.temporal_constraints?.known_by || "–"],
    ["Methods", (e.search_methods || []).join(", ")],
    ["Candidates", Object.entries(e.candidates || {}).map(([k, v]) => label(k) + " " + v).join(" · ")],
  ];
  box.append(table(["Step", "Value"], rows));
  for (const note of e.notes || []) box.append(node("p", note, "meta"));
  if (e.count_definition) box.append(node("p", "Counting: " + e.count_definition, "meta"));
  const scope = e.coverage?.scope;
  if (scope) box.append(node("p", "Coverage in scope: " + number(scope.recordings) + " recordings · full text " + number(scope.fts) + " · semantic " + number(scope.semantic) + " · keyword topics " + number(scope.rules) + " · model extraction " + number(scope.extraction), "meta"));
  const limits = node("ul");
  for (const limit of e.coverage_limitations || []) limits.append(node("li", limit));
  box.append(node("h3", "Limitations"), limits);
  return box;
}

async function search() {
  const request = ++sequence;
  tab("search");
  message.textContent = "Searching the archive…";
  try {
    const result = await api("/api/search?" + filterParams());
    if (request !== sequence) return;
    const scope = result.coverage.scope;
    message.textContent = number(scope.recordings) + " recordings in scope · model extraction covers " + number(scope.extraction) + " · keyword topics cover " + number(scope.rules) + " · " + result.elapsed_ms + " ms";
    const panel = node("div", undefined, "summary");
    const status = result.status;
    panel.append(node("div", undefined, "status-line"));
    const quotesOnly = !result.structured && !result.synthesis && result.evidence.length > 0;
    if (quotesOnly) panel.firstChild.append(badge("search results", "ok"));
    else panel.firstChild.append(badge(status, status === "supported" ? "ok" : status === "unknown" ? "unknown" : status === "contradicted" ? "bad" : "partial"),
      node("span", result.confidence > 0 ? " Provisional support " + Number(result.confidence).toFixed(2) : " No supported conclusion", "meta"));
    panel.append(node("p", result.synthesis || result.answer, "answer"));
    if (result.confidence_basis) panel.append(node("p", result.confidence_basis, "meta"));
    if (result.synthesis_notice) panel.append(node("p", result.synthesis_notice, "meta"));
    panel.append(structuredExtras(result.structured));
    panel.append(summary("How this was answered", explanationPanel(result)));
    content.replaceChildren(panel);
    const structured = result.structured?.evidence || [];
    if (structured.length) {
      content.append(node("h2", "Supporting evidence"));
      for (const hit of structured) content.append(evidenceCard(hit));
    }
    if (result.related_claims?.length) {
      content.append(node("h2", "Related extracted statements"));
      for (const hit of result.related_claims) content.append(evidenceCard(hit));
    }
    if (result.evidence.length) {
      content.append(node("h2", "Transcript passages"));
      for (const [i, hit] of result.evidence.entries()) content.append(evidenceCard(hit, i + 1));
    }
  } catch (error) {
    if (request === sequence) message.replaceChildren(node("span", error.message, "error"));
  }
}

// ---------------------------------------------------------------- viewer and corrections

function correctionForm(fields, submitLabel, onSubmit) {
  const formEl = node("form", undefined, "correction");
  const inputs = {};
  for (const [name, title, value, kind] of fields) {
    const wrap = node("label", title);
    const input = kind === "select" ? node("select") : kind === "area" ? node("textarea") : node("input");
    if (kind === "select") for (const [v, t] of value) { const o = node("option", t); o.value = v; input.append(o); }
    else if (value != null) input.value = value;
    inputs[name] = input;
    wrap.append(input);
    formEl.append(wrap);
  }
  const reason = node("input");
  reason.required = true;
  reason.placeholder = "Reason (required)";
  const status = node("span", "", "meta");
  formEl.append(reason, node("button", submitLabel), status);
  formEl.addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const values = Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]));
      await onSubmit(values, reason.value.trim());
      status.textContent = "Saved. Later answers use this correction.";
    } catch (error) { status.textContent = error.message; }
  });
  return formEl;
}
function claimTools(claim, refresh) {
  const box = node("div", undefined, "tools");
  const send = (body) => api("/api/correct", {type: "claim", claim_id: claim.claim_id, ...body});
  box.append(summary("Correct this statement", node("div")));
  const panel = box.lastChild.lastChild;
  panel.append(correctionForm([["action", "Action", [["reject", "Reject as incorrect"], ["restore", "Restore"]], "select"]], "Save",
    async (v, reason) => { await send({action: v.action, reason}); refresh(); }));
  panel.append(correctionForm([
    ["subject", "About (person)", claim.subject], ["description", "Statement", claim.description],
    ["modality", "Modality", [["", "unchanged"], ...["actual", "negated", "habitual", "habitual_past", "planned", "possible", "hypothetical", "desired", "question", "reported", "quoted"].map(m => [m, label(m)])], "select"],
    ["stance", "Stance (beliefs)", [["", "unchanged"], ...["endorses", "rejects", "uncertain", "qualifies"].map(m => [m, m])], "select"],
    ["earliest", "Event from (YYYY-MM-DD)", claim.event_time?.earliest || ""], ["latest", "Event before (YYYY-MM-DD)", claim.event_time?.latest_exclusive || ""],
    ["location", "Place", claim.location || ""]], "Save revision",
    async (v, reason) => {
      const updated = {};
      for (const [key, value] of Object.entries(v)) {
        const original = key === "earliest" ? claim.event_time?.earliest : key === "latest" ? claim.event_time?.latest_exclusive : claim[key];
        if (value && value !== (original || "")) updated[key] = value;
      }
      if (!Object.keys(updated).length) throw new Error("Change at least one field.");
      await send({action: "revise", updated, reason}); refresh();
    }));
  panel.append(correctionForm([["duplicate_of", "Duplicate of claim ID", ""]], "Mark duplicate",
    async (v, reason) => { await send({action: "duplicate", updated: {duplicate_of: v.duplicate_of}, reason}); refresh(); }));
  panel.append(button("Show correction history", async () => {
    const data = await api("/api/claim/" + claim.claim_id + "/history");
    const list = node("ul");
    for (const c of data.corrections) list.append(node("li", c.created_at + " · " + c.action + " · " + (c.payload || "") + " · " + c.reason));
    if (!data.corrections.length) list.append(node("li", "No corrections."));
    panel.append(list);
  }));
  return box;
}

async function showRecording(id, hit) {
  const request = ++viewerSequence;
  viewer.hidden = false;
  if (matchMedia("(max-width: 900px)").matches) viewer.scrollIntoView({block: "start"});
  viewer.replaceChildren(node("p", "Opening source…"));
  try {
    const record = await api("/api/recording/" + id);
    if (request !== viewerSequence) return;
    const refresh = () => showRecording(id, hit);
    const title = node("header");
    title.append(node("h2", record.sender + " · " + record.thread), button("Close", closeViewer));
    viewer.replaceChildren(title, node("div", "Recorded " + recorded(record.stamp_local, record.zone), "meta"));
    const player = node("video");
    player.controls = true;
    player.preload = "metadata";
    if (record.path) {
      player.src = "/media/" + id;
      if (hit?.start_ms != null) player.addEventListener("loadedmetadata", () => { player.currentTime = hit.start_ms / 1000; }, {once: true});
      viewer.append(player);
    } else viewer.append(node("p", "Original video unavailable.", "error"));
    if (hit?.quote) {
      const q = node("blockquote");
      q.append(badge("Transcript", "source"), document.createTextNode(" " + hit.quote));
      viewer.append(q);
      if (hit.description) viewer.append(node("p", "Interpretation: " + hit.description, "meta"));
    }
    viewer.append(node("div", "Date basis: " + record.stamp_basis, "meta"));
    if (record.path) viewer.append(node("div", record.path, "meta path"));
    const flags = JSON.parse(record.flags || "[]");
    if (flags.length) viewer.append(node("div", "Transcript flags: " + flags.map(label).join(", "), "meta warn"));

    const transcript = node("div", undefined, "transcript");
    const cited = new Set([hit?.segment_id, hit?.segment_end_id].filter(Boolean));
    let active = null;
    for (const seg of record.segments) {
      const valid = seg.start_ms != null && seg.end_ms != null && seg.end_ms > seg.start_ms && seg.start_ms >= 0 && (record.duration_ms == null || seg.end_ms <= record.duration_ms);
      const row = node("div", undefined, "segment-row");
      const play = button(timestamp(valid ? seg.start_ms : null) + "  " + seg.text.trim(), () => { if (record.path && valid) { player.currentTime = seg.start_ms / 1000; player.play(); } }, "segment");
      if (cited.has(seg.id) || (hit?.segment_id && hit.segment_end_id && seg.id > hit.segment_id && seg.id < hit.segment_end_id)) { play.classList.add("active"); active = active || row; }
      row.append(play);
      if (seg.corrected) row.append(node("div", "Corrected: " + seg.corrected, "meta"));
      const fix = summary("Correct text", correctionForm([["text", "Corrected text", seg.corrected || seg.text.trim(), "area"]], "Save",
        async (v, reason) => { await api("/api/correct", {type: "transcript", segment_id: seg.id, text: v.text, reason}); refresh(); }));
      fix.classList.add("fix");
      row.append(fix);
      transcript.append(row);
    }
    const disclosure = summary("Transcript (" + record.segments.length + " segments)", transcript, true);
    viewer.append(disclosure);
    if (active) setTimeout(() => active.scrollIntoView({block: "center"}), 50);

    const claims = node("div", undefined, "stack");
    for (const claim of record.claims) {
      const item = node("div", undefined, "claim");
      item.append(node("p", claim.description), node("div", [claim.kind, claim.modality, claim.temporal_label].map(label).join(" · "), "meta"),
                  node("div", "“" + claim.quote + "”", "meta"), node("div", confidenceText(claim), "meta"));
      item.append(button(claim.start_ms == null ? "Show quote" : "Play " + timestamp(claim.start_ms), () => showRecording(id, claim)));
      item.append(claimTools(claim, refresh));
      claims.append(item);
    }
    if (!record.claims.length) claims.append(node("p", "No extracted statements for this recording yet.", "meta"));
    viewer.append(summary("Extracted statements (" + record.claims.length + ")", claims));

    const topics = node("div");
    for (const t of record.topics) {
      const chip = node("span", label(t.topic) + " · " + t.mentions + " · " + t.methods, "chip");
      chip.append(button("Remove", async () => {
        try { await api("/api/correct", {type: "topic", recording_id: id, topic: t.topic, action: "remove", reason: "Topic not discussed (removed in the viewer)"}); refresh(); }
        catch (error) { message.textContent = error.message; }
      }, "link"));
      topics.append(chip);
    }
    topics.append(correctionForm([["topic", "Add topic", topicList.map(t => [t.id, t.label]), "select"]], "Add",
      async (v, reason) => { await api("/api/correct", {type: "topic", recording_id: id, topic: v.topic, action: "add", reason}); refresh(); }));
    viewer.append(summary("Topics (" + record.topics.length + ")", topics));

    if (record.themes?.length) {
      const themes = node("div", undefined, "stack");
      for (const item of record.themes) {
        const row = node("div", undefined, "claim");
        row.append(node("div", label(item.type), "meta"), node("p", item.title, "interpretation"), node("p", item.summary, "meta"));
        if (item.start_ms != null) row.append(button("Play " + timestamp(item.start_ms), () => showRecording(id, {start_ms: item.start_ms, quote: item.quote, description: item.summary})));
        if (item.group_key) row.append(button("Every mention", () => { location.hash = "#group/" + item.group_key; }));
        themes.append(row);
      }
      viewer.append(summary("Themes (" + record.themes.length + ")", themes, true));
    }
    if (record.mentions?.length) {
      const chips = node("div");
      for (const m of record.mentions) {
        const chip = button((m.facet === "animal" ? "🐾 " : "") + (m.facet === "animal" ? m.value : label(m.value.split(".").pop())) + " · " + m.mentions,
          () => { if (m.start_ms != null && record.path) { const player = viewer.querySelector("video"); player.currentTime = m.start_ms / 1000; player.play(); } }, "chip-button");
        chip.title = m.facet === "animal" ? m.family : m.value;
        chips.append(chip);
      }
      viewer.append(summary("Animals and subjects (" + record.mentions.length + ")", chips));
    }

    if (record.replies.length) {
      const links = node("div", undefined, "stack");
      for (const reply of record.replies) {
        const row = node("div");
        const grade = reply.status === "inferred" ? "inferred, " + (reply.support || "ungraded") + " word support" : reply.status;
        row.append(button(reply.direction + " · " + recorded(reply.date) + " · " + grade, () => showRecording(reply.other_id)));
        if (reply.quote) row.append(node("p", "Cue: “" + reply.quote + "”", "meta"));
        if (reply.shared_rare_words?.length) row.append(node("p", "Shared words: " + reply.shared_rare_words.join(", "), "meta"));
        const later = reply.direction === "Replies to" ? id : reply.other_id, earlier = reply.direction === "Replies to" ? reply.other_id : id;
        row.append(correctionForm([["status", "Review", [["confirmed", "Confirm"], ["rejected", "Reject"]], "select"]], "Save review",
          async (v, reason) => { await api("/api/correct", {type: "reply", later_id: later, earlier_id: earlier, status: v.status, reason}); refresh(); }));
        links.append(row);
      }
      viewer.append(summary("Conversation links (" + record.replies.length + ")", links));
    }
    if (record.path) viewer.append(summary("Speaking style", speakingDetail(record.speaking, id)));
    const processing = node("div");
    for (const [stage, states] of Object.entries(record.processing)) {
      for (const state of states) processing.append(node("p", stage + " · " + state.status + " · " + state.revision, "meta"));
    }
    viewer.append(summary("Processing stages", processing));
  } catch (error) {
    if (request === viewerSequence) viewer.replaceChildren(node("p", error.message, "error"), button("Close", closeViewer));
  }
}

// ---------------------------------------------------------------- timeline

// ---------------------------------------------------------------- analytics

function shadedShare(value) {
  const cell = node("span", percent(value), "shade");
  cell.style.setProperty("--level", Math.min(1, (value || 0) * 4));
  return cell;
}
async function showAnalytics() {
  const request = ++sequence;
  tab("analytics");
  message.textContent = "Loading analytics…";
  try {
    const {coverage, metrics} = await api("/api/analytics?" + filterParams());
    if (request !== sequence) return;
    message.textContent = number(metrics.recordings_in_scope) + " recordings in scope. Keyword topics cover " + number(coverage.scope.rules) + "; model extraction covers " + number(coverage.scope.extraction) + ".";
    const sections = [];
    const units = node("ul", undefined, "meta");
    for (const [k, v] of Object.entries(metrics.units)) units.append(node("li", label(k) + ": " + v));
    sections.push(summary("Units used on this page", units));
    const years = Object.keys(metrics.recordings_by_year);
    sections.push(node("h2", "Topic share by year"), node("p", "Share of each year's recordings that mention the topic. Years differ in how much was recorded, so shares, not raw counts, are compared.", "meta"),
      table(["Topic", "Recordings", ...years], metrics.topic_by_year.map(t => [t.label, t.recordings, ...years.map(y => shadedShare(t.by_year[y]?.share))])),
      node("p", "Recordings per year: " + years.map(y => y + " " + number(metrics.recordings_by_year[y])).join(" · "), "meta"));
    const people = node("div", undefined, "columns");
    for (const [person, topics] of Object.entries(metrics.topics_by_person)) {
      const col = node("div");
      col.append(node("h3", person), table(["Topic", "Recordings", "Share"], topics.map(t => [t.label, t.recordings, percent(t.share)])));
      people.append(col);
    }
    sections.push(node("h2", "Topics by person"), people);
    sections.push(node("h2", "Conversation frequency"), node("p", "Recordings per month (bar) with hours recorded in the tooltip.", "meta"),
      bars(metrics.conversation_frequency, m => m.recordings, m => m.month, null,
        m => m.month + ": " + m.recordings + " recordings (" + Object.entries(m.by_sender).map(([k, v]) => k + " " + v).join(", ") + "), " + m.hours + " hours"));
    sections.push(node("h2", "Activities reported while recording"), table(["Activity", "Recordings", "By year"],
      metrics.activity_frequency.map(a => [a.activity, a.recordings, Object.entries(a.by_year).map(([y, c]) => y + ": " + c).join(" · ")])));
    sections.push(node("h2", "Employment changes"), table(["Recorded", "Person", "Change", "Employer or role", "Statement"],
      metrics.employment_changes.map(c => [c.date, c.subject, c.status, c.employer, c.description])));
    sections.push(node("h2", "Places mentioned"), table(["Place", "Statements", "About"], metrics.locations.map(l => [l.place, l.statements, Object.entries(l.people).map(([k, v]) => k + " " + v).join(", ")])));
    const named = node("div", undefined, "columns");
    for (const [kind, list] of Object.entries(metrics.entities || {})) {
      const col = node("div");
      col.append(node("h3", label(kind) === "person" ? "People" : label(kind) === "place" ? "Places" : "Organizations"),
                 table(["Name", "Recordings", "First", "Last"], list.map(e => [e.name, e.recordings, e.first, e.last])));
      named.append(col);
    }
    sections.push(node("h2", "Named people, places and organizations"), node("p", "Proper names in extracted statements. Spelling variants are not merged automatically.", "meta"), named);
    sections.push(node("h2", "Topics that occur together"), node("p", "Lift above 1 means the pair shares recordings more often than chance.", "meta"),
      table(["Topic", "With", "Recordings", "Lift"], metrics.topic_cooccurrence.map(c => [c.a, c.b, c.recordings, c.lift])));
    sections.push(node("h2", "Disagreements"), table(["Subject", "Statements", "Sessions"], metrics.disagreements.map(d => [d.topic, d.statements, d.sessions])));
    const phases = node("div", undefined, "columns");
    for (const [person, list] of Object.entries(metrics.life_phases)) {
      const col = node("div");
      col.append(node("h3", person), table(["From", "To", "Place", "Work"], list.map(p => [p.start, p.end, p.place, p.work])));
      phases.append(col);
    }
    sections.push(node("h2", "Life phases (provisional)"), node("p", "Derived from dated statements about where someone lived and worked; a phase changes when either changes.", "meta"), phases);
    const recurring = node("div");
    recurring.append(button("Find interests that lapsed and returned", async () => {
      recurring.replaceChildren(node("p", "Computing…", "meta"));
      try {
        const data = await api("/api/recurring?" + filterParams());
        recurring.replaceChildren(node("p", data.answer), structuredExtras(data));
      } catch (error) { recurring.replaceChildren(node("p", error.message, "error")); }
    }));
    sections.push(node("h2", "Recurring interests"), recurring);
    content.replaceChildren(...sections);
  } catch (error) {
    if (request === sequence) message.replaceChildren(node("span", error.message, "error"));
  }
}

function firstSteps() {
  const card = node("div", undefined, "card"), steps = node("ol");
  card.append(node("h2", "Start your archive"), node("p", "Nothing has been added yet. The app reads a folder of videos and never changes, moves or deletes them.", "meta"), steps);
  for (const [text, command] of [
    ["Put your Marco Polo export, or your own dated video recordings, in one folder.", ""],
    ["In Terminal, import the folder. This also transcribes recordings that have no transcript, and builds the search index:", 'conversation-archive process "/path/to/your/folder" --no-model'],
    ["Check who is in the archive, and who “I” is:", "conversation-archive participants"]]) {
    const step = node("li", text);
    if (command) step.append(node("pre", command));
    steps.append(step);
  }
  card.append(node("p", "Then reload this page. The README covers file names, transcription and the optional local model.", "meta"));
  return card;
}

async function showCoverage() {
  const request = ++sequence;
  tab("coverage");
  message.textContent = "";
  try {
    const data = await api("/api/status");
    if (request !== sequence) return;
    const section = node("div", undefined, "card");
    section.append(node("h2", "Stage coverage"));
    section.append(table(["Stage", "Recordings"], [["Full-text search", "fts"], ["Semantic search", "semantic"], ["Video duration and checksum", "media"],
      ["Keyword topics and activity rules", "rules"], ["Model extraction", "extraction"], ["Reply scan", "relations"]].map(([l, k]) => [l, number(data[k]) + " / " + number(data.recordings)])));
    const p = data.extraction_progress || {};
    const extraction = node("div", undefined, "card");
    extraction.append(node("h2", "Model extraction progress"));
    if (p.threads) extraction.append(table(["Conversation", "Recordings", "Extracted", "Failed"], p.threads.map(t => [t.thread, number(t.recordings), number(t.complete), number(t.failed)])));
    extraction.append(node("p", "Revision " + (p.revision || "none") + " · " + number(p.chunks) + " chunks · " + number(p.claims_kept) + " statements kept · " + number(p.chunks_completed_last_hour) + " chunks in the last hour" + (p.estimated_hours_remaining_all_threads ? " · about " + p.estimated_hours_remaining_all_threads + " hours left for all conversations at that rate" : ""), "meta"));
    if (p.rejected_facts) extraction.append(node("p", "Rejected model facts: " + Object.entries(p.rejected_facts).map(([k, v]) => label(k) + " " + v).join(", "), "meta"));
    const threads = node("div", undefined, "card");
    threads.append(node("h2", "Conversations"), table(["Conversation", "Recordings", "First", "Last"], data.threads.map(t => [t.thread, number(t.recordings), (t.first || "").slice(0, 10), (t.last || "").slice(0, 10)])));
    content.replaceChildren(section, extraction, threads);
  } catch (error) {
    if (request === sequence) message.replaceChildren(node("span", error.message, "error"));
  }
}

form.addEventListener("submit", event => { event.preventDefault(); search(); });
document.querySelector("#search-tab").addEventListener("click", () => {
  if (location.hash) history.replaceState(null, "", location.pathname);
  if (question.value.trim()) search();
  else { sequence++; tab("search"); content.replaceChildren(node("p", "Enter a question or phrase.", "empty")); message.textContent = ""; }
});
document.querySelector("#timeline-tab").addEventListener("click", () => { location.hash = "#timeline"; });
document.querySelector("#coverage-tab").addEventListener("click", showCoverage);
document.querySelector("#analytics-tab").addEventListener("click", showAnalytics);
api("/api/topics").then(data => { topicList = data; }).catch(() => {});
api("/api/status").then(data => {
  document.querySelector("#archive-count").textContent = number(data.recordings) + (data.recordings === 1 ? " recording" : " recordings") + " · local only";
  if (!data.recordings && !location.hash) content.replaceChildren(firstSteps());
  for (const thread of data.threads) {
    const option = node("option", thread.thread);
    option.value = thread.thread;
    document.querySelector("#threads").append(option);
  }
}).catch(error => { message.textContent = error.message; });
