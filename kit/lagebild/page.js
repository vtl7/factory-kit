'use strict';
const headline = document.getElementById('headline');
const stand = document.getElementById('stand');
const notes = document.getElementById('notes');
const groups = document.getElementById('groups');
const gone = document.getElementById('gone');
const refresh = document.getElementById('refresh');
const said = document.getElementById('said');
let previous = '', lastStand = null, failures = 0, pending = false, timer = null, nextAt = 0, interval = 5000;
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function link(text, url, className) {
  if (typeof url !== 'string' || !url.startsWith('https://')) {
    return element('span', text, className);
  }
  const node = element('a', text, className);
  node.href = url;
  node.target = '_blank';
  node.rel = 'noopener noreferrer';
  return node;
}
function dateText(epoch) {
  return new Date(epoch * 1000).toLocaleString('de-DE', {day:'numeric', month:'long',
    hour:'2-digit', minute:'2-digit'}) + ' Uhr';
}
function clockText(epoch) {
  return new Date(epoch * 1000).toLocaleTimeString('de-DE', {hour:'2-digit', minute:'2-digit'}) + ' Uhr';
}
function relative(epoch) {
  if (epoch === null || epoch === undefined) return '';
  const minutes = Math.max(0, Math.floor((Date.now() / 1000 - epoch) / 60));
  if (minutes < 1) return 'gerade eben';
  if (minutes < 60) return `vor ${minutes} ${minutes === 1 ? 'Minute' : 'Minuten'}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `vor ${hours} ${hours === 1 ? 'Stunde' : 'Stunden'}`;
  const days = Math.floor(hours / 24);
  return `vor ${days} ${days === 1 ? 'Tag' : 'Tagen'}`;
}
function rowView(row, needed) {
  const outer = element('div', undefined, 'row');
  outer.append(element('div', row.project, 'project'));
  const middle = element('div', undefined, 'middle');
  const title = element('div');
  if (row.id) {
    const open = element('a', row.title, 'title open');  // ein Link bricht um, ein Knopf nicht
    open.href = '#';
    open.addEventListener('click', event => event.preventDefault());
    title.append(open);
    outer.classList.add('clickable');
    outer.addEventListener('click', event => {
      const other = event.target.closest('a:not(.open)');
      if (!other && !window.getSelection().toString()) follow(row.id);
    });
  } else {
    title.append(link(row.title, row.url, 'title'));
  }
  if (row.number !== null) title.append(element('span', `#${row.number}`, 'number'));
  if (row.id) title.append(element('span', `→ ${row.goes}`, 'goes'));
  middle.append(title);
  const summary = element('div', undefined, 'summary');
  if (needed) {
    summary.append(element('span', row.kind, row.kind === 'Vorfall' ? 'badge bad' : 'badge'));
    if (row.urgent) summary.append(element('span', 'Dringend', 'badge'));
    summary.append(element('span', row.reason));
    summary.append(element('span', row.action, 'action'));
  } else if (row.step === undefined) {
    if (row.kind) summary.append(element('span', row.kind, 'badge'));
    if (row.urgent) summary.append(element('span', 'Dringend', 'badge'));
    if (row.reason) summary.append(element('span', row.reason));
    if (row.action) summary.append(element('span', row.action, 'action'));
  } else {
    const progress = element('div', undefined, 'progress');
    for (let i = 0; i < 4; i++) progress.append(element('span', undefined, i <= row.step ? 'filled' : ''));
    summary.append(progress, element('span', row.step_name, 'step'));
    if (row.reason) summary.append(element('span', row.reason, 'action'));
    if (row.worker) summary.append(element('span', row.worker, 'details'));
    if (row.details.length) summary.append(element('span', row.details.join(' · '), 'details'));
  }
  middle.append(summary);
  const links = element('div', undefined, 'links');
  if (row.sessions.length) {
    links.append(element('div', 'Sitzung: ' + row.sessions.map(n => n || 'ohne Namen').join(', ')));
  }
  if (row.number !== null && row.url) links.append(link(`Issue #${row.number}`, row.url));
  if (row.pr) links.append(link(`PR #${row.pr.number}`, row.pr.url));
  middle.append(links);
  outer.append(middle);
  const activity = element('div', undefined, 'activity');
  if (row.moved !== null) {
    activity.dataset.moved = row.moved;
    activity.textContent = 'Letzte Aktivität ' + relative(row.moved);
  }
  outer.append(activity);
  return outer;
}
async function follow(id) {
  said.hidden = false;
  said.textContent = 'Wird geöffnet …';
  try {
    const response = await fetch('/api/oeffnen', {method:'POST', cache:'no-store',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})});
    if (response.status === 404) {
      said.textContent = 'Die Zeile ist nicht mehr aktuell. Bitte noch einmal klicken.';
      load();
      return;
    }
    if (!response.ok) throw new Error('HTTP');
    said.textContent = (await response.json()).message;
  } catch (_) {
    said.textContent = 'Der Klick kam nicht an. Die Sitzung steht in der Zeile.';
  }
}
function updateTimes() {
  document.querySelectorAll('[data-moved]').forEach(node => {
    node.textContent = 'Letzte Aktivität ' + relative(Number(node.dataset.moved));
  });
}
function render(data) {
  const serialized = JSON.stringify({headline:data.headline, count:data.count, notes:data.notes,
                                     loading:data.loading, groups:data.groups});
  if (serialized !== previous) {
    previous = serialized;
    headline.textContent = data.headline;
    notes.replaceChildren();
    data.notes.forEach(note => notes.append(element('div', note, 'note')));
    groups.replaceChildren();
    data.groups.forEach(group => {
      const section = element('section');
      section.append(element('h2', `${group.title} (${group.rows.length})`));
      const card = element('div', undefined, 'card');
      group.rows.forEach(row => card.append(rowView(row, group.key === 'gebraucht')));
      section.append(card);
      groups.append(section);
    });
  }
  stand.textContent = 'Stand ' + dateText(data.stand);
  lastStand = data.stand;
  document.title = data.count ? `(${data.count}) Lagebild` : 'Lagebild';
  document.body.classList.remove('gone');
  gone.hidden = true;
  updateTimes();
}
function schedule(delay = interval) {
  clearTimeout(timer);
  nextAt = Date.now() + delay;
  timer = setTimeout(load, delay);
}
async function load() {
  if (pending) return;
  pending = true;
  const controller = new AbortController();
  const limit = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch('/api/lage', {signal: controller.signal, cache: 'no-store'});
    if (!response.ok) throw new Error('HTTP');
    const data = await response.json();
    failures = 0;
    interval = Math.max(1000, Number(data.abfrage_s || 5) * 1000);
    render(data);
  } catch (_) {
    failures++;
    if (failures >= 2) {
      document.body.classList.add('gone');
      gone.hidden = false;
      gone.textContent = 'Das Lagebild läuft nicht mehr, ' +
        (lastStand === null ? '' : 'Stand von ' + clockText(lastStand) + '. ') +
        "Neu öffnen mit 'fabrik lagebild'.";
      document.title = 'Lagebild';
    }
  } finally {
    clearTimeout(limit);
    pending = false;
    schedule();
  }
}
function checkNow() {
  if (!pending && (document.visibilityState === 'visible' || navigator.onLine) &&
      Date.now() > nextAt - interval / 2) load();
}
document.addEventListener('visibilitychange', checkNow);
window.addEventListener('focus', checkNow);
window.addEventListener('online', checkNow);
refresh.addEventListener('click', async () => {
  try {
    await fetch('/api/aktualisieren', {method:'POST', cache:'no-store'});
    setTimeout(load, 1000);
    setTimeout(load, 4000);
  } catch (_) { load(); }
});
load();
