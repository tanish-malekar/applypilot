"""Read the questions on an application form, whatever markup the ATS uses."""

from dataclasses import dataclass, field

SCRIPT = r"""() => {
  const clean = s => (s || '').replace(/[✱*]/g, ' ').replace(/\s+/g, ' ').trim();
  const shown = el => !!el && el.getClientRects().length > 0 &&
    getComputedStyle(el).visibility !== 'hidden';
  const TITLE = 'legend, .application-label, [class*="question-title"], .select__label, ' +
    '.label, [class*="_heading_"]';
  const BOX = 'fieldset, .application-question, [class*="application-form-field-entry"], ' +
    '[class*="fieldEntry"], .field-wrapper, .select__container, .input-wrapper, li, .field';
  const own = el => [...(el.labels || [])].map(l => l.innerText).join(' ') ||
    el.getAttribute('aria-label') ||
    (el.getAttribute('aria-labelledby') || '').split(' ')
      .map(id => document.getElementById(id)?.innerText || '').join(' ');
  const boxTitle = el => {
    let box = el.closest(BOX);
    for (let i = 0; box && i < 4; i++) {
      const title = [...box.querySelectorAll(TITLE + ', label')].find(node =>
        !node.querySelector('input[type=radio],input[type=checkbox]') &&
        !(node.htmlFor && ['radio', 'checkbox'].includes(document.getElementById(node.htmlFor)?.type)) &&
        clean(node.innerText));
      if (title) return title;
      box = box.parentElement?.closest(BOX);
    }
    return null;
  };
  const isRequired = (el, title, raw) => {
    const box = el.closest(BOX);
    return el.required || el.getAttribute('aria-required') === 'true' || /[✱*]/.test(raw || '') ||
      /required/i.test(title?.className || '') ||
      !!box?.querySelector('input[aria-hidden="true"][required], .required, [class*="_required_"]');
  };
  document.querySelectorAll('[data-ap]').forEach(el => el.removeAttribute('data-ap'));
  const out = [], grouped = new Map();
  let n = 0;
  const controls = [...document.querySelectorAll('input, textarea, select')];
  for (const el of controls) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'search', 'password', 'image'].includes(type)) continue;
    if (el.disabled || el.name === 'g-recaptcha-response' || el.name === 'h-captcha-response') continue;
    if (el.getAttribute('aria-hidden') === 'true') continue;
    const title = boxTitle(el);
    const visible = shown(el) || [...(el.labels || [])].some(shown) || shown(el.closest(BOX));
    if (type !== 'file' && !visible) continue;
    const ap = String(n++);
    el.setAttribute('data-ap', ap);
    const raw = own(el);
    const buttons = [...(el.closest(BOX)?.querySelectorAll('button') || [])]
      .filter(b => /^(yes|no)$/i.test(clean(b.innerText)));
    if (type === 'checkbox' && buttons.length === 2) {
      buttons.forEach((b, i) => b.setAttribute('data-ap', ap + '-' + i));
      out.push({ ap, kind: 'yesno', label: clean(title?.innerText || raw),
        required: isRequired(el, title, title?.innerText), name: el.name, element_id: el.id,
        options: buttons.map((b, i) => ({ label: clean(b.innerText), ap: ap + '-' + i })) });
      continue;
    }
    if (type === 'radio' || type === 'checkbox') {
      const key = el.closest('fieldset') || el.name && !el.id.includes('labeled-checkbox') && el.name ||
        el.closest(BOX) || el;
      let group = grouped.get(key);
      if (!group) {
        const heading = el.closest('fieldset')?.querySelector('legend, [class*="question-title"]') ||
          el.closest('.application-question')?.querySelector('.application-label') || title;
        group = { ap, kind: type === 'radio' ? 'radio' : 'checkboxes', name: el.name, element_id: el.id,
          label: clean(heading?.innerText || raw), options: [],
          required: isRequired(el, heading, heading?.innerText) };
        grouped.set(key, group);
        out.push(group);
      }
      group.required = group.required || el.required;
      group.options.push({ label: clean(raw.split('\n')[0]), ap });
      continue;
    }
    let kind = type === 'select-one' ? 'select' : type === 'textarea' ? 'textarea' :
      type === 'file' ? 'file' : 'text';
    if (el.getAttribute('role') === 'combobox' || el.classList.contains('location-input')) kind = 'combobox';
    let label = clean((raw || '').split('\n')[0]);
    if (!label || /^(attach|upload|select\.*)/i.test(label)) label = clean(title?.innerText || el.placeholder || el.name);
    out.push({ ap, kind, label, name: el.name, element_id: el.id,
      required: isRequired(el, title, raw + ' ' + (title?.innerText || '')),
      options: kind === 'select' ? [...el.options].filter(o => o.value)
        .map(o => ({ label: clean(o.text), ap: o.value })) : [] });
  }
  return out;
}"""


@dataclass
class Field:
    ap: str
    kind: str
    label: str
    required: bool
    name: str = ""
    element_id: str = ""
    options: list[dict] = field(default_factory=list)

    @property
    def choices(self) -> list[str]:
        return [o["label"] for o in self.options]

    @property
    def key(self) -> str:
        """Stable across page loads, unlike the scan position."""
        return self.element_id or self.name or f"{self.kind}:{self.label}"


def scan(page) -> list[Field]:
    return [Field(**item) for item in page.evaluate(SCRIPT)]
