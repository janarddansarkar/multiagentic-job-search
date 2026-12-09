"""Playwright browser driver. Imported lazily so the rest of the system works without Playwright installed.

Driver interface (what Applier needs, and what tests fake):
  open(url) · fields() -> [{sel,label,type,required,options,choices}] · has_captcha() -> bool
  fill(f, v) · choose(f, option) · check(f) · upload(f, path) · screenshot(path)
  submit() · confirmed() -> bool · close()
"""
import re

FIELDS_JS = r"""
() => {
  const out = []; let n = 0;
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const txt = e => (e && e.textContent || '').replace(/\s+/g, ' ').trim();
  const labelOf = e => {
    if (e.labels && e.labels.length) return txt(e.labels[0]);
    const al = e.getAttribute('aria-label'); if (al) return al;
    const lb = e.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(i => txt(document.getElementById(i))).join(' ').trim(); if (t) return t; }
    const box = e.closest('fieldset, .field, .application-field, li, div');
    const lg = box && box.querySelector('legend, label'); if (lg) return txt(lg);
    return e.placeholder || e.name || '';
  };
  const groups = {};
  for (const e of document.querySelectorAll('input, textarea, select')) {
    const t = (e.type || e.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(t)) continue;
    if (t !== 'file' && !vis(e)) continue;
    if (e.getAttribute('aria-hidden') === 'true' && e.tabIndex < 0) continue;  // react-select's shadow "required" input
    const label = labelOf(e);
    const required = e.required || e.getAttribute('aria-required') === 'true' || /\*|\(required\)/i.test(label);
    const mark = 'ja' + (n++); e.setAttribute('data-ja', mark);
    if (t === 'radio') {
      const g = e.name || mark;
      const optLabel = txt(e.labels && e.labels[0]) || e.value;
      const qbox = e.closest('fieldset'); const q = qbox && qbox.querySelector('legend') ? txt(qbox.querySelector('legend')) : label;
      if (!groups[g]) { groups[g] = {sel: '', label: q, type: 'radio', required, options: [], choices: []}; out.push(groups[g]); }
      groups[g].options.push(optLabel); groups[g].choices.push('[data-ja="' + mark + '"]');
      continue;
    }
    const f = {sel: '[data-ja="' + mark + '"]', label, required,
               type: t === 'file' ? 'file' : t === 'checkbox' ? 'checkbox' : e.getAttribute('role') === 'combobox' ? 'combobox' : e.tagName.toLowerCase() === 'select' ? 'select'
                     : e.tagName.toLowerCase() === 'textarea' ? 'textarea' : 'text', options: [], choices: []};
    if (f.type === 'select') f.options = Array.from(e.options).map(o => txt(o)).filter(o => o && !/^select|^choose|^--/i.test(o));
    out.push(f);
  }
  return out;
}
"""
CAPTCHA_JS = r"""
() => Array.from(document.querySelectorAll('iframe')).some(f =>
  /recaptcha|hcaptcha|turnstile|captcha/i.test(f.src || '') && f.offsetHeight > 40 && f.offsetWidth > 40)
"""
CONFIRM = re.compile(r"thank you for (applying|your application)|thanks for applying|application (has been )?(submitted|received)"
                     r"|we(?:'ve| have) received your application", re.I)


class PlaywrightDriver:
    def __init__(self, headless: bool = True):
        self.headless, self._pw, self._browser, self.page = headless, None, None, None

    def open(self, url: str):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        self.page = self._browser.new_page()
        self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        self.page.wait_for_timeout(2000)

    def fields(self):
        return self.page.evaluate(FIELDS_JS)

    def has_captcha(self) -> bool:
        return bool(self.page.evaluate(CAPTCHA_JS))

    def fill(self, f, value):
        if f["type"] == "combobox":
            return self._pick_combobox(f, value)
        self.page.fill(f["sel"], value)

    def _pick_combobox(self, f, value):
        """React-select style dropdown (Greenhouse): open, type to filter, click the matching option, verify it stuck."""
        box = self.page.locator(f["sel"])
        box.click()
        box.fill(value)
        opts = self.page.get_by_role("option")
        opts.first.wait_for(timeout=5000)
        texts = [t.strip() for t in opts.all_inner_texts()]
        low = value.strip().lower()
        idx = next((i for i, t in enumerate(texts) if t.lower() == low),
                   next((i for i, t in enumerate(texts) if t.lower().startswith(low)), None))
        if idx is None:
            raise RuntimeError(f"no dropdown option matches {value!r}; options: {texts[:8]}")
        opts.nth(idx).click()
        shown = self.page.locator(f["sel"]).evaluate(
            "e => (e.closest('.select-shell, .select__control')||e.parentElement).innerText")
        if texts[idx].lower() not in shown.lower():
            raise RuntimeError(f"dropdown did not keep {texts[idx]!r}")

    def choose(self, f, option):
        if f["type"] == "radio":
            self.page.check(f["choices"][f["options"].index(option)])
        else:
            self.page.select_option(f["sel"], label=option)

    def check(self, f):
        self.page.check(f["sel"])

    def upload(self, f, path):
        self.page.set_input_files(f["sel"], path)

    def screenshot(self, path):
        self.page.screenshot(path=str(path), full_page=True)

    def submit(self):
        btn = self.page.locator("button[type=submit], input[type=submit], button").filter(has_text=re.compile("submit", re.I)).first
        btn.click(timeout=15000)

    def confirmed(self) -> bool:
        try:
            self.page.wait_for_function(
                "re => new RegExp(re, 'i').test(document.body.innerText)", arg=CONFIRM.pattern, timeout=20000)
            return True
        except Exception:  # noqa: BLE001 - timeout means no confirmation text seen
            return False

    def close(self):
        for obj in (self._browser, self._pw):
            try:
                obj and (obj.close() if hasattr(obj, "close") else obj.stop())
            except Exception:  # noqa: BLE001
                pass
