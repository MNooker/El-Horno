(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const sections = $$('.view');
  const products = JSON.parse($('#product-data').textContent);
  const byId = new Map(products.map(product => [product.id, product]));
  const shopGrid = $('#shop-items');
  const shopCards = $$('.shop-card', shopGrid);
  const menuCards = $$('.menu-card');
  const categories = $$('[data-category]');
  const shopSearch = $('#shop-search');
  const shopCategory = $('#shop-category');
  const menuCategory = $('#menu-category');
  const shopPage = $('#shop-page');
  const prev = $('#shop-prev');
  const next = $('#shop-next');
  const productPeek = $('#product-peek');
  const productDialog = $('#product-dialog');
  const bag = $('#bag');
  const bagItems = $('#bag-items');
  const reviewOrder = $('#review-order');
  const placeOrder = $('#place-order');
  const productFeedback = $('#product-feedback');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const finePointer = matchMedia('(hover: hover) and (pointer: fine) and (min-width: 681px)');
  const medium = matchMedia('(max-width: 1050px)');
  const mobile = matchMedia('(max-width: 820px)');
  const money = new Intl.NumberFormat('es-MX', {style: 'currency', currency: 'MXN'});
  const normalized = value => value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim();
  const cents = product => Math.round(product.p * 100);
  let active;
  let page = 0;
  let peekTimer;
  let peekTrigger;
  let returnPoint;
  let currentProduct;
  let orderRequest = 0;
  let cart = readBag();

  function viewFromHash() {
    return sections.find(section => '#' + section.id === location.hash) || sections[0];
  }

  function showView({focus = false} = {}) {
    const view = viewFromHash();
    if (active === view) return;
    const first = !active;
    active = view;
    sections.forEach(section => { section.hidden = section !== view; });
    $$('.main-nav a').forEach(link => {
      if (link.hash === '#' + view.id) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    hidePeek();
    if (productDialog.open) productDialog.close();
    if (bag.open) bag.close();
    if (view.id === 'tienda') renderShop();
    if (view.id === 'contacto') loadContact();
    if (!first) window.scrollTo(0, 0);
    if (focus) $('h1', view).focus({preventScroll: true});
    if (first && view.id === 'inicio' && !reduceMotion.matches && window.gsap) {
      gsap.timeline({defaults: {ease: 'power3.out', clearProps: 'transform'}})
        .from('.hero-copy', {y: 11, duration: .5})
        .from('.hero-figure', {y: 18, duration: .65}, 0.075);
    }
  }

  function shopPageSize() {
    const columns = Number(getComputedStyle(shopGrid).getPropertyValue('--shop-columns'));
    return columns * (mobile.matches ? 2 : 1);
  }

  function renderShop() {
    const term = normalized(shopSearch.value);
    const category = shopCategory.value;
    const filtered = products.filter(product =>
      (!category || product.c === category) && normalized(product.n).includes(term)
    );
    const size = shopPageSize();
    const pages = Math.max(1, Math.ceil(filtered.length / size));
    page = Math.min(page, pages - 1);
    const visible = new Set(filtered.slice(page * size, (page + 1) * size).map(product => product.id));
    shopCards.forEach(card => { card.hidden = !visible.has(card.dataset.product); });
    $('#shop-empty').hidden = filtered.length > 0;
    shopPage.textContent = filtered.length ? (page + 1) + ' de ' + pages : '0 productos';
    prev.disabled = page === 0;
    next.disabled = page >= pages - 1;
  }

  function chooseCategory(category) {
    menuCategory.value = category;
    categories.forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.category === category));
    });
    hidePeek();
    menuCards.forEach(card => {
      card.hidden = byId.get(card.dataset.product).c !== category;
    });
  }

  function setFact(list, title, value) {
    if (!value || value === '—') return;
    const row = document.createElement('div');
    const term = document.createElement('dt');
    const definition = document.createElement('dd');
    term.textContent = title + ' ';
    definition.textContent = value;
    row.append(term, definition);
    list.append(row);
  }

  function renderProduct(target, product, titleId) {
    const container = $('[data-product-info]', target);
    container.replaceChildren();
    if (product.photo) {
      const photo = document.createElement('img');
      photo.className = 'food-photo';
      photo.alt = product.n;
      photo.width = 380;
      photo.height = 506;
      photo.src = product.photo;
      container.append(photo);
    } else if (titleId) {
      const placeholder = document.createElement('div');
      placeholder.className = 'food-placeholder';
      placeholder.textContent = 'Foto pendiente';
      container.append(placeholder);
    }

    const info = document.createElement('div');
    info.className = 'product-info';
    const title = document.createElement('h2');
    if (titleId) title.id = titleId;
    title.textContent = product.n;
    const description = document.createElement('p');
    description.textContent = product.d;
    const facts = document.createElement('dl');
    setFact(facts, 'Ingredientes:', product.i);
    setFact(facts, 'Alérgenos:', product.a);
    setFact(facts, 'Tamaño:', product.w);
    setFact(facts, 'Anticipación:', product.l ? product.l + ' h' : 'Del día');
    info.append(title);
    if (titleId) {
      const price = document.createElement('strong');
      price.className = 'product-price';
      price.textContent = money.format(cents(product) / 100);
      info.append(price);
    }
    info.append(description, facts);
    container.append(info);
  }

  function hidePeek() {
    clearTimeout(peekTimer);
    if (!peekTrigger) return;
    productPeek.hidePopover();
    delete peekTrigger.dataset.peeking;
    peekTrigger = null;
  }

  function positionPeek(trigger) {
    const gap = 8;
    const edge = 12;
    const anchor = trigger.getBoundingClientRect();
    const viewportWidth = document.documentElement.clientWidth;
    const viewportHeight = document.documentElement.clientHeight;
    const {width, height} = productPeek.getBoundingClientRect();
    const fitsRight = anchor.right + gap + width <= viewportWidth - edge;
    const fitsLeft = anchor.left - gap - width >= edge;
    const x = fitsRight ? anchor.right + gap : fitsLeft ? anchor.left - gap - width : anchor.left;
    const y = fitsRight || fitsLeft ? anchor.top + 8 : anchor.bottom + gap;
    productPeek.style.left = Math.max(edge, Math.min(x, viewportWidth - width - edge)) + 'px';
    productPeek.style.top = Math.max(edge, Math.min(y, viewportHeight - height - edge)) + 'px';
  }

  function queuePeek(trigger) {
    if (!finePointer.matches || !productPeek.showPopover || productDialog.open) return;
    clearTimeout(peekTimer);
    if (peekTrigger === trigger) return;
    peekTimer = setTimeout(() => {
      hidePeek();
      renderProduct(productPeek, byId.get(trigger.dataset.preview));
      productPeek.showPopover();
      peekTrigger = trigger;
      trigger.dataset.peeking = '';
      positionPeek(trigger);
    }, 190);
  }

  function queueHidePeek() {
    clearTimeout(peekTimer);
    peekTimer = setTimeout(hidePeek, 180);
  }

  function rememberReturn(trigger) {
    returnPoint = {trigger, x: window.scrollX, y: window.scrollY};
  }

  function restoreReturn() {
    if (productDialog.open || bag.open || !returnPoint) return;
    const {trigger, x, y} = returnPoint;
    returnPoint = null;
    if (!active?.contains(trigger)) return;
    trigger.focus({preventScroll: true});
    window.scrollTo(x, y);
  }

  function openProduct(trigger, pointerInitiated) {
    hidePeek();
    rememberReturn(trigger);
    currentProduct = byId.get(trigger.dataset.preview);
    renderProduct(productDialog, currentProduct, 'product-title');
    productFeedback.textContent = '';
    $('#product-bag').hidden = !cart.size;
    $('#product-add').disabled = (cart.get(currentProduct.id) || 0) >= 99;
    productDialog.toggleAttribute('data-entry', pointerInitiated);
    productDialog.showModal();
    $('[data-product-info]', productDialog).scrollTop = 0;
  }

  function readBag() {
    try {
      const saved = JSON.parse(sessionStorage.getItem('el-horno-bolsa-publica') || '{}');
      return new Map(Object.entries(saved).filter(([id, quantity]) =>
        byId.has(id) && Number.isInteger(quantity) && quantity > 0 && quantity <= 99
      ));
    } catch {
      return new Map();
    }
  }

  function changeQuantity(id, step) {
    const product = byId.get(id);
    const quantity = Math.min(99, (cart.get(id) || 0) + step);
    if (quantity > 0) cart.set(id, quantity);
    else cart.delete(id);
    try {
      sessionStorage.setItem('el-horno-bolsa-publica', JSON.stringify(Object.fromEntries(cart)));
    } catch {
      // The bag still works for the current visit when storage is blocked.
    }
    renderBag();
    $('#shop-announcement').textContent = product.n + (quantity > 0 ? ' en la bolsa: ' + quantity + '.' : ' retirado de la bolsa.');
  }

  function quantityButton(product, step) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quantity';
    button.dataset.change = product.id;
    button.dataset.step = step;
    button.textContent = step > 0 ? '+' : '−';
    button.setAttribute('aria-label', (step > 0 ? 'Agregar una pieza de ' : 'Quitar una pieza de ') + product.n);
    return button;
  }

  function renderBag() {
    let count = 0;
    let total = 0;
    const focused = bagItems.contains(document.activeElement) ? document.activeElement.dataset : null;
    bagItems.replaceChildren();
    for (const [id, quantity] of cart) {
      const product = byId.get(id);
      count += quantity;
      total += cents(product) * quantity;
      const row = document.createElement('div');
      row.className = 'bag-row';
      const title = document.createElement('div');
      title.textContent = product.n;
      const price = document.createElement('small');
      price.textContent = money.format(cents(product) * quantity / 100);
      title.append(price);
      const controls = document.createElement('div');
      controls.className = 'bag-quantity';
      const value = document.createElement('span');
      value.textContent = quantity;
      controls.append(quantityButton(product, -1), value, quantityButton(product, 1));
      row.append(title, controls);
      bagItems.append(row);
    }
    if (!count) bagItems.textContent = 'Tu bolsa está vacía.';
    $$('[data-bag-count]').forEach(badge => { badge.textContent = count; });
    reviewOrder.disabled = !count;
    $('#bag-total').textContent = money.format(total / 100);
    if (focused) {
      const same = $$('[data-change]', bagItems).find(button =>
        button.dataset.change === focused.change && button.dataset.step === focused.step
      );
      (same || $('#bag-close')).focus({preventScroll: true});
    }
  }

  const contactPhone = value => String(value || '').replace(/\D/g, '');
  const validPhone = phone => /^[1-9]\d{7,14}$/.test(phone);
  const whatsappLink = (phone, message) => 'https://wa.me/' + phone + '?text=' + encodeURIComponent(message);

  async function getPublicContact() {
    const snapshot = $('#contact-snapshot');
    if (snapshot) return JSON.parse(snapshot.textContent);
    const response = await fetch('contact.json', {cache: 'no-cache'});
    if (!response.ok) throw new Error('Contacto no disponible');
    return response.json();
  }

  async function loadContact() {
    const feedback = $('#contact-error');
    const whatsapp = $('#contact-whatsapp');
    const maps = $('#contact-maps');
    feedback.hidden = true;
    try {
      const contact = await getPublicContact();
      const phone = contactPhone(contact.whatsapp);
      const address = String(contact.address || '').trim();
      const map = new URL(contact.maps || '', location.href);
      const allowedMap = map.protocol === 'https:' &&
        ['maps.app.goo.gl', 'maps.google.com', 'www.google.com', 'google.com', 'www.google.com.mx', 'google.com.mx'].includes(map.hostname);
      const email = String(contact.email || '').trim();
      const validEmail = /^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/.test(email);   // sin ? ni &: el mailto no puede llevar otros campos
      $('#contact-email-row').hidden = !validEmail;
      if (validEmail) Object.assign($('#contact-email'), {textContent: email, href: 'mailto:' + email});
      $('#contact-phone').textContent = contact.whatsapp || 'Por confirmar';
      $('#contact-address').textContent = address || 'Consulta la ubicación en el mapa.';
      whatsapp.hidden = !validPhone(phone);
      if (!whatsapp.hidden) {
        whatsapp.href = whatsappLink(phone, 'Hola, El Horno. Tengo una duda o sugerencia.');
      }
      maps.hidden = !allowedMap;
      if (allowedMap) maps.href = map.href;
    } catch {
      $('#contact-address').textContent = 'Ubicación no disponible.';
      feedback.hidden = false;
    }
  }

  function showBagStep(review, focus = false) {
    $('#bag-list').hidden = review;
    $('#bag-summary').hidden = review;
    $('#bag-review').hidden = !review;
    $('#review-actions').hidden = !review;
    if (focus) {
      (review ? $('#review-title') : reviewOrder).focus({preventScroll: true});
    }
    $('.bag-body').scrollTop = 0;
  }

  function openBag(trigger) {
    if (trigger) rememberReturn(trigger);
    showBagStep(false);
    bag.showModal();
  }

  function orderMessage() {
    let total = 0;
    const lines = ['Hola, El Horno. Quisiera hacer este pedido:', ''];
    for (const [id, quantity] of cart) {
      const product = byId.get(id);
      total += cents(product) * quantity;
      lines.push(quantity + ' × ' + product.n);
    }
    lines.push('', 'Subtotal estimado: ' + money.format(total / 100) + ' MXN');
    lines.push('¿Me confirman disponibilidad y precio, por favor?');
    return lines.join('\n');
  }

  async function prepareOrder() {
    if (!cart.size) return;
    const request = ++orderRequest;
    const message = orderMessage();
    const feedback = $('#order-status');
    const retry = $('#retry-order');
    $('#order-message').value = message;
    placeOrder.hidden = retry.hidden = true;
    placeOrder.removeAttribute('href');
    feedback.hidden = false;
    feedback.textContent = 'Consultando el WhatsApp de El Horno…';
    showBagStep(true, true);
    try {
      const contact = await getPublicContact();
      if (request !== orderRequest) return;
      const phone = contactPhone(contact.whatsapp);
      if (!validPhone(phone)) throw new Error('WhatsApp inválido');
      placeOrder.href = whatsappLink(phone, message);
      placeOrder.hidden = false;
      feedback.hidden = true;
    } catch {
      if (request !== orderRequest) return;
      feedback.textContent = 'No pudimos cargar el número de WhatsApp.';
      retry.hidden = false;
    }
  }

  shopSearch.addEventListener('input', () => { page = 0; renderShop(); });
  shopCategory.addEventListener('change', () => { page = 0; renderShop(); });
  prev.addEventListener('click', () => { page--; renderShop(); });
  next.addEventListener('click', () => { page++; renderShop(); });
  [medium, mobile].forEach(query => query.addEventListener('change', () => {
    if (active?.id === 'tienda') renderShop();
  }));
  categories.forEach(button => button.addEventListener('click', () => chooseCategory(button.dataset.category)));
  menuCategory.addEventListener('change', () => chooseCategory(menuCategory.value));
  $$('[data-preview]').forEach(button => {
    button.disabled = false;
    button.addEventListener('click', event => openProduct(button, event.detail > 0));
    if (button.closest('#menu-items')) {
      button.addEventListener('pointerenter', event => {
        if (event.pointerType === 'mouse') queuePeek(button);
      });
      button.addEventListener('pointerleave', queueHidePeek);
    }
  });
  productPeek.addEventListener('pointerenter', () => clearTimeout(peekTimer));
  productPeek.addEventListener('pointerleave', queueHidePeek);
  addEventListener('scroll', hidePeek, {passive: true});
  addEventListener('resize', hidePeek);
  addEventListener('keydown', event => {
    if (event.key === 'Escape' && peekTrigger) {
      event.preventDefault();
      hidePeek();
    }
  });
  $('.product-close').addEventListener('click', () => productDialog.close());
  productDialog.addEventListener('click', event => {
    if (event.target === productDialog) {
      const bounds = productDialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) productDialog.close();
    }
  });
  $('#shop-items').addEventListener('click', event => {
    const button = event.target.closest('[data-add]');
    if (button) changeQuantity(button.dataset.add, 1);
  });
  bagItems.addEventListener('click', event => {
    const button = event.target.closest('[data-change]');
    if (button) changeQuantity(button.dataset.change, Number(button.dataset.step));
  });
  $('#product-add').addEventListener('click', () => {
    const id = currentProduct.id;
    changeQuantity(id, 1);
    const quantity = cart.get(id);
    productFeedback.textContent = quantity + (quantity === 1 ? ' pieza en tu bolsa' : ' piezas en tu bolsa');
    $('#product-bag').hidden = false;
    $('#product-add').disabled = quantity >= 99;
  });
  $('#product-bag').addEventListener('click', () => {
    productDialog.close();
    openBag();
  });
  productDialog.addEventListener('close', restoreReturn);
  $$('[data-bag-open]').forEach(button => button.addEventListener('click', () => openBag(button)));
  $('#bag-close').addEventListener('click', () => bag.close());
  bag.addEventListener('close', () => {
    orderRequest++;
    restoreReturn();
  });
  reviewOrder.addEventListener('click', prepareOrder);
  $('#retry-order').addEventListener('click', prepareOrder);
  $('#back-to-bag').addEventListener('click', () => {
    orderRequest++;
    showBagStep(false, true);
  });
  $('#contact-retry').addEventListener('click', loadContact);
  $('.skip').addEventListener('click', event => {
    event.preventDefault();
    $('#contenido').focus();
  });
  addEventListener('hashchange', () => {
    if (location.hash !== '#contenido') showView({focus: true});
  });
  renderBag();
  chooseCategory(menuCategory.value);
  showView();
  document.body.classList.add('enhanced');
})();
