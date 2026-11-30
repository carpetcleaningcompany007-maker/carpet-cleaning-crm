(function () {
  const form = document.getElementById('receipt-form');
  if (!form) return;
  const category = document.getElementById('receipt-category');
  const supplier = document.getElementById('receipt-supplier');
  const options = document.getElementById('receipt-supplier-suggestions');
  const frequent = document.getElementById('receipt-supplier-frequent');
  const buttons = document.getElementById('receipt-supplier-buttons');
  const usual = document.getElementById('receipt-usual');
  const warning = document.getElementById('receipt-duplicate');
  const checkbox = warning.querySelector('input');
  const link = document.getElementById('receipt-duplicate-link');
  const receiptFile = document.getElementById('receipt-photo');
  const receiptFilename = document.getElementById('receipt-filename');
  const exportButton = document.getElementById('receipt-export-button');
  if (exportButton && exportButton.hasAttribute('data-filtered-count')) {
    exportButton.addEventListener('click', function (event) {
      const count = exportButton.dataset.filteredCount;
      const message = 'Filters are active. This download contains only the ' + count + ' receipt' + (count === '1' ? '' : 's') + ' currently shown, with their spreadsheet entries and files.\n\nDownload only these?';
      if (!window.confirm(message)) event.preventDefault();
    });
  }
  receiptFile.addEventListener('change', function () {
    receiptFilename.textContent = receiptFile.files.length ? receiptFile.files[0].name : 'Photo or PDF · up to 10 MB';
  });
  let requestNumber = 0, usualNumber = 0, duplicateNumber = 0, timer;
  let categoryChanged = false, descriptionChanged = false;
  const description = document.getElementById('receipt-description');
  const otherDescription = document.getElementById('receipt-description-other');
  description.addEventListener('change', function () {
    descriptionChanged = true;
    ++usualNumber;
    const isOther = description.value === '__other__';
    otherDescription.hidden = !isOther;
    otherDescription.required = isOther;
    const suggestedCategory = description.selectedOptions[0].dataset.category;
    if (!categoryChanged && suggestedCategory) {
      category.value = suggestedCategory;
      usual.textContent = '';
      loadSuppliers();
    }
    if (isOther) otherDescription.focus();
  });

  async function loadSuppliers() {
    const n = ++requestNumber;
    options.replaceChildren(); buttons.replaceChildren(); frequent.hidden = true;
    try {
      const url = new URL(category.dataset.suppliersUrl, location.origin);
      url.searchParams.set('category', category.value);
      const response = await fetch(url, {credentials: 'same-origin'});
      const names = await response.json();
      if (!response.ok || n !== requestNumber || !Array.isArray(names)) return;
      names.forEach(function (name) {
        const option = document.createElement('option'); option.value = name; options.appendChild(option);
      });
      names.slice(0, 5).forEach(function (name) {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = name; buttons.appendChild(button);
      });
      frequent.hidden = names.length === 0;
    } catch (_) {}
  }
  async function findUsual() {
    const name = supplier.value.trim(), n = ++usualNumber;
    usual.textContent = '';
    if (!name) return;
    try {
      const url = new URL(form.dataset.usualUrl, location.origin); url.searchParams.set('supplier', name);
      const response = await fetch(url, {credentials: 'same-origin'}); const result = await response.json();
      if (!response.ok || n !== usualNumber || supplier.value.trim() !== name || !result.category) return;
      const matchingDescription = Array.from(description.options).find(option => option.dataset.category === result.category);
      if (!categoryChanged && !descriptionChanged && matchingDescription) {
        category.value = result.category;
        description.value = matchingDescription.value;
        otherDescription.hidden = true;
        otherDescription.required = false;
        usual.textContent = 'Usual category selected: ' + result.label + '. You can change it.';
        loadSuppliers();
      } else {
        usual.textContent = 'Usual category for this supplier: ' + result.label + '.';
      }
    } catch (_) {}
  }
  async function checkDuplicate() {
    const n = ++duplicateNumber;
    const url = new URL(form.dataset.duplicateUrl, location.origin);
    ['supplier', 'expense_date', 'amount'].forEach(function (name) { url.searchParams.set(name, form.elements[name].value); });
    try {
      const response = await fetch(url, {credentials: 'same-origin'}); const data = await response.json();
      if (!response.ok || n !== duplicateNumber) return;
      warning.hidden = !data.duplicate; checkbox.required = !!data.duplicate;
      if (!data.duplicate) checkbox.checked = false;
      link.hidden = !data.receipt_url; if (data.receipt_url) link.href = data.receipt_url;
    } catch (_) {}
  }
  function queueCheck() { clearTimeout(timer); ++duplicateNumber; checkbox.checked = false; timer = setTimeout(checkDuplicate, 350); }
  category.addEventListener('change', function () { categoryChanged = true; loadSuppliers(); findUsual(); });
  supplier.addEventListener('change', findUsual);
  supplier.addEventListener('blur', findUsual);
  buttons.addEventListener('click', function (event) {
    if (event.target.tagName === 'BUTTON') { supplier.value = event.target.textContent; findUsual(); queueCheck(); }
  });
  ['supplier', 'expense_date', 'amount'].forEach(function (name) { form.elements[name].addEventListener('input', queueCheck); form.elements[name].addEventListener('change', queueCheck); });
})();
