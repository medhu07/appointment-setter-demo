const messages = document.getElementById('messages');
const choices = document.getElementById('choices');
const events = document.getElementById('events');
const services = document.getElementById('services');
const form = document.getElementById('message-form');
const input = document.getElementById('message-input');
const dateForm = document.getElementById('date-form');
const dateInput = document.getElementById('date-input');
const calendarActions = document.getElementById('calendar-actions');
let busy = false;
let mode = 'sample';

function bubble(text, kind) {
  const item = document.createElement('div');
  item.className = `message ${kind}`;
  item.textContent = text;
  if (kind !== 'system') {
    const time = document.createElement('span');
    time.className = 'stamp';
    time.textContent = new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
    item.appendChild(time);
  }
  messages.appendChild(item);
  messages.scrollTop = messages.scrollHeight;
}

function formatDate(value, timezone) {
  return new Intl.DateTimeFormat('en', {timeZone: timezone, day: 'numeric', month: 'short'}).format(new Date(value));
}
function formatTime(value, timezone) {
  return new Intl.DateTimeFormat('en', {timeZone: timezone, hour: 'numeric', minute: '2-digit'}).format(new Date(value));
}
function render(data) {
  mode = data.mode;
  document.getElementById('business-name').textContent = data.business;
  document.getElementById('timezone').textContent = data.timezone;
  document.getElementById('calendar-title').textContent = data.mode === 'google' ? 'Test Google Calendar' : 'Sample calendar';
  document.getElementById('mode-notice').textContent = document.body.dataset.hosted === 'true'
    ? 'Public demo: use invented names and emails. Your sample data is temporary; no Google Calendar or WhatsApp messages are sent.'
    : data.mode === 'google'
    ? 'This preview uses the test Google Calendar. It sends no WhatsApp messages; confirmed bookings create test calendar events.'
    : 'Sample data only. This preview sends no WhatsApp messages and makes no Google Calendar changes.';
  const clinicStatus = document.getElementById('clinic-status');
  clinicStatus.textContent = data.paused ? 'Bookings are OFF' : 'Bookings are ON';
  clinicStatus.classList.toggle('off', data.paused);
  const clinicToggle = document.getElementById('clinic-toggle');
  clinicToggle.textContent = data.paused ? 'Turn bookings on' : 'Turn bookings off';
  clinicToggle.disabled = false;
  clinicToggle.dataset.paused = String(data.paused);
  choices.replaceChildren();
  for (const choice of data.choices) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = choice.label;
    button.addEventListener('click', () => send(choice.value, choice.label));
    choices.appendChild(button);
  }
  services.replaceChildren();
  for (const service of data.services) {
    const row = document.createElement('div'); row.className = 'service';
    const name = document.createElement('span'); name.textContent = service.name;
    const duration = document.createElement('small'); duration.textContent = `${service.duration_minutes} min`;
    row.append(name, duration); services.appendChild(row);
  }
  events.replaceChildren();
  if (!data.events.length) {
    const empty = document.createElement('div'); empty.className = 'empty'; empty.textContent = 'No upcoming sample events.'; events.appendChild(empty);
  }
  for (const event of data.events.slice(0, 6)) {
    const date = new Date(event.start);
    const row = document.createElement('div'); row.className = 'event';
    const day = document.createElement('div'); day.className = 'event-date';
    const number = document.createElement('strong'); number.textContent = new Intl.DateTimeFormat('en', {timeZone: data.timezone, day: 'numeric'}).format(date);
    const month = document.createElement('small'); month.textContent = new Intl.DateTimeFormat('en', {timeZone: data.timezone, month: 'short'}).format(date);
    day.append(number, month);
    const info = document.createElement('div'); info.className = 'event-info';
    const title = document.createElement('strong'); title.textContent = event.title;
    const time = document.createElement('small'); time.textContent = `${formatTime(event.start, data.timezone)} – ${formatTime(event.end, data.timezone)}`;
    info.append(title, time); row.append(day, info); events.appendChild(row);
  }
  form.hidden = !['name', 'email'].includes(data.step);
  input.type = data.step === 'email' ? 'email' : 'text';
  input.maxLength = data.step === 'email' ? 254 : 80;
  input.autocomplete = data.step === 'email' ? 'email' : 'name';
  input.placeholder = data.step === 'email' ? 'Your email address' : 'Your name for the appointment';
  input.setAttribute('aria-label', data.step === 'email' ? 'Your email address' : 'Your name for the appointment');
  dateForm.hidden = data.step !== 'date';
  dateInput.min = data.date_min;
  dateInput.max = data.date_max;
  if (data.step === 'date') dateInput.value = data.choices[0]?.value || data.date_min;
  calendarActions.hidden = !data.calendar_actions;
  if (data.calendar_actions) {
    document.getElementById('google-calendar-link').href = data.calendar_actions.google_url;
    document.getElementById('ics-link').href = data.calendar_actions.ics_url;
  }
}

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

async function send(value, display = value) {
  if (busy || !String(value).trim()) return;
  busy = true;
  document.querySelectorAll('.choices button, .composer button, .composer input').forEach(control => { control.disabled = true; });
  bubble(display, 'customer');
  try {
    const data = await request('/api/message', {body:String(value)});
    bubble(data.reply, 'assistant'); render(data);
  } catch (error) { bubble(`The demo could not process that message. ${error.message}`, 'system'); }
  finally {
    busy = false;
    document.querySelectorAll('.choices button, .composer button, .composer input').forEach(control => { control.disabled = false; });
    input.value = '';
    if (!form.hidden) input.focus();
  }
}

form.addEventListener('submit', event => { event.preventDefault(); send(input.value.trim()); });
dateForm.addEventListener('submit', event => { event.preventDefault(); if (dateInput.value) send(dateInput.value, formatDate(`${dateInput.value}T12:00:00`, 'UTC')); });
document.getElementById('clinic-toggle').addEventListener('click', async event => {
  if (busy) return;
  const button = event.currentTarget;
  const paused = button.dataset.paused !== 'true';
  button.disabled = true;
  try {
    const data = await request('/api/clinic-status', {paused});
    render(data);
    bubble(paused ? 'Booking chat turned off. Customers will see a closed message until you turn it on.' : 'Booking chat turned on.', 'system');
  } catch (error) { bubble(`Could not change booking status: ${error.message}`, 'system'); }
  finally { button.disabled = false; }
});
document.getElementById('reset-button').addEventListener('click', async () => {
  const question = mode === 'google' ? 'Remove demo bookings from the test Google Calendar and start again?' : 'Clear the sample bookings and start again?';
  if (busy || !confirm(question)) return;
  try { const data = await request('/api/reset', {}); messages.replaceChildren(); bubble(data.mode === 'google' ? 'Demo bookings were removed from the test Google Calendar.' : 'Sample bookings cleared. No Google Calendar or WhatsApp data was changed.', 'system'); bubble(data.reply, 'assistant'); render(data); }
  catch (error) { bubble(`Reset failed: ${error.message}`, 'system'); }
});

document.getElementById('client-form').addEventListener('submit', async event => {
  event.preventDefault(); const clientForm = event.currentTarget; const button = clientForm.querySelector('button'); const result = document.getElementById('client-result');
  button.disabled = true; result.textContent = 'Saving…';
  try {
    const fields = Object.fromEntries(new FormData(clientForm));
    await request('/api/clients', fields);
    result.textContent = 'Client saved to the local database.';
    clientForm.reset();
  } catch (error) { result.textContent = `Could not save client: ${error.message}`; }
  finally { button.disabled = false; }
});

request('/api/state').then(data => { bubble('Tap Start a booking to try the customer conversation.', 'system'); render(data); }).catch(error => bubble(`Could not load demo: ${error.message}`, 'system'));
