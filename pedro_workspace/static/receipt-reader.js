(function () {
  function suggestions(text) {
    const lines = text.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    const result = {};
    const name = lines.slice(0, 4).find(x => /^[A-Za-z][A-Za-z &'.,-]{2,35}$/.test(x) && !/receipt|tax invoice|welcome|thank you|fuel|invoice/i.test(x));
    if (name) result.supplier = name;
    for (const line of lines) {
      const m = line.match(/\b(\d{1,2})[\/-](\d{1,2})[\/-](\d{4})\b/);
      const iso = line.match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
      let year, month, day;
      if (m) { day = +m[1]; month = +m[2]; year = +m[3]; }
      else if (iso) { year = +iso[1]; month = +iso[2]; day = +iso[3]; }
      if (year && year >= 2000 && year <= 2100) {
        const d = new Date(Date.UTC(year, month - 1, day));
        if (d.getUTCFullYear() === year && d.getUTCMonth() === month - 1 && d.getUTCDate() === day) {
          result.expense_date = [year, String(month).padStart(2,'0'), String(day).padStart(2,'0')].join('-'); break;
        }
      }
    }
    const total = lines.find(line => /\b(?:grand\s+total|total\s+due|amount\s+due|total)\b/i.test(line) && !/\b(?:subtotal|sub\s+total|vat|tax|savings)\b/i.test(line) && /\d+[.,]\d{2}/.test(line));
    if (total) {
      const amounts = total.match(/\d{1,7}[.,]\d{2}\b/g);
      if (amounts) result.amount = amounts[amounts.length - 1].replace(',', '.');
    }
    return result;
  }
  if (typeof module !== 'undefined') module.exports = suggestions;
  if (typeof document === 'undefined') return;
  const reader = document.getElementById('receipt-reader');
  if (!reader) return;
  const file = document.getElementById('receipt-photo'), button = document.getElementById('receipt-read');
  const status = document.getElementById('receipt-read-status'), results = document.getElementById('receipt-read-results');
  const form = document.getElementById('receipt-form');
  let generation = 0;
  function loadLibrary() {
    if (window.Tesseract) return Promise.resolve();
    return new Promise(function (resolve, reject) {
      const script = document.createElement('script'); script.src = reader.dataset.library;
      script.onload = resolve; script.onerror = reject; document.head.appendChild(script);
    });
  }
  file.addEventListener('change', function () { generation++; results.replaceChildren(); status.textContent = ''; });
  button.addEventListener('click', async function () {
    const photo = file.files[0];
    if (!photo) { status.textContent = 'Choose a receipt photo first.'; return; }
    if (photo.type === 'application/pdf' || /\.pdf$/i.test(photo.name)) { status.textContent = 'Photo reading works with images. Please enter PDF details manually.'; return; }
    const current = ++generation;
    button.disabled = true; results.replaceChildren(); status.textContent = 'Reading your photo. This can take a little while the first time…';
    let worker;
    try {
      await loadLibrary();
      worker = await Tesseract.createWorker('eng', 1, {workerPath: reader.dataset.worker, corePath: reader.dataset.core, langPath: reader.dataset.lang, workerBlobURL: false, cacheMethod: 'none'});
      const scan = await worker.recognize(photo);
      if (current !== generation) return;
      const found = suggestions(scan.data.text);
      const labels = {supplier:'Supplier', expense_date:'Date', amount:'Amount'};
      if (!Object.keys(found).length) { status.textContent = 'We could not confidently read the details. Please enter them manually.'; return; }
      status.textContent = 'Possible details found. Check each one before using it:';
      Object.keys(labels).forEach(function (key) {
        if (!found[key]) return;
        const row = document.createElement('div'); row.className = 'receipt-result';
        const label = document.createElement('span'); label.textContent = labels[key] + ': ' + (key === 'amount' ? '£' : '') + found[key];
        const use = document.createElement('button'); use.type = 'button'; use.className = 'receipt-secondary'; use.textContent = 'Use';
        use.addEventListener('click', function () {
          form.elements[key].value = found[key]; form.elements[key].dispatchEvent(new Event('change', {bubbles:true})); use.textContent = 'Added';
        });
        row.append(label, use); results.appendChild(row);
      });
    } catch (_) {
      if (current === generation) status.textContent = 'We could not read this photo on this device. Please enter the details manually.';
    } finally { if (worker) await worker.terminate(); button.disabled = false; }
  });
})();
