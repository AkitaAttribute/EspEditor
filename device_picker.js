/* Reusable COM-port chooser. Passive enumeration never resets devices.
   "Detect ESP" performs an explicit ROM probe and can restart running firmware. */
window.ESPDevicePicker = {
  create(port, board, status) {
    let last = [];
    function note(text) { status.textContent = text; }
    function csrf() {
      const value = document.cookie.split('; ').find(x => x.startsWith('csrftoken='));
      return value ? value.split('=')[1] : '';
    }
    async function json(url, body) {
      const options = body === undefined ? {} : {
        method: 'POST', headers: {'Content-Type':'application/json', 'X-CSRFToken':csrf()},
        body: JSON.stringify(body)
      };
      const response = await fetch(url, options);
      const data = await response.json();
      if (!response.ok) throw Error(data.error || response.statusText);
      return data;
    }
    async function profiles() {
      const data = await json('/api/devices/profiles/');
      board.replaceChildren();
      const auto = document.createElement('option');
      auto.value = 'auto';
      auto.textContent = 'Auto (remembered device or generic ESP32-S3)';
      board.append(auto);
      for (const item of data.profiles) {
        const option = document.createElement('option');
        option.value = item.id;
        option.textContent = item.name;
        board.append(option);
      }
      board.value = 'auto';
    }
    function refreshState() {
      const selected = last.find(p => p.device === port.value);
      if (!selected) { note('No device selected. Use Detect ESP for generic COM ports.'); return; }
      if (selected.confirmed) {
        note(selected.device + ': ' + selected.chip + ' / ' + selected.mac +
          (selected.profile ? ' / remembered: ' + board.options[Array.from(board.options).findIndex(x => x.value === selected.profile)].textContent :
          ' / exact board model unknown; choose a profile and Remember board.'));
      } else {
        note(selected.device + ': ' + selected.description + ' (' + selected.confidence +
          ' ESP candidate). Detect ESP to verify chip and MAC.');
      }
    }
    function show(ports, active) {
      const previous = port.value;
      last = ports;
      port.replaceChildren();
      const placeholder = document.createElement('option');
      placeholder.value = '';
      placeholder.textContent = 'Choose serial port';
      port.append(placeholder);
      for (const item of ports) {
        const option = document.createElement('option');
        option.value = item.device;
        const suffix = item.confirmed
          ? ' [ESP confirmed' + (item.profile ? ', board remembered' : '') + ']'
          : item.esp_candidate ? ' [ESP candidate]' : '';
        option.textContent = item.device + ' — ' + (item.chip || item.description) + suffix;
        port.append(option);
      }
      if (active) {
        const confirmed = ports.filter(p => p.confirmed && p.chip === 'ESP32-S3');
        if (confirmed.length === 1) port.value = confirmed[0].device;
        else if (confirmed.some(p => p.device === previous)) port.value = previous;
        else if (confirmed.length === 0) port.value = '';
        else {
          const saved = confirmed.filter(p => p.profile);
          port.value = saved.length === 1 ? saved[0].device : '';
        }
      } else if (ports.some(p => p.device === previous)) {
        port.value = previous;
      } else {
        const likely = ports.filter(p => p.confidence === 'likely');
        const candidates = ports.filter(p => p.esp_candidate);
        port.value = likely.length === 1 ? likely[0].device :
                     candidates.length === 1 ? candidates[0].device : '';
      }
      // Never infer a model from USB VID/PID or flash size.
      board.value = 'auto';
      refreshState();
      port.dispatchEvent(new Event('change'));
    }
    const api = {
      async init() { await profiles(); await api.refresh(); },
      async refresh() { show((await json('/api/ports/')).ports, false); },
      async detect() {
        note('Probing serial ports (running firmware may restart)…');
        show((await json('/api/devices/detect/', {})).ports, true);
        return last.filter(p => p.confirmed);
      },
      async remember() {
        if (!port.value) throw Error('Choose an ESP port first.');
        if (board.value === 'auto' || board.value === 'esp32s3-generic') {
          throw Error('Select the exact Waveshare board before remembering it.');
        }
        const found = await json('/api/devices/remember/', {port:port.value, profile:board.value});
        note('Confirmed ' + found.mac + ' as ' + board.selectedOptions[0].textContent +
             '. Future detection will recognize it on any COM port.');
        const item = last.find(p => p.device === found.device);
        if (item) { item.mac = found.mac; item.confirmed = true; item.profile = found.profile; item.chip = 'ESP32-S3'; }
        return found;
      },
      update: refreshState,
      get selected() { return last.find(p => p.device === port.value) || null; }
    };
    port.addEventListener('change', refreshState);
    return api;
  }
};
