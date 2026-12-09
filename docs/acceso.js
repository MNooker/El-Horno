(() => {
  const form = document.querySelector('.access-form');
  const field = document.querySelector('#staff-server');
  const links = document.querySelector('#staff-links');
  const feedback = document.querySelector('#access-feedback');
  const savedServer = 'el-horno-servidor-personal';
  const defaultServer = 'tienda.elhornopanaderia.com.mx';

  function getOrigin(address) {
    const hasProtocol = /^[a-z][a-z\d+.-]*:\/\//i.test(address);
    const localAddress = /^(?:(?:\d{1,3}\.){3}\d{1,3}|[a-z\d-]+\.local)(?::\d+)?\/?$/i.test(address);
    const url = new URL(hasProtocol ? address : (localAddress ? 'http://' : 'https://') + address);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
        url.pathname !== '/' || url.search || url.hash || url.origin === location.origin) {
      throw new Error('Escribe solo la IP o el dominio del servidor de El Horno.');
    }
    if (['localhost', '127.0.0.1', '0.0.0.0', '[::1]'].includes(url.hostname)) {
      throw new Error('Usa la IP de la computadora de El Horno. Localhost apunta al dispositivo donde abres esta página.');
    }
    if (localAddress && !hasProtocol && !/:\d+\/?$/.test(address)) url.port = '8000';
    return url.origin;
  }

  function showLinks() {
    try {
      const origin = getOrigin(field.value.trim());
      links.querySelectorAll('a[data-route]').forEach(link => {
        link.href = new URL(link.dataset.route, origin + '/').href;
      });
      feedback.hidden = true;
      links.hidden = false;
      field.removeAttribute('aria-invalid');
      try { sessionStorage.setItem(savedServer, origin); } catch {}
    } catch (error) {
      links.hidden = true;
      feedback.textContent = error instanceof TypeError ? 'Revisa la IP o dirección del servidor.' : error.message;
      feedback.hidden = false;
      field.setAttribute('aria-invalid', 'true');
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    showLinks();
  });
  field.addEventListener('input', () => {
    links.hidden = true;
    feedback.hidden = true;
    field.removeAttribute('aria-invalid');
  });
  try {
    field.value = sessionStorage.getItem(savedServer) || defaultServer;
  } catch {
    field.value = defaultServer;
  }
  showLinks();
})();
