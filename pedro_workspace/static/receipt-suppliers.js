(function () {
  const category = document.getElementById('receipt-category');
  const options = document.getElementById('receipt-supplier-suggestions');
  const supplier = document.getElementById('receipt-supplier');
  const frequent = document.getElementById('receipt-supplier-frequent');
  const buttons = document.getElementById('receipt-supplier-buttons');
  if (!category || !options || !supplier || !frequent || !buttons) return;
  buttons.addEventListener('click', function (event) {
    if (event.target.tagName === 'BUTTON') supplier.value = event.target.textContent;
  });
  let requestNumber = 0;
  category.addEventListener('change', async function () {
    const currentRequest = ++requestNumber;
    options.replaceChildren();
    buttons.replaceChildren();
    frequent.hidden = true;
    try {
      const url = new URL(category.dataset.suppliersUrl, window.location.origin);
      url.searchParams.set('category', category.value);
      const response = await fetch(url, {credentials: 'same-origin'});
      if (!response.ok) return;
      const names = await response.json();
      if (currentRequest !== requestNumber || !Array.isArray(names)) return;
      for (const name of names) {
        const option = document.createElement('option');
        option.value = name;
        options.appendChild(option);
      }
      for (const name of names.slice(0, 5)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = name;
        buttons.appendChild(button);
      }
      frequent.hidden = names.length === 0;
    } catch (_) {
      // Typing a supplier remains available if suggestions cannot load.
    }
  });
})();
