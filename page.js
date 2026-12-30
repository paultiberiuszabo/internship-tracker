// The page works in three parts: lists of roles (For you, All roles), the filters, and My applications.
const $ = id => document.getElementById(id);
const NEW_DAYS = 3;

// Tell the Pi about a decision. The token proves that the request comes from this page.
async function save(id, state) {
  const answer = await fetch('/state', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Token': document.body.dataset.x },
    body: JSON.stringify({ id, state }),
  });
  if (!answer.ok) throw new Error('not saved');
}
const notSaved = () => alert('Not saved. Reload the page and try again.');

// ---------- the order of the roles ----------
const closes = role => role.dataset.closes || '9'; // no date sorts after every date
const byFit = (a, b) => b.dataset.score - a.dataset.score || closes(a).localeCompare(closes(b)) || a.dataset.firm.localeCompare(b.dataset.firm);
const ORDERS = {
  fit: byFit,
  closes: (a, b) => closes(a).localeCompare(closes(b)) || byFit(a, b),
  new: (a, b) => a.dataset.age - b.dataset.age || byFit(a, b),
  wide: byFit,
};

// ---------- the filters of "All roles" ----------
const FILTERS = ['q', 'when', 'where', 'area', 'kind', 'order', 'long'];
const hasFilters = Boolean($('q'));

function matches(role) {
  const { text, when, place, area, kind, long, age, wide } = role.dataset;
  const order = $('order').value;
  if (!text.includes($('q').value.trim().toLowerCase())) return false;
  if ($('when').value && !when.split(' ').includes($('when').value)) return false;
  if ($('where').value && !$('where').value.split('|').some(name => place.includes(name))) return false;
  if ($('area').value && area !== $('area').value) return false;
  if ($('kind').value && kind !== $('kind').value) return false;
  if (order === 'new' && +age > NEW_DAYS) return false;
  if (order === 'wide' && wide !== '1') return false;
  // whoever searches for a name or asks for events wants to see all of them
  return long === '0' || $('long').checked || $('q').value.trim() || $('area').value === 'Events';
}

// ---------- one list ----------
const lists = [...document.querySelectorAll('.list')].map(box => {
  const step = +box.dataset.shown;
  const list = { box, step, limit: step, roles: [...box.children], empty: box.nextElementSibling, more: box.nextElementSibling.nextElementSibling };
  list.more.addEventListener('click', () => { list.limit += step; draw(list); });
  return list;
});

function draw(list) {
  const found = hasFilters ? list.roles.filter(matches).sort(ORDERS[$('order').value]) : list.roles;
  list.box.replaceChildren(...found.slice(0, list.limit));
  list.empty.hidden = found.length > 0;
  list.more.hidden = found.length <= list.limit;
  if (hasFilters) $('n').textContent = `${found.length} of ${list.roles.length} roles`;
}

// ---------- Save, Skip and Undo ----------
const DONE = { saved: 'saved under My applications', applied: 'marked as applied', no: 'skipped' };
let last, timer;

for (const list of lists) {
  list.box.addEventListener('click', async event => {
    const button = event.target.closest('button');
    if (!button) return;
    const role = button.closest('.j');
    button.disabled = true;
    try {
      await save(role.dataset.id, button.dataset.s);
      last = { list, role, index: list.roles.indexOf(role) };
      list.roles.splice(last.index, 1);
      draw(list);
      $('um').textContent = `${role.dataset.firm}: ${DONE[button.dataset.s]}`;
      $('u').hidden = false;
      clearTimeout(timer);
      timer = setTimeout(() => { $('u').hidden = true; }, 8000);
    } catch { notSaved(); }
    button.disabled = false;
  });
}

$('ub').addEventListener('click', async () => {
  try {
    await save(last.role.dataset.id, '');
    last.list.roles.splice(last.index, 0, last.role);
    $('u').hidden = true;
    draw(last.list);
  } catch { notSaved(); }
});

if (hasFilters) {
  // a link such as ?tab=all&when=term opens the page with that filter already set
  const wanted = new URLSearchParams(location.search);
  for (const id of ['q', 'when', 'where', 'area', 'kind']) if (wanted.get(id)) $(id).value = wanted.get(id);
  for (const id of FILTERS) $(id).addEventListener('input', () => { lists[0].limit = lists[0].step; draw(lists[0]); });
}
lists.forEach(draw);

// ---------- My applications ----------
document.querySelectorAll('.move select').forEach(menu => menu.addEventListener('change', async () => {
  try {
    await save(menu.closest('.card').dataset.id, menu.value);
    location.reload();
  } catch { menu.value = menu.dataset.was; notSaved(); }
}));
