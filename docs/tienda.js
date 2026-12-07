(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const sections = $$('.view');
  const products = JSON.parse($('#product-data').textContent);
  const byId = new Map(products.map(product => [product.id, product]));
  const shopCards = $$('.shop-card');
  const menuCards = $$('.menu-card');
  const categories = $$('[data-category]');
  const shopSearch = $('#shop-search');
  const shopCategory = $('#shop-category');
  const menuCategory = $('#menu-category');
  const shopPage = $('#shop-page');
  const prev = $('#shop-prev');
  const next = $('#shop-next');
  const bag = $('#bag');
  const bagItems = $('#bag-items');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const finePointer = matchMedia('(hover: hover) and (pointer: fine)');
  const medium = matchMedia('(max-width: 1024px)');
  const mobile = matchMedia('(max-width: 820px)');
  const money = new Intl.NumberFormat('es-MX', {style: 'currency', currency: 'MXN'});
  const normalized = value => value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim();
  const cents = product => Math.round(product.p * 100);
  let active;
  let page = 0;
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
    if (mobile.matches) return 6;
    return medium.matches ? 3 : 4;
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
    const visible = menuCards.filter(card => {
      card.hidden = byId.get(card.dataset.product).c !== category;
      return !card.hidden;
    });
    if (visible.length) showProduct(visible[0].dataset.product);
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

  function showProduct(id) {
    const product = byId.get(id);
    if ($('#menu-product').dataset.id === id) return;
    $$('#menu-items [data-preview]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.preview === id));
    });
    const photo = document.createElement('span');
    if (product.photo === null) {
      photo.className = 'food-placeholder';
      photo.textContent = product.c;
    } else {
      photo.className = 'food-photo photo-' + product.photo;
    }
    photo.setAttribute('aria-hidden', 'true');
    $('#menu-photo').replaceChildren(photo);
    const title = $('#menu-product');
    title.textContent = product.n;
    title.dataset.id = id;
    $('#menu-description').textContent = product.d;
    const facts = $('#menu-facts');
    facts.replaceChildren();
    setFact(facts, 'Ingredientes:', product.i);
    setFact(facts, 'Alérgenos:', product.a);
    setFact(facts, 'Peso o tamaño:', product.w);
    setFact(facts, 'Anticipación:', product.l ? product.l + ' h' : 'Del día');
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
    $('#bag-count').textContent = count;
    $('#bag-total').textContent = money.format(total / 100);
    if (focused) {
      const same = $$('[data-change]', bagItems).find(button =>
        button.dataset.change === focused.change && button.dataset.step === focused.step
      );
      (same || $('#bag-close')).focus({preventScroll: true});
    }
  }

  async function loadContact() {
    const feedback = $('#contact-error');
    feedback.hidden = true;
    try {
      const response = await fetch('contact.json', {cache: 'no-cache'});
      if (!response.ok) throw new Error('Contacto no disponible');
      const contact = await response.json();
      const phone = String(contact.whatsapp || '').replace(/\D/g, '');
      const address = String(contact.address || '').trim();
      const map = new URL(contact.maps || '', location.href);
      const whatsapp = $('#contact-whatsapp');
      const maps = $('#contact-maps');
      const allowedMap = map.protocol === 'https:' &&
        ['maps.app.goo.gl', 'maps.google.com', 'www.google.com', 'google.com', 'www.google.com.mx', 'google.com.mx'].includes(map.hostname);
      $('#contact-phone').textContent = contact.whatsapp || 'Por confirmar';
      $('#contact-address').textContent = address || 'Consulta la ubicación en el mapa.';
      whatsapp.hidden = !/^[1-9]\d{7,14}$/.test(phone);
      if (!whatsapp.hidden) {
        whatsapp.href = 'https://wa.me/' + phone + '?text=' + encodeURIComponent('Hola, El Horno. Tengo una duda o sugerencia.');
      }
      maps.hidden = !allowedMap;
      if (allowedMap) maps.href = map.href;
    } catch {
      $('#contact-address').textContent = 'Ubicación no disponible.';
      feedback.hidden = false;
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
  $$('#menu-items [data-preview]').forEach(button => {
    const preview = () => showProduct(button.dataset.preview);
    button.addEventListener('focus', preview);
    button.addEventListener('pointerenter', event => {
      if (finePointer.matches && event.pointerType === 'mouse') preview();
    });
    button.addEventListener('click', event => {
      preview();
      if (event.detail > 0 && !finePointer.matches && matchMedia('(max-width: 600px)').matches) {
        $('.menu-preview').scrollIntoView({block: 'nearest'});
      }
    });
  });
  $('#shop-items').addEventListener('click', event => {
    const button = event.target.closest('[data-add]');
    if (button) changeQuantity(button.dataset.add, 1);
  });
  bagItems.addEventListener('click', event => {
    const button = event.target.closest('[data-change]');
    if (button) changeQuantity(button.dataset.change, Number(button.dataset.step));
  });
  $('#bag-open').addEventListener('click', () => bag.showModal());
  $('#bag-close').addEventListener('click', () => bag.close());
  $('#bag-contact').addEventListener('click', () => bag.close());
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
