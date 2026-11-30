(function () {
  const menus = Array.from(document.querySelectorAll('.workspace-nav'));
  const toggles = Array.from(document.querySelectorAll('.nav-reorder-toggle'));
  if (!menus.length || !toggles.length) return;
  const statuses = document.querySelectorAll('.nav-reorder-status');
  let saved = orderOf(menus[0]), saving = false, drag = null;
  function orderOf(menu) { return Array.from(menu.children).map(item => item.dataset.endpoint); }
  function announce(message) { statuses.forEach(element => { element.textContent = message; }); }
  function applyOrder(order) {
    menus.forEach(menu => {
      order.forEach(key => {
        const item = Array.from(menu.children).find(element => element.dataset.endpoint === key);
        if (item) menu.appendChild(item);
      });
      const items = Array.from(menu.children);
      items.forEach((item, index) => {
        item.querySelector('[data-move="up"]').disabled = index === 0;
        item.querySelector('[data-move="down"]').disabled = index === items.length - 1;
      });
    });
  }
  function setEditing(on) {
    menus.forEach(menu => menu.classList.toggle('is-reordering', on));
    toggles.forEach(button => { button.textContent = on ? 'Done' : 'Rearrange menu'; button.setAttribute('aria-pressed', String(on)); });
    announce(on ? 'Drag the handles or use the arrows to change the order.' : '');
  }
  async function save(order) {
    if (saving || order.join('|') === saved.join('|')) return;
    saving = true; toggles.forEach(button => { button.disabled = true; }); announce('Saving menu order…');
    try {
      const params = new URLSearchParams({csrf: menus[0].dataset.csrf, order: JSON.stringify(order)});
      const response = await fetch(menus[0].dataset.orderUrl, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/x-www-form-urlencoded'}, body:params});
      if (!response.ok) throw new Error('Save failed');
      saved = order.slice(); applyOrder(saved); announce('Menu order saved.');
    } catch (_) {
      applyOrder(saved); announce('Could not save the menu order. Please try again.');
    } finally {
      saving = false; toggles.forEach(button => { button.disabled = false; });
    }
  }
  toggles.forEach(button => button.addEventListener('click', function () {
    if (!saving) setEditing(!menus[0].classList.contains('is-reordering'));
  }));
  menus.forEach(menu => {
    menu.addEventListener('click', function (event) {
      const button = event.target.closest('[data-move]');
      if (!button || saving || !menu.classList.contains('is-reordering')) return;
      const item = button.closest('.workspace-nav-item');
      const sibling = button.dataset.move === 'up' ? item.previousElementSibling : item.nextElementSibling;
      if (!sibling) return;
      if (button.dataset.move === 'up') menu.insertBefore(item, sibling);
      else menu.insertBefore(sibling, item);
      const order = orderOf(menu); applyOrder(order); save(order);
      const activeMenu = button.closest('.workspace-nav'); if (activeMenu) button.focus();
    });
    menu.addEventListener('pointerdown', function (event) {
      const handle = event.target.closest('.nav-drag-handle');
      if (!handle || saving || !menu.classList.contains('is-reordering') || event.button !== 0) return;
      event.preventDefault();
      drag = {menu:menu, item:handle.closest('.workspace-nav-item'), handle:handle, pointer:event.pointerId, moved:false};
      menu.setPointerCapture(event.pointerId);
      drag.item.classList.add('is-dragging');
    });
    menu.addEventListener('pointermove', function (event) {
      if (!drag || drag.pointer !== event.pointerId || drag.menu !== menu) return;
      const target = document.elementFromPoint(event.clientX, event.clientY);
      const item = target && target.closest('.workspace-nav-item');
      if (!item || item === drag.item || item.parentElement !== menu) return;
      const rect = item.getBoundingClientRect();
      menu.insertBefore(drag.item, event.clientY < rect.top + rect.height / 2 ? item : item.nextSibling);
      drag.moved = true;
    });
    function finish(event) {
      if (!drag || drag.pointer !== event.pointerId || drag.menu !== menu) return;
      const item = drag.item, moved = drag.moved;
      item.classList.remove('is-dragging'); drag = null;
      if (moved && event.type !== 'pointercancel') { const order = orderOf(menu); applyOrder(order); save(order); }
      else applyOrder(saved);
    }
    menu.addEventListener('pointerup', finish);
    menu.addEventListener('pointercancel', finish);
  });
  applyOrder(saved);
})();
