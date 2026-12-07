// The public contact form stays outside the live sales refresh region.
const publicContact = (() => {
  const panel = $('#public-contact-settings');
  const form = $('#public-contact-form');
  const submit = $('button[type=submit]', form);
  const download = $('#public-contact-download');
  const retry = $('#public-contact-retry');
  const status = $('#public-contact-status');
  const fields = [...form.querySelectorAll('input')];
  let loaded = false;
  let loading = false;
  let sha;
  let canPublish = false;

  function apply(settings) {
    for (const [name, value] of Object.entries(settings.contact)) {
      const field = form.elements.namedItem(name);
      if (field) field.value = value;
    }
    sha = settings.sha;
  }

  function setFormBusy(busy) {
    fields.forEach(field => { field.disabled = busy || !loaded; });
    form.setAttribute('aria-busy', String(busy));
  }

  async function load() {
    if (loading) return;
    loading = true;
    setFormBusy(true);
    submit.disabled = download.disabled = true;
    retry.hidden = true;
    status.textContent = 'Cargando datos de contacto…';
    try {
      const settings = await request('public-contact');
      apply(settings);
      canPublish = settings.can_publish;
      loaded = true;
      submit.disabled = !canPublish;
      download.disabled = false;
      status.textContent = canPublish ? '' : 'La publicación directa requiere conectar GitHub en este servidor.';
    } catch (error) {
      status.textContent = error.message;
      retry.hidden = false;
    } finally {
      loading = false;
      setFormBusy(false);
    }
  }

  function formContact() {
    return Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const contact = formContact();
    setFormBusy(true);
    submit.disabled = download.disabled = true;
    status.textContent = 'Enviando los cambios a GitHub…';
    try {
      const result = await request('public-contact', {...contact, sha});
      apply(result);
      status.textContent = 'Cambios guardados en GitHub. Se verán en la tienda cuando termine la publicación.';
      retry.hidden = true;
    } catch (error) {
      status.textContent = error.message;
      retry.hidden = false;
    } finally {
      setFormBusy(false);
      submit.disabled = !canPublish;
      download.disabled = false;
    }
  });

  download.addEventListener('click', () => {
    if (!form.reportValidity()) return;
    const contents = new Blob([JSON.stringify(formContact(), null, 2) + '\n'], {type: 'application/json'});
    const url = URL.createObjectURL(contents);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'contact.json';
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  retry.addEventListener('click', load);

  return {
    show(visible) {
      const opening = panel.hidden && visible;
      panel.hidden = !visible;
      if (opening && !loaded) load();
    },
  };
})();
